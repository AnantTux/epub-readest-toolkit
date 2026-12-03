#!/usr/bin/env python3
"""
graduate_ai_playground_books.py — Two-Phase Per-Book Intake & Graduation Runner for `__AI_Playground__/`.

Phase 1 (`--phase1`, read-only):
- Scans staged EPUBs without mutating any book.
- Resolves `PRO-*` profile (`PRO-DEFAULT`, `PRO-LN`, `PRO-FANFIC`, `PRO-LOTM`, `PRO-WEBNOVEL`),
  `GOV-04` illustration immunity, current cover dimensions (`COV-2`), and likely duplicate groups.
- Flags `PRO-FANFIC` titles as `manual_cover_required=True` (`auto_cover_download=False`) so
  automated retail cover downloaders skip fanfiction and let the user supply those covers directly.

Phase 2 (default / `--phase2`, run ONLY after user cover verification):
- Runs all layered policies book-by-book in deterministic precedence order (`0_GOV -> 3_VIS`):
  `04` (`MAT-1`), `18` (`COV`/`cover.xhtml`), `07` (shielded CSS/font hygiene), `05` (pop-up
  footnotes), `08` (profile-gated typography/NFC), `06` (lossless-first asset diet honoring `GOV-04`),
  `19` (`lxml` OPF `<meta refines>` + `data-amzn-*` `[HYGIENE]`), `03` (TOC/landmarks audit),
  `22` (`ILL-1` read-only audit), and `20` (forensic lint + W3C EPUBCheck 5.4.0 verification).
- Supports `--sync` ONLY for targeted Readest fast-patch via `09_readest_sync_and_metadata.py` on
  EPUBCheck-passing books (never triggers full-library `--all --thumbs`).
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import re
import sys
import zipfile
from collections import defaultdict
from typing import Any, Dict, List, Optional

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core

PLAYGROUND_DIR = os.path.join(epub_core.COLLECTION_ROOT, "__AI_Playground__")


def _load(name: str, fn: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPT_DIR, fn))
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def _normalize_title_key(title: str) -> str:
    clean = re.sub(r"^\s*\d+(?:\.\d+)?\s*[-–—]\s*", "", title or "")
    clean = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", clean)
    clean = re.sub(r"[^a-z0-9]+", " ", clean.lower()).strip()
    return clean


def inspect_phase1(target_path: str = PLAYGROUND_DIR) -> Dict[str, Any]:
    """Read-only Phase 1 triage: classifies profiles, duplicates, cover gaps, and fanfic exclusions."""
    epubs = _collect_epubs(target_path)
    entries: List[Dict[str, Any]] = []
    dup_buckets: Dict[str, List[str]] = defaultdict(list)

    for ep in epubs:
        title = os.path.splitext(os.path.basename(ep))[0]
        publisher = ""
        subjects: List[str] = []
        cover_dims = "missing"
        cover_ok = False
        try:
            with zipfile.ZipFile(ep, "r") as zf:
                opf_rel = epub_core.find_opf_in_zip(zf)
                if opf_rel:
                    opf_root = epub_core.parse_xml_bytes(zf.read(opf_rel), recover=True)
                    dc_ns = f"{{{epub_core.DC_NS}}}"
                    t_el = opf_root.find(f".//{dc_ns}title")
                    p_el = opf_root.find(f".//{dc_ns}publisher")
                    if t_el is not None and (t_el.text or "").strip():
                        title = t_el.text.strip()
                    if p_el is not None and (p_el.text or "").strip():
                        publisher = p_el.text.strip()
                    subjects = [(s.text or "").strip() for s in opf_root.findall(f".//{dc_ns}subject") if (s.text or "").strip()]

                    cover_id = None
                    for m in opf_root.findall(".//{*}meta"):
                        if m.attrib.get("name") == "cover":
                            cover_id = m.attrib.get("content")
                            break
                    for item in opf_root.findall(".//{*}manifest/{*}item"):
                        props = (item.attrib.get("properties") or "").split()
                        if "cover-image" in props or (cover_id and item.attrib.get("id") == cover_id):
                            href = item.attrib.get("href", "")
                            opf_dir = os.path.dirname(opf_rel).replace("\\", "/")
                            rel = f"{opf_dir}/{href}".lstrip("/") if opf_dir else href
                            if rel in zf.namelist():
                                cm = epub_core.analyze_cover_quality(zf.read(rel))
                                cover_dims = f"{cm['width']}x{cm['height']}"
                                cover_ok = (cm["width"] >= 1400 and cm["height"] >= 2000)
                            break
        except Exception:
            pass

        profile = epub_core.resolve_book_profile(file_path=ep, publisher=publisher, tags=subjects)
        pid = profile.get("profile_id", "PRO-DEFAULT")
        overrides = profile.get("overrides", {})
        auto_cover_dl = bool(overrides.get("VIS-01_auto_cover_download", True))
        fanfic_manual = (pid == "PRO-FANFIC") or (not auto_cover_dl)
        immune, imm_reason = epub_core.is_illustration_immune(ep, publisher, title, profile=profile)
        tkey = _normalize_title_key(title or os.path.basename(ep))
        if tkey:
            dup_buckets[tkey].append(ep)

        entries.append({
            "book": ep,
            "filename": os.path.basename(ep),
            "title": title,
            "profile": pid,
            "gov04_immune": immune,
            "gov04_reason": imm_reason if immune else "",
            "cover_dims": cover_dims,
            "cover_meets_hd": cover_ok,
            "auto_cover_download": (not fanfic_manual) and (not cover_ok),
            "manual_cover_required": fanfic_manual,
        })

    duplicates = {k: v for k, v in dup_buckets.items() if len(v) > 1}
    return {
        "phase": 1,
        "count": len(entries),
        "books": entries,
        "fanfic_excluded_from_auto_cover": [e["filename"] for e in entries if e["manual_cover_required"]],
        "duplicate_title_groups": duplicates,
    }


def _collect_epubs(target_path: str) -> List[str]:
    abs_target = os.path.abspath(target_path)
    if os.path.isfile(abs_target):
        return [abs_target]
    if not os.path.isdir(abs_target):
        return []
    out: List[str] = []
    for root, dirs, files in os.walk(abs_target):
        dirs[:] = [
            d for d in sorted(dirs)
            if not d.endswith("_originals") and not d.startswith("__") and d.lower() != "covers"
        ]
        for fn in sorted(files):
            if fn.lower().endswith(".epub"):
                out.append(os.path.join(root, fn))
    return out


def graduate_book(
    epub_path: str,
    dry_run: bool = False,
    sync_readest: bool = False,
    force_typo: bool = False,
    allow_lossy_diet: bool = False,
    covers_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Phase 2: runs all active layered quality gates one-by-one on one staged EPUB and verifies EPUBCheck."""
    abs_ep = os.path.abspath(epub_path)
    mod03 = _load("grad03", "03_toc_and_navigation.py")
    mod04 = _load("grad04", "04_backmatter_ad_cleanse.py")
    mod05 = _load("grad05", "05_epub3_popup_footnotes.py")
    mod06 = _load("grad06", "06_lossless_asset_diet.py")
    mod07 = _load("grad07", "07_dark_mode_css_hygiene.py")
    mod08 = _load("grad08", "08_typographical_polish.py")
    mod09 = _load("grad09", "09_readest_sync_and_metadata.py")
    mod10 = _load("grad10", "10_batch_library_enhancer.py")
    mod14 = _load("grad14", "14_restore_blurry_and_retail_covers.py")
    mod18 = _load("grad18", "18_standardize_all_covers.py")
    mod19 = _load("grad19", "19_standards_polish_refiner.py")
    mod20 = _load("grad20", "20_master_forensic_auditor.py")
    mod22 = _load("grad22", "22_illustration_hd_standardizer.py")

    resolved_covers_dir = covers_dir or os.path.join(os.path.dirname(abs_ep), "covers")
    if not os.path.isdir(resolved_covers_dir):
        resolved_covers_dir = os.path.join(PLAYGROUND_DIR, "covers")
    staged_cover = mod14._find_staged_retail_cover(abs_ep, resolved_covers_dir)
    if staged_cover:
        r_cov_restore = mod14.restore_cover_from_retail(abs_ep, cover_file=staged_cover, dry_run=dry_run)
    else:
        r_cov_restore = {"status": "NO_STAGED_COVER"}

    r_cov = mod18.standardize_book_cover(abs_ep, dry_run=dry_run)
    r_mat = mod04.cleanse_book(abs_ep, dry_run=dry_run)
    r_enh = mod10.enhance_book(abs_ep, dry_run=dry_run)
    r_css = mod07.process_book(abs_ep, dry_run=dry_run)
    r_fn = mod05.process_book(abs_ep, dry_run=dry_run)
    r_typ = mod08.process_book(abs_ep, force=force_typo, profile_gated=not force_typo, dry_run=dry_run)
    r_diet = mod06.process_epub_asset_diet(abs_ep, allow_lossy=allow_lossy_diet, dry_run=dry_run)
    r_std = mod19.polish_book_standards(abs_ep, dry_run=dry_run, run_epubcheck_after=False)
    r_toc = mod03.audit_toc(abs_ep)

    ill_csv = os.path.join(
        os.path.dirname(abs_ep),
        f".{os.path.splitext(os.path.basename(abs_ep))[0]}_ill1_audit.csv",
    )
    ill_rows = mod22.audit_illustrations([abs_ep], csv_out_path=ill_csv) if not dry_run else []
    if os.path.isfile(ill_csv):
        try:
            os.remove(ill_csv)
        except OSError:
            pass

    completeness_status = "SKIPPED_DRY_RUN"
    if not dry_run:
        try:
            ca_dir = os.path.join(SCRIPT_DIR, "completeness_auditor")
            if ca_dir not in sys.path:
                sys.path.insert(0, ca_dir)
            from src.auditor import EpubCompletenessAuditor
            ca_res = EpubCompletenessAuditor(verbose=False).audit_epub(abs_ep)
            completeness_status = ca_res.classification.value
        except Exception as exc:
            completeness_status = f"AUDIT_ERROR: {exc}"

    if dry_run:
        r_aud = mod20.audit_book(abs_ep, run_epubcheck=False)
        epc = {"ran": False, "passed": None}
    else:
        r_aud = mod20.audit_book(abs_ep, run_epubcheck=True)
        epc = r_aud.get("epubcheck", {"ran": False, "passed": None})

    if sync_readest and not dry_run and epc.get("passed"):
        r_sync = mod09.sync_books_to_readest([abs_ep])
    else:
        r_sync = {"status": "SKIPPED"}

    return {
        "book": abs_ep,
        "profile": r_aud.get("profile"),
        "gov04_immune": r_aud.get("gov04_immune"),
        "cover_restore": r_cov_restore.get("status"),
        "cover": r_cov.get("status"),
        "mat1": r_mat.get("status"),
        "enhance_10": r_enh.get("status"),
        "css": r_css.get("status"),
        "footnotes": r_fn.get("status"),
        "typography": r_typ.get("status"),
        "asset_diet": r_diet.get("status"),
        "standards_19": r_std.get("status"),
        "toc_stub": r_toc.get("is_stub"),
        "ill1_candidates": sum(1 for r in ill_rows if r.get("needs_upgrade_candidate") == "True"),
        "completeness": completeness_status,
        "internal_lint_score": r_aud.get("internal_lint_score"),
        "epubcheck_passed": epc.get("passed"),
        "sync": r_sync.get("status"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Two-Phase Staged `__AI_Playground__` Per-Book Standardization")
    parser.add_argument("target", nargs="?", default=PLAYGROUND_DIR)
    parser.add_argument("--book", default=None, help="Process a single specific EPUB path")
    parser.add_argument("--phase1", action="store_true", help="Read-only Phase 1 triage (profiles, fanfic exclusion, duplicates, covers)")
    parser.add_argument("--dry-run", action="store_true", help="Preview Phase 2 changes without writing files")
    parser.add_argument("--sync", action="store_true", help="Targeted-sync passed books into Readest (Phase 2 only)")
    parser.add_argument("--force-typo", action="store_true", help="Force straight-to-curly typography on PRO-DEFAULT")
    args = parser.parse_args()

    target = args.book or args.target
    if args.phase1:
        info = inspect_phase1(target)
        print(f"=== PHASE 1 TRIAGE ({info['count']} staged EPUB(s)) ===")
        for b in info["books"]:
            fan_note = " | COVER: MANUAL_USER_ONLY (PRO-FANFIC)" if b["manual_cover_required"] else (
                " | COVER: OK" if b["cover_meets_hd"] else f" | COVER: DOWNLOAD_RETAIL_HD ({b['cover_dims']})"
            )
            print(f"  [{b['profile']}] {b['filename']}{fan_note}")
        if info["duplicate_title_groups"]:
            print("Duplicate Title Candidates (choose Best Version; download 1 cover only):")
            for k, paths in info["duplicate_title_groups"].items():
                print(f"  * {k}: {[os.path.basename(p) for p in paths]}")
        print("Awaiting user cover confirmation (and user-supplied fanfic covers) before running Phase 2.")
        return 0

    epubs = _collect_epubs(target)
    print(f"=== PHASE 2 GRADUATION ({len(epubs)} EPUB(s)) [dry_run={args.dry_run}] ===")
    for ep in epubs:
        res = graduate_book(ep, dry_run=args.dry_run, sync_readest=args.sync, force_typo=args.force_typo)
        print(f"  {os.path.basename(ep)}: {res}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
