#!/usr/bin/env python3
"""
01_organize_and_audit.py: E-Book Library Structure, Naming, Path Hygiene & OPF Metadata Auditor
Part of the E-Book Collection Standardization Pipeline (Layers: GOV, STR, LIB).

Standards Enforced:
1. Directory Structure: [Author Name] / [Series Name (if applicable)] / [Book File]
   - Dedicated series subfolders inside Author folder.
   - Standalone novels/prequels placed directly in Author folder (not mixed in series).
   - Novellas & Side Stories consistency check (single canonical placement + decimal check).
2. Windows MAX_PATH & Folder Character Hygiene:
   - Flags paths >= 240 chars (approaching Windows MAX_PATH 260 inside Downloads).
   - Notes '&' vs 'and' naming consistency in subfolder names.
3. OPF Internal Metadata (lxml namespace-preserving):
   - Verifies dc:title, dc:creator, dc:identifier (preserved strictly), and dc:language.
   - Detects active PRO-* profile and cleaner:policies stamp.
4. Repack & Archive Integrity:
   - mimetype must be first file, uncompressed (ZIP_STORED), CRC clean (testzip() == None).
"""

import os
import re
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core


def verify_epub_mimetype(epub_path: str) -> bool:
    """Verifies that mimetype is the first entry and is uncompressed (ZIP_STORED)."""
    try:
        with zipfile.ZipFile(epub_path, "r") as z:
            infolist = z.infolist()
            if not infolist:
                return False
            first = infolist[0]
            if first.filename != "mimetype" or first.compress_type != zipfile.ZIP_STORED:
                return False
            return z.testzip() is None
    except Exception:
        return False


def read_opf(z: zipfile.ZipFile) -> Tuple[Optional[str], Optional[Any]]:
    """Locates and parses the OPF package file using lxml namespace-preserving parser."""
    try:
        opf_path = epub_core.find_opf_in_zip(z)
        if not opf_path or opf_path not in z.namelist():
            return None, None
        return opf_path, epub_core.parse_xml_bytes(z.read(opf_path))
    except Exception as e:
        print(f"Failed to read OPF: {e}")
        return None, None


def audit_epub_metadata(epub_path: str) -> Dict[str, Any]:
    """Audits internal OPF metadata, identifier integrity, path warnings, and profile."""
    meta: Dict[str, Any] = {
        "title": None,
        "creator": None,
        "publisher": None,
        "identifier": None,
        "language": None,
        "valid_mimetype": False,
        "valid_zip": False,
        "path_warnings": [],
        "profile": "PRO-DEFAULT",
        "cleaner_policies": [],
    }
    if not os.path.exists(epub_path):
        return meta

    path_warn = epub_core.check_windows_path_length(epub_path)
    if path_warn:
        meta["path_warnings"].append(path_warn)

    norm_lower = epub_path.lower()
    if " & " in os.path.dirname(norm_lower):
        meta["path_warnings"].append("Folder contains '&' (consider 'and' consistency when reorganizing)")

    try:
        meta["valid_mimetype"] = verify_epub_mimetype(epub_path)
        with zipfile.ZipFile(epub_path, "r") as z:
            meta["valid_zip"] = (z.testzip() is None)
            opf_path, opf_root = read_opf(z)
            if opf_root is not None:
                title_el = opf_root.find(".//{http://purl.org/dc/elements/1.1/}title")
                creator_el = opf_root.find(".//{http://purl.org/dc/elements/1.1/}creator")
                pub_el = opf_root.find(".//{http://purl.org/dc/elements/1.1/}publisher")
                lang_el = opf_root.find(".//{http://purl.org/dc/elements/1.1/}language")

                meta["title"] = title_el.text.strip() if title_el is not None and title_el.text else None
                meta["creator"] = creator_el.text.strip() if creator_el is not None and creator_el.text else None
                meta["publisher"] = pub_el.text.strip() if pub_el is not None and pub_el.text else None
                meta["identifier"] = epub_core.get_primary_identifier(opf_root)
                meta["language"] = lang_el.text.strip() if lang_el is not None and lang_el.text else None
                meta["cleaner_policies"] = epub_core.get_cleaner_policies_stamp(opf_root)
                prof = epub_core.resolve_book_profile(file_path=epub_path, publisher=meta["publisher"] or "")
                meta["profile"] = prof.get("profile_id", "PRO-DEFAULT")
    except Exception as e:
        meta["path_warnings"].append(f"Audit error: {e}")

    return meta


def audit_author_directory(author_dir: str) -> None:
    """Audits an author folder for standalone separation, zero-padding, novellas, and MAX_PATH."""
    print(f"\nScanning: {author_dir}")
    p = Path(author_dir)
    if not p.is_dir():
        print(f"Directory not found: {author_dir}")
        return

    epubs_root = sorted(p.glob("*.epub"))
    subdirs = sorted([d for d in p.iterdir() if d.is_dir()])

    print(f"  Standalone / Root books: {len(epubs_root)}")
    for b in epubs_root:
        meta = audit_epub_metadata(str(b))
        print(f"    - {b.name} -> Title: '{meta['title']}', ID: '{meta['identifier']}', Profile: {meta['profile']}")
        for w in meta["path_warnings"]:
            print(f"      [WARN] {w}")

    print(f"  Series / Subfolders: {len(subdirs)}")
    for sd in subdirs:
        series_epubs = sorted(sd.rglob("*.epub"))
        print(f"    Folder: {sd.name} ({len(series_epubs)} books)")
        for b in series_epubs:
            rel_b = b.relative_to(sd)
            meta = audit_epub_metadata(str(b))
            print(f"      * {rel_b} (Title: '{meta['title']}', Profile: {meta['profile']})")
            if re.match(r"^\d+\.\d+\s*-\s*", b.name) and "novella" not in str(b.parent).lower():
                print("        [INFO] Decimal novella located inside mainline series folder (choose subfolder OR decimal convention consistently).")
            for w in meta["path_warnings"]:
                print(f"        [WARN] {w}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        target = sys.argv[1]
        if os.path.isdir(target):
            audit_author_directory(target)
        elif target.endswith(".epub"):
            meta = audit_epub_metadata(target)
            print(f"Metadata for {target}:")
            for k, v in meta.items():
                print(f"  {k}: {v}")
    else:
        print("Usage: python 01_organize_and_audit.py <path_to_epub_or_author_directory>")
