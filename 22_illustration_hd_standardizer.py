#!/usr/bin/env python3
"""
22_illustration_hd_standardizer.py — Layer 3 (POLICY ILL-1):
HD Illustration Audit, Verified Replacement, and Denoised Real-ESRGAN Standardization.

Two-step workflow governed by Policy 27 / GOV-04:
1. Audit step (`--audit-only`, default when `--apply` is omitted):
   Read-only inspection of ALL non-cover interior images across target EPUBs, measuring
   dimensions, file size, Laplacian sharpness variance, mean RGB, profile, and GOV-04
   illustration immunity. Writes `ILLUSTRATION_AUDIT.csv`.
2. Upgrade step (`--apply`):
   Skips GOV-04 immune books automatically unless `--unlock-immune` is explicitly provided.
   Accepts verified HD replacement maps via `--replacements-json` or runs bundled
   `realesrgan-ncnn-vulkan.exe` (`realesrgan-x4plus-anime` / `realesr-animevideov3` /
   `realesrgan-x4plus`) + subtle `0.3` UnsharpMask on low-res non-cover illustrations.
   Rejects any output failing dimension growth, `>= 1.5x` Laplacian sharpness variance gain,
   or color-fidelity bounds. Creates immutable `<book>_originals/` backups, verifies
   W3C EPUBCheck `0` errors (with automatic rollback on failure), stamps `ILL-1`, and
   writes `ILLUSTRATION_REPORT.md`.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import posixpath
import shutil
import sys
import zipfile
from typing import Any, Dict, List, Optional, Set

from PIL import Image

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core

_RASTER_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def _extract_opf_meta(opf_root: Any, opf_dir: str) -> Dict[str, Any]:
    dc_ns = f"{{{epub_core.DC_NS}}}"
    t_el = opf_root.find(f".//{dc_ns}title")
    p_el = opf_root.find(f".//{dc_ns}publisher")
    subj_els = opf_root.findall(f".//{dc_ns}subject")

    cover_paths: Set[str] = set()
    cover_id = None
    for meta in opf_root.findall(".//{*}meta"):
        if meta.attrib.get("name") == "cover":
            cover_id = meta.attrib.get("content")
            break
    for item in opf_root.findall(".//{*}manifest/{*}item"):
        props = item.attrib.get("properties", "").split()
        href = item.attrib.get("href", "")
        if not href:
            continue
        rel = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else posixpath.normpath(href)
        if "cover-image" in props or (cover_id and item.attrib.get("id") == cover_id):
            cover_paths.add(rel)

    return {
        "title": (t_el.text or "").strip() if t_el is not None else "",
        "publisher": (p_el.text or "").strip() if p_el is not None else "",
        "tags": [(s.text or "").strip() for s in subj_els if (s.text or "").strip()],
        "cover_paths": cover_paths,
    }


def _select_realesrgan_model(internal_path: str, profile: Dict[str, Any], override_model: Optional[str]) -> str:
    if override_model:
        return override_model
    pid = profile.get("profile_id", "PRO-DEFAULT")
    if pid in ("PRO-LN", "PRO-FANFIC", "PRO-LOTM", "PRO-WEBNOVEL"):
        return "realesrgan-x4plus-anime"
    low = internal_path.lower()
    if any(k in low for k in ("map", "chart", "diagram", "crest", "sigil", "runes", "sketch")):
        return "realesrgan-x4plus-anime"
    return "realesrgan-x4plus"


def audit_illustrations(
    epub_paths: List[str],
    csv_out_path: str,
    min_target_dim: int = 900,
) -> List[Dict[str, Any]]:
    """Step 1 (read-only): audits non-cover images and writes `ILLUSTRATION_AUDIT.csv`."""
    rows: List[Dict[str, Any]] = []
    for ep in epub_paths:
        abs_ep = os.path.abspath(ep)
        if not os.path.isfile(abs_ep):
            continue
        with zipfile.ZipFile(abs_ep, "r") as zf:
            opf_rel = epub_core.find_opf_in_zip(zf)
            if not opf_rel:
                continue
            opf_dir = posixpath.dirname(opf_rel)
            opf_root = epub_core.parse_xml_bytes(zf.read(opf_rel), recover=True)
            ctx = _extract_opf_meta(opf_root, opf_dir)
            prof = epub_core.resolve_book_profile(abs_ep, ctx["publisher"], ctx["tags"])
            immune, immune_reason = epub_core.is_illustration_immune(
                file_path=abs_ep,
                publisher=ctx["publisher"],
                title=ctx["title"],
                profile=prof,
                explicit_unlock=False,
            )

            for info in zf.infolist():
                if not info.filename.lower().endswith(_RASTER_EXTS):
                    continue
                if info.filename in ctx["cover_paths"]:
                    continue
                raw = zf.read(info.filename)
                try:
                    with Image.open(io.BytesIO(raw)) as im:
                        w, h = im.size
                        lap = epub_core.compute_laplacian_variance(im)
                        r, g, b = epub_core.compute_mean_rgb(im)
                except Exception:
                    continue

                needs_upgrade = (max(w, h) < min_target_dim) or (min(w, h) < 400)
                rows.append({
                    "book_path": abs_ep,
                    "book_title": ctx["title"] or os.path.basename(abs_ep),
                    "profile": prof.get("profile_id", "PRO-DEFAULT"),
                    "gov04_immune": str(immune),
                    "immune_reason": immune_reason,
                    "image_internal_path": info.filename,
                    "width": w,
                    "height": h,
                    "min_dim": min(w, h),
                    "size_kb": round(len(raw) / 1024.0, 2),
                    "laplacian_var": round(lap, 2),
                    "mean_r": round(r, 1),
                    "mean_g": round(g, 1),
                    "mean_b": round(b, 1),
                    "needs_upgrade_candidate": str(needs_upgrade),
                })

    os.makedirs(os.path.dirname(os.path.abspath(csv_out_path)), exist_ok=True)
    fieldnames = [
        "book_path", "book_title", "profile", "gov04_immune", "immune_reason",
        "image_internal_path", "width", "height", "min_dim", "size_kb",
        "laplacian_var", "mean_r", "mean_g", "mean_b", "needs_upgrade_candidate",
    ]
    with open(csv_out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return rows


def upgrade_book_illustrations(
    epub_path: str,
    replacements_map: Optional[Dict[str, str]] = None,
    min_target_dim: int = 900,
    model_name: Optional[str] = None,
    unlock_immune: bool = False,
    min_sharpness_gain: float = 1.5,
    run_epubcheck_gate: bool = True,
    dry_run: bool = False,
    backup_root: Optional[str] = None,
    changelog_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Step 2 (`ILL-1`): upgrades non-cover illustrations respecting GOV-04 immunity & quality gates."""
    abs_ep = os.path.abspath(epub_path)
    with zipfile.ZipFile(abs_ep, "r") as zf:
        opf_rel = epub_core.find_opf_in_zip(zf)
        if not opf_rel:
            return {"status": "ERROR", "reason": "No OPF found", "upgraded": 0}
        file_map = {info.filename: zf.read(info.filename) for info in zf.infolist()}

    opf_dir = posixpath.dirname(opf_rel)
    opf_root = epub_core.parse_xml_bytes(file_map[opf_rel], recover=True)
    ctx = _extract_opf_meta(opf_root, opf_dir)
    prof = epub_core.resolve_book_profile(abs_ep, ctx["publisher"], ctx["tags"])
    immune, immune_reason = epub_core.is_illustration_immune(
        file_path=abs_ep,
        publisher=ctx["publisher"],
        title=ctx["title"],
        profile=prof,
        explicit_unlock=unlock_immune,
    )
    if immune:
        return {
            "status": "IMMUNE_SKIPPED",
            "reason": immune_reason,
            "profile": prof.get("profile_id"),
            "upgraded": 0,
        }

    repl_map = replacements_map or {}
    book_base = os.path.basename(abs_ep)
    upgraded_logs: List[Dict[str, Any]] = []
    rejected_logs: List[Dict[str, Any]] = []

    for rel_path, raw in list(file_map.items()):
        low = rel_path.lower()
        if not low.endswith(_RASTER_EXTS) or rel_path in ctx["cover_paths"]:
            continue

        # 1. Check verified explicit replacement first
        repl_key = f"{book_base}::{rel_path}"
        explicit_file = repl_map.get(repl_key) or repl_map.get(rel_path)
        if explicit_file and os.path.isfile(explicit_file):
            with open(explicit_file, "rb") as rf:
                cand_bytes = rf.read()
            ok, reason, metrics = epub_core.evaluate_cover_replacement_cov2(raw, cand_bytes)
            if ok:
                file_map[rel_path] = cand_bytes
                upgraded_logs.append({"image": rel_path, "method": "verified_replacement", "reason": reason, **metrics})
            else:
                rejected_logs.append({"image": rel_path, "method": "verified_replacement", "reason": reason})
            continue

        # 2. Check if image needs HD upscale
        try:
            with Image.open(io.BytesIO(raw)) as im:
                w, h = im.size
        except Exception:
            continue
        if max(w, h) >= min_target_dim and min(w, h) >= 400:
            continue

        sel_model = _select_realesrgan_model(rel_path, prof, model_name)
        out_fmt = "jpg" if low.endswith((".jpg", ".jpeg")) else "png"
        apply_unsharp = any(k in low for k in ("map", "chart", "diagram", "sketch", "line")) or "anime" in sel_model
        up_bytes, metrics = epub_core.run_realesrgan_ill1_upscale(
            raw,
            model_name=sel_model,
            scale=4,
            apply_unsharp=apply_unsharp,
            output_format=out_fmt,
            min_sharpness_gain=min_sharpness_gain,
        )
        if up_bytes is not None:
            file_map[rel_path] = up_bytes
            upgraded_logs.append({"image": rel_path, "method": f"realesrgan:{sel_model}", **metrics})
        else:
            rejected_logs.append({"image": rel_path, "method": f"realesrgan:{sel_model}", **metrics})

    if dry_run:
        return {
            "status": "DRY_RUN",
            "upgraded": len(upgraded_logs),
            "rejected": len(rejected_logs),
            "upgraded_details": upgraded_logs,
            "rejected_details": rejected_logs,
        }

    if not upgraded_logs:
        return {
            "status": "NO_CHANGES",
            "upgraded": 0,
            "rejected": len(rejected_logs),
            "rejected_details": rejected_logs,
        }

    orig_uid = epub_core.get_primary_identifier(opf_root)
    epub_core.ensure_opf_namespaces(opf_root)
    epub_core.upgrade_opf_legacy_attributes_to_epub3(opf_root)
    epub_core.preserve_primary_identifier(opf_root, orig_uid)
    epub_core.stamp_cleaner_policy(opf_root, "ILL-1")
    file_map[opf_rel] = epub_core.serialize_xml_bytes(opf_root)

    bak_path, before_sha = epub_core.create_originals_backup(
        abs_ep,
        backup_root=backup_root,
        use_sibling_originals=(backup_root is None),
    )
    after_sha = epub_core.write_validated_epub(abs_ep, file_map)

    if run_epubcheck_gate:
        epc = epub_core.run_epubcheck(abs_ep)
        if epc.get("ran") and not epc.get("passed"):
            shutil.copy2(bak_path, abs_ep)
            return {
                "status": "ROLLED_BACK_EPUBCHECK",
                "upgraded": 0,
                "epubcheck": epc,
            }

    c_path = changelog_path or os.path.join(
        os.path.dirname(abs_ep),
        f"{os.path.splitext(os.path.basename(abs_ep))[0]}_changelog.json",
    )
    epub_core.append_book_changelog(
        c_path,
        abs_ep,
        "ILL-1_HD_ILLUSTRATIONS",
        [f"{u['image']} ({u['method']} -> {u.get('new_dims', 'updated')})" for u in upgraded_logs],
        before_sha256=before_sha,
        after_sha256=after_sha,
        backup_path=bak_path,
        extra={"upgraded": upgraded_logs, "rejected": rejected_logs},
    )

    return {
        "status": "UPGRADED",
        "upgraded": len(upgraded_logs),
        "rejected": len(rejected_logs),
        "upgraded_details": upgraded_logs,
        "rejected_details": rejected_logs,
        "backup_path": bak_path,
    }


def write_illustration_report(results: List[Dict[str, Any]], report_path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(report_path)), exist_ok=True)
    lines = ["# ILL-1 HD Illustration Report\n", "| Book | Status | Upgraded | Rejected | Notes |", "|---|---|---:|---:|---|"]
    for r in results:
        lines.append(
            f"| {os.path.basename(r.get('book_path', ''))} | {r.get('status')} | {r.get('upgraded', 0)} | {r.get('rejected', 0)} | {r.get('reason', '')} |"
        )
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def iter_target_epubs(target_path: str) -> List[str]:
    if os.path.isfile(target_path):
        return [target_path] if target_path.lower().endswith(".epub") else []
    out: List[str] = []
    for root, dirs, files in os.walk(target_path):
        dirs[:] = [
            d for d in dirs
            if not d.startswith("__") and not d.endswith("_originals") and d not in ("epub_cleaner", "completeness_auditor")
        ]
        for fn in sorted(files):
            if fn.lower().endswith(".epub"):
                out.append(os.path.join(root, fn))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="POLICY ILL-1: HD Illustration Audit & Standardization")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT)
    parser.add_argument("--audit-only", action="store_true", help="Run read-only ILLUSTRATION_AUDIT.csv scan only")
    parser.add_argument("--apply", action="store_true", help="Apply Step 2 HD upgrades (requires explicit opt-in)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate Step 2 without writing EPUBs")
    parser.add_argument("--unlock-immune", action="store_true", help="Explicitly unlock GOV-04 immune books")
    parser.add_argument("--min-dim", type=int, default=900, help="Target minimum max(width, height) px threshold")
    parser.add_argument("--model", choices=["realesrgan-x4plus-anime", "realesrgan-x4plus", "realesr-animevideov3"], default=None)
    parser.add_argument("--min-sharpness-gain", type=float, default=1.5)
    parser.add_argument("--replacements-json", default=None, help="JSON map of internal paths to verified HD files")
    parser.add_argument("--audit-csv", default=None)
    parser.add_argument("--report-md", default=None)
    args = parser.parse_args()

    epubs = iter_target_epubs(args.target)
    base_dir = args.target if os.path.isdir(args.target) else os.path.dirname(os.path.abspath(args.target))
    csv_out = args.audit_csv or os.path.join(base_dir, "ILLUSTRATION_AUDIT.csv")

    if not args.apply or args.audit_only:
        rows = audit_illustrations(epubs, csv_out, min_target_dim=args.min_dim)
        candidates = sum(1 for r in rows if r["needs_upgrade_candidate"] == "True")
        print(f"ILL-1 Step 1 Audit complete: {len(rows)} illustration(s), {candidates} low-res candidate(s) -> {csv_out}")
        return 0

    repl_map: Dict[str, str] = {}
    if args.replacements_json and os.path.isfile(args.replacements_json):
        with open(args.replacements_json, "r", encoding="utf-8") as f:
            repl_map = json.load(f)

    results: List[Dict[str, Any]] = []
    for ep in epubs:
        res = upgrade_book_illustrations(
            ep,
            replacements_map=repl_map,
            min_target_dim=args.min_dim,
            model_name=args.model,
            unlock_immune=args.unlock_immune,
            min_sharpness_gain=args.min_sharpness_gain,
            dry_run=args.dry_run,
        )
        res["book_path"] = ep
        results.append(res)
        print(f"  [{res['status']}] {os.path.basename(ep)}: +{res.get('upgraded', 0)} upgraded, {res.get('rejected', 0)} rejected")

    rep_out = args.report_md or os.path.join(base_dir, "ILLUSTRATION_REPORT.md")
    if not args.dry_run:
        write_illustration_report(results, rep_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
