#!/usr/bin/env python3
"""
Calibre Author Batch Importer
=============================
Recursively scans a book directory structured by author folders and imports
ebooks (.epub, .pdf, .mobi, .azw3) into a Calibre library via the `calibredb` CLI.

Features:
- Auto-detects standard Windows `calibredb.exe` installations.
- Extracts author name from the author folder (handles nested series folders).
- Derives clean book titles from file names.
- Uses `subprocess` with full exception handling and robust stdout/stderr parsing.
- Distinguishes between new additions, skipped duplicates, and failures.
- Generates a comprehensive summary report upon completion.
"""

import os
import sys
import argparse
import subprocess
import shutil
import time
from pathlib import Path
from typing import List, Dict, Tuple, Optional

# Supported e-book file extensions
VALID_EXTENSIONS = {".epub", ".pdf", ".mobi", ".azw3"}

def find_calibredb_binary(custom_path: Optional[str] = None) -> Path:
    """Locate the calibredb executable across custom paths and standard Windows locations."""
    if custom_path and Path(custom_path).is_file():
        return Path(custom_path)

    # Check PATH first
    which_path = shutil.which("calibredb")
    if which_path and Path(which_path).is_file():
        return Path(which_path)

    # Standard Windows install locations
    default_candidates = [
        Path(r"C:\Program Files\Calibre2\calibredb.exe"),
        Path(r"C:\Program Files (x86)\Calibre2\calibredb.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Calibre2" / "calibredb.exe",
    ]
    for candidate in default_candidates:
        if candidate.is_file():
            return candidate

    raise FileNotFoundError(
        "Could not find 'calibredb.exe'. Please ensure Calibre is installed "
        "or specify the path with --calibredb-bin."
    )

def clean_title_from_filename(filename_stem: str) -> str:
    """
    Derives a clean book title from a filename stem.
    E.g., '01 - The Shining' -> 'The Shining' (optional cleanup), or preserves original title.
    """
    # Strip common leading numeric indexing if present (e.g. '01 - Title' or '01. Title')
    parts = filename_stem.split(" - ", 1)
    if len(parts) == 2 and parts[0].strip().replace(".", "").isdigit():
        return parts[1].strip()
    return filename_stem.strip()

def add_book_to_calibre(
    calibredb_path: Path,
    library_path: Path,
    file_path: Path,
    author: str,
    title: str,
    allow_duplicates: bool = False
) -> Tuple[str, str]:
    """
    Executes `calibredb add` for a single book.
    Returns: (status, message) where status is 'ADDED', 'DUPLICATE', or 'FAILED'.
    """
    cmd = [
        str(calibredb_path),
        "add",
        str(file_path),
        "--with-library",
        str(library_path),
        "--authors",
        author,
        "--title",
        title,
    ]
    if allow_duplicates:
        cmd.append("--duplicates")

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace"
        )
        combined_output = f"{proc.stdout}\n{proc.stderr}".strip()

        # Check for duplicate notification from Calibre
        if "already exist in the database" in combined_output.lower() or "not adding duplicate" in combined_output.lower():
            return "DUPLICATE", "Skipped: Already exists in library"

        if proc.returncode == 0:
            # Check if an ID was assigned or success reported
            return "ADDED", f"Successfully indexed into Calibre (Title: '{title}', Author: '{author}')"
        else:
            err_msg = proc.stderr.strip() or proc.stdout.strip() or f"Process exited with code {proc.returncode}"
            return "FAILED", f"Calibre error: {err_msg}"

    except subprocess.SubprocessError as e:
        return "FAILED", f"Subprocess execution error: {e}"
    except Exception as e:
        return "FAILED", f"Unexpected error: {e}"

def scan_and_import(
    root_dir: Path,
    library_path: Path,
    calibredb_path: Path,
    allow_duplicates: bool = False,
    dry_run: bool = False
) -> None:
    """Walks author directories and imports discovered e-books into Calibre."""
    if not root_dir.is_dir():
        print(f"[ERROR] Root directory does not exist: {root_dir}", file=sys.stderr)
        sys.exit(1)

    if not (library_path / "metadata.db").is_file():
        print(f"[ERROR] Target directory is not a valid Calibre library (missing metadata.db): {library_path}", file=sys.stderr)
        sys.exit(1)

    print("=" * 70)
    print("CALIBRE AUTHOR BATCH IMPORTER")
    print("=" * 70)
    print(f"Books Root Directory : {root_dir}")
    print(f"Target Calibre Library: {library_path}")
    print(f"Calibre Executable   : {calibredb_path}")
    print(f"Allow Duplicates     : {allow_duplicates}")
    print(f"Dry Run Mode         : {dry_run}")
    print("=" * 70)

    stats = {
        "scanned": 0,
        "added": 0,
        "duplicates": 0,
        "failed": 0,
        "failures_list": []  # List[Tuple[str, str]]
    }

    start_time = time.time()

    # Iterate through top-level directories in root_dir (author folders)
    author_folders = [d for d in root_dir.iterdir() if d.is_dir()]
    if not author_folders:
        print(f"[WARN] No author folders found in {root_dir}.")
        return

    for author_dir in sorted(author_folders, key=lambda d: d.name.lower()):
        # Extract author name from the top-level author folder
        author_name = author_dir.name.strip()

        # Find all valid e-book files within this author's tree (including subfolders/series)
        book_files = [
            f for f in author_dir.rglob("*")
            if f.is_file() and f.suffix.lower() in VALID_EXTENSIONS
        ]

        if not book_files:
            continue

        print(f"\n[AUTHOR] {author_name} ({len(book_files)} book file{'s' if len(book_files) > 1 else ''})")

        for book_file in sorted(book_files, key=lambda f: f.name.lower()):
            stats["scanned"] += 1
            title = clean_title_from_filename(book_file.stem)

            if dry_run:
                print(f"  [DRY RUN] Would import: '{title}' by '{author_name}' ({book_file.name})")
                stats["added"] += 1
                continue

            # Execute import via calibredb
            status, message = add_book_to_calibre(
                calibredb_path=calibredb_path,
                library_path=library_path,
                file_path=book_file,
                author=author_name,
                title=title,
                allow_duplicates=allow_duplicates
            )

            if status == "ADDED":
                stats["added"] += 1
                print(f"  [SUCCESS] {title} ({book_file.suffix.upper()})")
            elif status == "DUPLICATE":
                stats["duplicates"] += 1
                print(f"  [DUPLICATE] {title} -> {message}")
            else:
                stats["failed"] += 1
                print(f"  [FAILED] {book_file.name} -> {message}", file=sys.stderr)
                stats["failures_list"].append((str(book_file), message))

    elapsed = time.time() - start_time

    # Print Summary Report
    print("\n" + "=" * 70)
    print("IMPORT SUMMARY REPORT")
    print("=" * 70)
    print(f"Total Files Scanned      : {stats['scanned']}")
    print(f"Successfully Added       : {stats['added']}")
    print(f"Skipped Duplicates       : {stats['duplicates']}")
    print(f"Failed Imports           : {stats['failed']}")
    print(f"Total Time Elapsed       : {elapsed:.2f} seconds")
    print("=" * 70)

    if stats["failures_list"]:
        print("\nFAILURE DETAILS:")
        for idx, (path, reason) in enumerate(stats["failures_list"], 1):
            print(f"  {idx}. File: {path}\n     Reason: {reason}")
        print("=" * 70)

def main():
    parser = argparse.ArgumentParser(
        description="Recursively scan author-named folders and import e-books into Calibre."
    )
    parser.add_argument(
        "--books-dir", "-b",
        type=str,
        default=r"C:\Users\user\Downloads\E-Book Collection",
        help="Root folder containing author directories (default: ~/E-Book Collection)"
    )
    parser.add_argument(
        "--library", "-l",
        type=str,
        default=r"C:\Users\user\Calibre Library",
        help="Target Calibre library directory containing metadata.db (default: ~\\Calibre Library)"
    )
    parser.add_argument(
        "--calibredb-bin", "-c",
        type=str,
        default=None,
        help="Path to calibredb.exe (auto-detected if omitted)"
    )
    parser.add_argument(
        "--duplicates", "-d",
        action="store_true",
        help="Force import even if book already exists in Calibre (default: skip duplicates)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate scan and extraction without executing calibredb add"
    )

    args = parser.parse_args()

    try:
        calibredb_path = find_calibredb_binary(args.calibredb_bin)
    except FileNotFoundError as err:
        print(f"[FATAL ERROR] {err}", file=sys.stderr)
        sys.exit(1)

    scan_and_import(
        root_dir=Path(args.books_dir),
        library_path=Path(args.library),
        calibredb_path=calibredb_path,
        allow_duplicates=args.duplicates,
        dry_run=args.dry_run
    )

if __name__ == "__main__":
    main()
