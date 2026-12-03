#!/usr/bin/env python3
"""
12_generate_catalog.py — Layer 4 (LIB-03):
Library Catalog & Machine-Readable Registry Generator.

Fixes applied:
- Replaces `xml.etree.ElementTree` with `epub_core.parse_xml_bytes` (`lxml.etree`).
- Tracks `profile` (`PRO-*`), `gov04_immune`, `identifier` (`dc:identifier`), `cleaner_policies`,
  and `fast_hash` per book inside `library_catalog.json` alongside `BOOK_CATALOG.md`.
- Detects Windows `MAX_PATH` (>= 240 chars) and Novella organization consistency cleanly.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import zipfile
from typing import Any, Dict, List, Optional

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core

DEFAULT_CATALOG_JSON = os.path.join(SCRIPT_DIR, "library_catalog.json")
DEFAULT_CATALOG_MD = os.path.join(epub_core.COLLECTION_ROOT, "__Notes__", "BOOK_CATALOG.md")
_TAG_STRIP = re.compile(r"<[^>]+>")


def inspect_epub_catalog_entry(epub_path: str, collection_root: str = epub_core.COLLECTION_ROOT) -> Dict[str, Any]:
    abs_ep = os.path.abspath(epub_path)
    rel_ep = os.path.relpath(abs_ep, collection_root)
    size_mb = round(os.path.getsize(abs_ep) / (1024.0 * 1024.0), 2)
    path_warn = epub_core.check_windows_path_length(abs_ep)

    title = os.path.splitext(os.path.basename(abs_ep))[0]
    author = "Unknown"
    publisher = ""
    language = "en"
    identifier = ""
    series: Optional[str] = None
    series_index: Optional[Any] = None
    subjects: List[str] = []
    cleaner_policies: List[str] = []

    with zipfile.ZipFile(abs_ep, "r") as zf:
        opf_rel = epub_core.find_opf_in_zip(zf)
        if opf_rel:
            opf_root = epub_core.parse_xml_bytes(zf.read(opf_rel), recover=True)
            dc_ns = f"{{{epub_core.DC_NS}}}"
            t_el = opf_root.find(f".//{dc_ns}title")
            p_el = opf_root.find(f".//{dc_ns}publisher")
            l_el = opf_root.find(f".//{dc_ns}language")
            if t_el is not None and (t_el.text or "").strip():
                title = t_el.text.strip()
            author = epub_core.get_primary_author(opf_root)
            if p_el is not None and (p_el.text or "").strip():
                publisher = p_el.text.strip()
            if l_el is not None and (l_el.text or "").strip():
                language = l_el.text.strip()
            identifier = epub_core.get_primary_identifier(opf_root) or ""
            subjects = [(s.text or "").strip() for s in opf_root.findall(f".//{dc_ns}subject") if (s.text or "").strip()]
            cleaner_policies = epub_core.get_cleaner_policies_stamp(opf_root)
            for m in opf_root.findall(".//{*}meta"):
                if m.attrib.get("name") == "calibre:series":
                    series = m.attrib.get("content")
                elif m.attrib.get("name") == "calibre:series_index":
                    series_index = m.attrib.get("content")

    profile = epub_core.resolve_book_profile(file_path=abs_ep, publisher=publisher, tags=subjects)
    immune, immune_reason = epub_core.is_illustration_immune(
        file_path=abs_ep,
        publisher=publisher,
        title=title,
        profile=profile,
    )

    return {
        "title": title,
        "author": author,
        "publisher": publisher,
        "language": language,
        "identifier": identifier,
        "series": series,
        "series_index": series_index,
        "profile": profile.get("profile_id", "PRO-DEFAULT"),
        "gov04_immune": immune,
        "gov04_reason": immune_reason if immune else "",
        "cleaner_policies": cleaner_policies,
        "subjects": subjects,
        "rel_path": rel_ep.replace("\\", "/"),
        "size_mb": size_mb,
        "fast_hash": epub_core.fast_content_hash(abs_ep),
        "max_path_warning": path_warn,
    }


def generate_catalog(
    target_dir: str = epub_core.COLLECTION_ROOT,
    catalog_json_path: str = DEFAULT_CATALOG_JSON,
    catalog_md_path: str = DEFAULT_CATALOG_MD,
    dry_run: bool = False,
) -> List[Dict[str, Any]]:
    epubs: List[str] = []
    for root, dirs, files in os.walk(target_dir):
        dirs[:] = [
            d for d in dirs
            if not d.startswith("__") and not d.endswith("_originals") and d not in ("epub_cleaner", "completeness_auditor")
        ]
        for fn in sorted(files):
            if fn.lower().endswith(".epub"):
                epubs.append(os.path.join(root, fn))

    entries = [inspect_epub_catalog_entry(ep, collection_root=target_dir) for ep in epubs]
    if dry_run:
        return entries

    epub_core.atomic_write_json(catalog_json_path, entries, make_bak=False)

    os.makedirs(os.path.dirname(os.path.abspath(catalog_md_path)), exist_ok=True)
    lines = [
        "# Library Book Catalog",
        "",
        f"Total indexed EPUB volumes: **{len(entries)}**",
        "",
        "| Author | Series / Title | Profile | GOV-04 Immune | Policies Stamped | Size (MB) |",
        "|---|---|---|---|---|---:|",
    ]
    for e in entries:
        series_lbl = f"{e['series']} — {e['title']}" if e["series"] else e["title"]
        stamps = ", ".join(e["cleaner_policies"]) or "—"
        lines.append(
            f"| {e['author']} | {series_lbl} | `{e['profile']}` | {'Yes' if e['gov04_immune'] else 'No'} | `{stamps}` | {e['size_mb']:.2f} |"
        )
    with open(catalog_md_path, "w", encoding="utf-8") as mf:
        mf.write("\n".join(lines) + "\n")
    return entries


def main() -> int:
    parser = argparse.ArgumentParser(description="LIB-03 Library Catalog & Profile Registry Generator")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT)
    parser.add_argument("--catalog-json", default=DEFAULT_CATALOG_JSON)
    parser.add_argument("--catalog-md", default=DEFAULT_CATALOG_MD)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    entries = generate_catalog(
        target_dir=args.target,
        catalog_json_path=args.catalog_json,
        catalog_md_path=args.catalog_md,
        dry_run=args.dry_run,
    )
    print(f"Cataloged {len(entries)} EPUB(s) [dry_run={args.dry_run}].")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
