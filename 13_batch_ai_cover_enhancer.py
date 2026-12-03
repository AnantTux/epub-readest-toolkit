#!/usr/bin/env python3
"""
13_batch_ai_cover_enhancer.py — Layer 3 (COV-1 & COV-2 Opt-In Tier B Cover Upscaler).

Fixes applied:
- Replaces legacy `scripts/tools/realesrgan` path with `epub_core.BUNDLED_REALESRGAN_EXE`.
- Enforces POLICY COV-1: NEVER blindly overwrites retail covers with AI; requires BOTH
  explicit Tier B opt-in (`is_tier_b_cover_opted_in` or `--allow-ai` + `--opt-in-all`) AND
  low resolution (`< 1200` width or `< 1800` height).
- Enforces POLICY COV-2 comparative guard (`evaluate_cover_replacement_cov2`), creates
  `<book>_originals/` backups, updates Readest target only when modified, and writes
  `COVER_REPORT.md` & `COVER_UNRESOLVED.md`.
"""

from __future__ import annotations

import argparse
import io
import os
import posixpath
import sys
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core


def _locate_cover_item(opf_root: Any, opf_dir: str) -> Tuple[Optional[str], Optional[str]]:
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
            return rel, item.attrib.get("media-type", "image/jpeg")
    return None, None


def enhance_cover_with_cov1_guard(
    epub_path: str,
    allow_ai: bool = False,
    opt_in_all: bool = False,
    model_name: str = "realesrgan-x4plus",
    min_width: int = 1200,
    min_height: int = 1800,
    dry_run: bool = False,
    backup_root: Optional[str] = None,
) -> Dict[str, Any]:
    abs_ep = os.path.abspath(epub_path)
    with zipfile.ZipFile(abs_ep, "r") as zf:
        opf_rel = epub_core.find_opf_in_zip(zf)
        if not opf_rel:
            return {"book": abs_ep, "status": "UNRESOLVED", "reason": "No OPF found"}
        file_map = {info.filename: zf.read(info.filename) for info in zf.infolist()}

    opf_dir = posixpath.dirname(opf_rel)
    opf_root = epub_core.parse_xml_bytes(file_map[opf_rel], recover=True)
    cover_rel, mtype = _locate_cover_item(opf_root, opf_dir)
    if not cover_rel or cover_rel not in file_map:
        return {"book": abs_ep, "status": "UNRESOLVED", "reason": "No cover image declared in OPF"}

    cur_bytes = file_map[cover_rel]
    qual = epub_core.analyze_cover_quality(cur_bytes)
    if qual["width"] >= min_width and qual["height"] >= min_height:
        return {"book": abs_ep, "status": "HEALTHY_HD", "dims": f"{qual['width']}x{qual['height']}"}

    pub_el = opf_root.find(".//{http://purl.org/dc/elements/1.1/}publisher")
    t_el = opf_root.find(".//{http://purl.org/dc/elements/1.1/}title")
    title = (t_el.text or "").strip() if t_el is not None else os.path.basename(abs_ep)
    pub = (pub_el.text or "").strip() if pub_el is not None else ""
    prof = epub_core.resolve_book_profile(abs_ep, pub)

    opted_in = epub_core.is_tier_b_cover_opted_in(title, prof, explicit_opt_in=opt_in_all)
    if not allow_ai or not opted_in:
        return {
            "book": abs_ep,
            "status": "UNRESOLVED",
            "reason": f"Sub-HD cover ({qual['width']}x{qual['height']}); retail source needed or pass --allow-ai with Tier B opt-in",
            "dims": f"{qual['width']}x{qual['height']}",
        }

    if dry_run:
        return {"book": abs_ep, "status": "DRY_RUN_CANDIDATE", "dims": f"{qual['width']}x{qual['height']}"}

    out_fmt = "png" if ("png" in (mtype or "") or cover_rel.lower().endswith(".png")) else "jpg"
    up_bytes, metrics = epub_core.run_realesrgan_ill1_upscale(
        cur_bytes,
        model_name=model_name,
        scale=4,
        apply_unsharp=False,
        output_format=out_fmt,
        min_sharpness_gain=1.1,
    )
    if up_bytes is None:
        return {"book": abs_ep, "status": "UNRESOLVED", "reason": metrics.get("status", "Upscale rejected"), "metrics": metrics}

    # Cap cleanly to 1600x2400 if oversized while maintaining exact 2:3 or source ratio
    with Image.open(io.BytesIO(up_bytes)) as up_im:
        if up_im.width > 1600:
            new_h = max(1, round(up_im.height * (1600 / up_im.width)))
            resized = up_im.resize((1600, new_h), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            if out_fmt == "png":
                resized.save(buf, format="PNG", optimize=True)
            else:
                resized.convert("RGB").save(buf, format="JPEG", quality=92, optimize=True)
            up_bytes = buf.getvalue()

    ok, reason, cov2 = epub_core.evaluate_cover_replacement_cov2(cur_bytes, up_bytes)
    if not ok:
        return {"book": abs_ep, "status": "REJECTED_COV2", "reason": reason, **cov2}

    orig_uid = epub_core.get_primary_identifier(opf_root)
    epub_core.ensure_opf_namespaces(opf_root)
    epub_core.upgrade_opf_legacy_attributes_to_epub3(opf_root)
    epub_core.preserve_primary_identifier(opf_root, orig_uid)
    epub_core.stamp_cleaner_policy(opf_root, "VIS-01", "VIS-02")
    file_map[opf_rel] = epub_core.serialize_xml_bytes(opf_root)
    file_map[cover_rel] = up_bytes

    bak_path, before_sha = epub_core.create_originals_backup(
        abs_ep,
        backup_root=backup_root,
        use_sibling_originals=(backup_root is None),
    )
    after_sha = epub_core.write_validated_epub(abs_ep, file_map)
    epub_core.append_book_changelog(
        os.path.join(os.path.dirname(abs_ep), f"{os.path.splitext(os.path.basename(abs_ep))[0]}_changelog.json"),
        abs_ep,
        "COV-1_TIER_B_UPSCALE",
        [reason],
        before_sha256=before_sha,
        after_sha256=after_sha,
        backup_path=bak_path,
    )
    return {"book": abs_ep, "status": "ENHANCED", "reason": reason, **cov2}


def write_cover_reports(results: List[Dict[str, Any]], out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    rep_lines = ["# COVER_REPORT\n", "| Book | Status | Details |", "|---|---|---|"]
    unres_lines = ["# COVER_UNRESOLVED\n", "Books requiring official retail cover lookup (Tier A):\n"]
    for r in results:
        bn = os.path.basename(r["book"])
        rep_lines.append(f"| {bn} | {r['status']} | {r.get('reason', r.get('dims', ''))} |")
        if r["status"] in ("UNRESOLVED", "REJECTED_COV2"):
            unres_lines.append(f"- `{bn}` ({r['status']}): {r.get('reason', '')}")
    with open(os.path.join(out_dir, "COVER_REPORT.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(rep_lines) + "\n")
    with open(os.path.join(out_dir, "COVER_UNRESOLVED.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(unres_lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="COV-1/COV-2 Tier-B AI Cover Enhancer (Opt-In Only)")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT)
    parser.add_argument("--allow-ai", action="store_true", help="Explicitly permit Real-ESRGAN upscaling on sub-HD Tier B books")
    parser.add_argument("--opt-in-all", action="store_true", help="Allow Tier B upscaling beyond profile allowlist")
    parser.add_argument("--model", choices=["realesrgan-x4plus", "realesrgan-x4plus-anime", "realesr-animevideov3"], default="realesrgan-x4plus")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    epubs: List[str] = []
    if os.path.isfile(args.target):
        epubs = [args.target]
    else:
        for root, dirs, files in os.walk(args.target):
            dirs[:] = [d for d in dirs if not d.startswith("__") and not d.endswith("_originals")]
            for fn in sorted(files):
                if fn.lower().endswith(".epub"):
                    epubs.append(os.path.join(root, fn))

    results = [
        enhance_cover_with_cov1_guard(ep, allow_ai=args.allow_ai, opt_in_all=args.opt_in_all, model_name=args.model, dry_run=args.dry_run)
        for ep in epubs
    ]
    out_dir = args.target if os.path.isdir(args.target) else os.path.dirname(os.path.abspath(args.target))
    if not args.dry_run:
        write_cover_reports(results, out_dir)
    enhanced = sum(1 for r in results if r["status"] == "ENHANCED")
    unresolved = sum(1 for r in results if r["status"] == "UNRESOLVED")
    print(f"Cover audit/enhancement done: {len(results)} checked, {enhanced} enhanced, {unresolved} unresolved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
