#!/usr/bin/env python3
"""
06_lossless_asset_diet.py — Layer 3 (VIS-04): Asset Diet & Immunity-Guarded Compression.

Fixes applied:
- Fix 1.1: Enforces GOV-04 / Policy 27 precedence BEFORE any asset optimization;
  Light Novels and immune series are skipped automatically unless `--unlock-immune` is passed.
- Fix 1.2: Strictly lossless PNG optimization (`optimize=True`, kept only if smaller) and
  lossless-first JPEG optimization (`jpegtran -optimize` if installed); lossy JPEG down-compression
  runs ONLY with `--allow-lossy` when source JPEG quality >= 91, and writes an OPF `VIS-04`
  idempotency stamp so books are never recompressed twice.
"""

from __future__ import annotations

import argparse
import os
import sys
import zipfile
from typing import Any, Dict, List, Optional

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core


def _extract_opf_context(opf_root: Any) -> Dict[str, Any]:
    title_el = opf_root.find(".//{http://purl.org/dc/elements/1.1/}title")
    pub_el = opf_root.find(".//{http://purl.org/dc/elements/1.1/}publisher")
    subj_els = opf_root.findall(".//{http://purl.org/dc/elements/1.1/}subject")
    return {
        "title": (title_el.text or "").strip() if title_el is not None else "",
        "publisher": (pub_el.text or "").strip() if pub_el is not None else "",
        "tags": [(s.text or "").strip() for s in subj_els if (s.text or "").strip()],
    }


def process_epub_asset_diet(
    epub_path: str,
    allow_lossy: bool = False,
    unlock_immune: bool = False,
    force: bool = False,
    dry_run: bool = False,
    min_bytes: int = 150 * 1024,
    backup_root: Optional[str] = None,
    changelog_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Optimizes oversized raster assets inside an EPUB while enforcing GOV-04 immunity and idempotency."""
    abs_epub = os.path.abspath(epub_path)
    if not os.path.isfile(abs_epub):
        return {"status": "ERROR", "reason": f"File not found: {abs_epub}", "bytes_saved": 0}

    with zipfile.ZipFile(abs_epub, "r") as zf:
        opf_rel = epub_core.find_opf_in_zip(zf)
        if not opf_rel:
            return {"status": "ERROR", "reason": "No OPF package document found", "bytes_saved": 0}
        file_map = {info.filename: zf.read(info.filename) for info in zf.infolist()}

    opf_root = epub_core.parse_xml_bytes(file_map[opf_rel], recover=True)
    ctx = _extract_opf_context(opf_root)
    profile = epub_core.resolve_book_profile(
        file_path=abs_epub,
        publisher=ctx["publisher"],
        tags=ctx["tags"],
    )

    immune, immune_reason = epub_core.is_illustration_immune(
        file_path=abs_epub,
        publisher=ctx["publisher"],
        title=ctx["title"],
        profile=profile,
        explicit_unlock=unlock_immune,
    )
    if immune:
        return {
            "status": "IMMUNE_SKIPPED",
            "reason": immune_reason,
            "profile": profile.get("profile_id"),
            "bytes_saved": 0,
            "optimized_files": 0,
        }

    stamps = epub_core.get_cleaner_policies_stamp(opf_root)
    if "VIS-04" in stamps and not force:
        return {
            "status": "ALREADY_STAMPED",
            "reason": "VIS-04 already applied (idempotent skip)",
            "profile": profile.get("profile_id"),
            "bytes_saved": 0,
            "optimized_files": 0,
        }

    total_saved = 0
    optimized_files: List[str] = []

    for rel_name, raw in list(file_map.items()):
        low = rel_name.lower()
        if len(raw) < min_bytes:
            continue
        new_bytes: Optional[bytes] = None
        if low.endswith(".png"):
            new_bytes = epub_core.optimize_png_lossless(raw)
        elif low.endswith((".jpg", ".jpeg")):
            new_bytes = epub_core.optimize_jpeg_if_safe(
                raw,
                allow_lossy=allow_lossy,
                min_source_quality=91,
                target_quality=88,
            )
        if new_bytes is not None and len(new_bytes) < len(raw):
            saved = len(raw) - len(new_bytes)
            total_saved += saved
            optimized_files.append(f"{rel_name} (-{saved} B)")
            file_map[rel_name] = new_bytes

    result: Dict[str, Any] = {
        "status": "DRY_RUN" if dry_run else "PROCESSED",
        "profile": profile.get("profile_id"),
        "optimized_files": len(optimized_files),
        "bytes_saved": total_saved,
        "details": optimized_files,
        "lossy_enabled": allow_lossy,
    }

    if dry_run:
        return result

    if optimized_files or "VIS-04" not in stamps:
        orig_uid = epub_core.get_primary_identifier(opf_root)
        epub_core.ensure_opf_namespaces(opf_root)
        epub_core.upgrade_opf_legacy_attributes_to_epub3(opf_root)
        epub_core.preserve_primary_identifier(opf_root, orig_uid)
        epub_core.stamp_cleaner_policy(opf_root, "VIS-04")
        file_map[opf_rel] = epub_core.serialize_xml_bytes(opf_root)

        bak_path, before_sha = epub_core.create_originals_backup(
            abs_epub,
            backup_root=backup_root,
            use_sibling_originals=(backup_root is None),
        )
        after_sha = epub_core.write_validated_epub(abs_epub, file_map)
        c_path = changelog_path or os.path.join(
            os.path.dirname(abs_epub),
            f"{os.path.splitext(os.path.basename(abs_epub))[0]}_changelog.json",
        )
        epub_core.append_book_changelog(
            c_path,
            abs_epub,
            "VIS-04_ASSET_DIET",
            optimized_files or ["Stamped VIS-04 after lossless inspection (0 files needed reduction)"],
            before_sha256=before_sha,
            after_sha256=after_sha,
            backup_path=bak_path,
            extra={"lossy_enabled": allow_lossy, "bytes_saved": total_saved},
        )
        result["backup_path"] = bak_path
        result["after_sha256"] = after_sha

    return result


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
    parser = argparse.ArgumentParser(description="VIS-04 Lossless-First Asset Diet (GOV-04 immune aware)")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT, help="EPUB file or directory")
    parser.add_argument("--dry-run", action="store_true", help="Inspect without writing files")
    parser.add_argument("--allow-lossy", action="store_true", help="Permit JPEG down-compression only when source Q >= 91")
    parser.add_argument("--unlock-immune", action="store_true", help="Explicitly override GOV-04 illustration immunity")
    parser.add_argument("--force", action="store_true", help="Re-evaluate even if VIS-04 stamp is present")
    parser.add_argument("--min-kb", type=int, default=150, help="Minimum asset size threshold in KB (default: 150)")
    args = parser.parse_args()

    epubs = iter_target_epubs(args.target)
    print(f"Scanning {len(epubs)} EPUB(s) [dry_run={args.dry_run}, allow_lossy={args.allow_lossy}]...")
    saved_total = 0
    for ep in epubs:
        res = process_epub_asset_diet(
            ep,
            allow_lossy=args.allow_lossy,
            unlock_immune=args.unlock_immune,
            force=args.force,
            dry_run=args.dry_run,
            min_bytes=max(1, args.min_kb) * 1024,
        )
        saved_total += res.get("bytes_saved", 0)
        if res["status"] in ("PROCESSED", "DRY_RUN") and res.get("optimized_files"):
            print(f"  [{res['status']}] {os.path.basename(ep)}: {res['optimized_files']} files, -{res['bytes_saved']:,} B")
        elif res["status"] == "IMMUNE_SKIPPED":
            print(f"  [GOV-04 IMMUNE] {os.path.basename(ep)}: {res['reason']}")
    print(f"Asset Diet complete. Total saved: {saved_total / (1024 * 1024):.2f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
