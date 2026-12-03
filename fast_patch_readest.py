#!/usr/bin/env python3
"""
fast_patch_readest.py — Layer 5 (SYNC-02): Targeted <2s Single-Book Fast Patch Engine.

Executes offline pre-staging (optional retail cover update + spine-0 standardization +
512px thumbnails + metadata extraction via `lxml`), followed by atomic single-restart
deployment (`safe_kill_readest_only`, dual-commit `library.json`, cache purge,
`relaunch_readest_detached`). Never runs a full-library rebuild.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from typing import Any, Dict, List, Optional

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)


def _load_mod(name: str, filename: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPT_DIR, filename))
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def fast_patch_books(
    epub_paths: List[str],
    cover_file: Optional[str] = None,
    dry_run: bool = False,
    no_restart: bool = False,
) -> Dict[str, Any]:
    mod09 = _load_mod("sync09_fp", "09_readest_sync_and_metadata.py")
    if cover_file:
        if len(epub_paths) != 1:
            raise ValueError("--cover can only be used with a single --book EPUB")
        mod14 = _load_mod("cov14_fp", "14_restore_blurry_and_retail_covers.py")
        mod18 = _load_mod("cov18_fp", "18_standardize_all_covers.py")
        cov_res = mod14.restore_cover_from_retail(epub_paths[0], cover_file=cover_file, dry_run=dry_run)
        if cov_res["status"] not in ("RESTORED", "DRY_RUN_READY"):
            return {"status": "COVER_REJECTED", "detail": cov_res}
        if not dry_run:
            mod18.standardize_book_cover(epub_paths[0], dry_run=False)

    return mod09.sync_books_to_readest(
        epub_paths,
        skip_process_control=no_restart,
        dry_run=dry_run,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="SYNC-02 Targeted Single-Book Fast Patch (<2s)")
    parser.add_argument("books", nargs="*", help="One or more modified EPUB files")
    parser.add_argument("--book", action="append", dest="flag_books", default=[], help="Specific EPUB file path")
    parser.add_argument("--cover", default=None, help="Optional replacement retail cover artwork for single book")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-restart", action="store_true")
    args = parser.parse_args()

    targets = list(args.books) + list(args.flag_books)
    if not targets:
        parser.error("Provide at least one EPUB path via positional arg or --book (full-library rebuilds are prohibited here).")

    res = fast_patch_books(targets, cover_file=args.cover, dry_run=args.dry_run, no_restart=args.no_restart)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
