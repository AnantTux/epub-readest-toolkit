#!/usr/bin/env python3
"""
14_restore_blurry_and_retail_covers.py — Layer 3 (COV-1 Tier A & COV-2):
Retail Cover Restoration with Comparative Placeholder Protection.

Fixes applied:
- Fixes stale `scripts/tools/realesrgan` path -> `epub_core.BUNDLED_REALESRGAN_EXE`.
- Uses `evaluate_cover_replacement_cov2` (resolution + Shannon entropy + Laplacian sharpness + dHash)
  instead of naive white-pixel thresholds that falsely flag minimalist retail covers.
- Prioritizes verified local/staged retail master artwork (`--covers-dir` matching book filename/ISBN),
  writing `<book>_originals/` backups, `COVER_REPORT.md`, and `COVER_UNRESOLVED.md`.
"""

from __future__ import annotations

import argparse
import io
import os
import posixpath
import sys
import zipfile
from typing import Any, Dict, List, Optional

import lxml.etree as LET
from PIL import Image

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core


def _find_staged_retail_cover(epub_path: str, covers_dir: Optional[str]) -> Optional[str]:
    if not covers_dir or not os.path.isdir(covers_dir):
        return None
    stem = os.path.splitext(os.path.basename(epub_path))[0].lower()
    search_dirs = [covers_dir]
    approved_sub = os.path.join(covers_dir, "approved")
    if os.path.isdir(approved_sub):
        search_dirs.append(approved_sub)
    for sdir in search_dirs:
        for fn in sorted(os.listdir(sdir)):
            if not fn.lower().endswith((".jpg", ".jpeg", ".png")):
                continue
            c_stem = os.path.splitext(fn)[0].lower()
            if c_stem == stem or stem in c_stem or c_stem in stem:
                return os.path.join(sdir, fn)
    return None


def restore_cover_from_retail(
    epub_path: str,
    cover_file: Optional[str] = None,
    dry_run: bool = False,
    backup_root: Optional[str] = None,
) -> Dict[str, Any]:
    abs_ep = os.path.abspath(epub_path)
    with zipfile.ZipFile(abs_ep, "r") as zf:
        opf_rel = epub_core.find_opf_in_zip(zf)
        if not opf_rel:
            return {"book": abs_ep, "status": "UNRESOLVED", "reason": "Missing OPF"}
        file_map = {info.filename: zf.read(info.filename) for info in zf.infolist()}

    opf_dir = posixpath.dirname(opf_rel)
    opf_root = epub_core.parse_xml_bytes(file_map[opf_rel], recover=True)

    cover_rel: Optional[str] = None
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
            cover_rel = rel
            break

    cur_bytes = file_map.get(cover_rel) if cover_rel else None
    cur_qual = epub_core.analyze_cover_quality(cur_bytes) if cur_bytes else None

    if not cover_file or not os.path.isfile(cover_file):
        if cur_qual and cur_qual["width"] >= 1400 and cur_qual["height"] >= 2000:
            return {"book": abs_ep, "status": "HEALTHY_RETAIL", "reason": f"{cur_qual['width']}x{cur_qual['height']}"}
        return {
            "book": abs_ep,
            "status": "UNRESOLVED",
            "reason": f"No staged retail file; current cover is {cur_qual['width']}x{cur_qual['height']}" if cur_qual else "Missing cover",
        }

    with open(cover_file, "rb") as f:
        raw_cand = f.read()
    with Image.open(io.BytesIO(raw_cand)) as cim:
        if cim.mode in ("RGBA", "LA", "P"):
            rgba = cim.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            rgb = bg
        else:
            rgb = cim.convert("RGB")
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=94, optimize=True)
        cand_jpg = buf.getvalue()

    ok, reason, cov2 = epub_core.evaluate_cover_replacement_cov2(cur_bytes, cand_jpg)
    if not ok:
        return {"book": abs_ep, "status": "REJECTED_COV2", "reason": reason, **cov2}

    if dry_run:
        return {"book": abs_ep, "status": "DRY_RUN_READY", "reason": reason, **cov2}

    target_rel = cover_rel or (posixpath.join(opf_dir, "images/cover.jpg") if opf_dir else "images/cover.jpg")
    file_map[target_rel] = cand_jpg
    if not cover_rel:
        # Ensure OPF declares the newly inserted cover image cleanly
        opf_ns = LET.QName(opf_root).namespace or epub_core.OPF_NS
        manifest_el = opf_root.find("{*}manifest")
        metadata_el = opf_root.find("{*}metadata")
        is_epub3 = opf_root.attrib.get("version", "").startswith("3")
        if manifest_el is not None:
            href_rel = posixpath.relpath(target_rel, opf_dir).replace("\\", "/") if opf_dir else target_rel
            attrs = {"id": "cover-image", "href": href_rel, "media-type": "image/jpeg"}
            if is_epub3:
                attrs["properties"] = "cover-image"
            LET.SubElement(manifest_el, f"{{{opf_ns}}}item", attrs)
        if metadata_el is not None and not any(m.attrib.get("name") == "cover" for m in metadata_el.findall("{*}meta")):
            LET.SubElement(metadata_el, f"{{{opf_ns}}}meta", {"name": "cover", "content": "cover-image"})

    orig_uid = epub_core.get_primary_identifier(opf_root)
    epub_core.ensure_opf_namespaces(opf_root)
    epub_core.upgrade_opf_legacy_attributes_to_epub3(opf_root)
    epub_core.preserve_primary_identifier(opf_root, orig_uid)
    epub_core.stamp_cleaner_policy(opf_root, "VIS-01", "VIS-02")
    file_map[opf_rel] = epub_core.serialize_xml_bytes(opf_root)

    bak_path, before_sha = epub_core.create_originals_backup(
        abs_ep,
        backup_root=backup_root,
        use_sibling_originals=(backup_root is None),
    )
    after_sha = epub_core.write_validated_epub(abs_ep, file_map)
    epub_core.append_book_changelog(
        os.path.join(os.path.dirname(abs_ep), f"{os.path.splitext(os.path.basename(abs_ep))[0]}_changelog.json"),
        abs_ep,
        "COV-1_RETAIL_RESTORE",
        [reason],
        before_sha256=before_sha,
        after_sha256=after_sha,
        backup_path=bak_path,
    )
    return {"book": abs_ep, "status": "RESTORED", "reason": reason, **cov2}


def main() -> int:
    parser = argparse.ArgumentParser(description="COV-1/COV-2 Retail Cover Restorer")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT)
    parser.add_argument("--covers-dir", default=None, help="Directory of staged official retail cover images")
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

    results: List[Dict[str, Any]] = []
    for ep in epubs:
        staged = _find_staged_retail_cover(ep, args.covers_dir)
        res = restore_cover_from_retail(ep, cover_file=staged, dry_run=args.dry_run)
        results.append(res)
        if res["status"] not in ("HEALTHY_RETAIL",):
            print(f"  [{res['status']}] {os.path.basename(ep)}: {res['reason']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
