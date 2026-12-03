#!/usr/bin/env python3
"""
sync_readest.py — Layer 5 (SYNC-01..03): Readest Library Synchronizer.

Rules enforced:
- Targeted modified-only sync by default (`--book` / `--series` / path targets).
- Full-library sweep runs ONLY when `--all` is explicitly supplied (`--all --thumbs`).
- Fix 1.4: Uses `epub_core.safe_kill_readest_only()` (`psutil` cmdline filtering).
- Fix 1.8: Uses `fast_content_hash()` rather than mtime/size-only diffs.
- Fix 1.9: Preserves Readest recorded pagination totals (`progress[1] > 1`) and reading progress,
  using `max(1, round(wordCount / 215))` ONLY as initial fallback.
- Dual-Commit Protocol: Atomically writes BOTH `Readest/Books/library.json` and `Readest/library.json`
  with `.bak` backups.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from typing import Any, Dict, List

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core


def _load_sync_engine() -> Any:
    spec = importlib.util.spec_from_file_location(
        "readest_sync_09",
        os.path.join(SCRIPT_DIR, "09_readest_sync_and_metadata.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def _collect_epubs(target_dir: str, series_filter: str | None = None) -> List[str]:
    out: List[str] = []
    for root, dirs, files in os.walk(target_dir):
        dirs[:] = [
            d for d in dirs
            if not d.startswith("__") and not d.endswith("_originals") and d not in ("epub_cleaner", "completeness_auditor")
        ]
        for fn in sorted(files):
            if not fn.lower().endswith(".epub"):
                continue
            full = os.path.join(root, fn)
            if series_filter and series_filter.lower() not in full.lower():
                continue
            out.append(full)
    return out


def sync_readest(
    targets: List[str] | None = None,
    force_all: bool = False,
    refresh_all_thumbs: bool = False,
    series_filter: str | None = None,
    dry_run: bool = False,
    no_restart: bool = False,
) -> Dict[str, Any]:
    mod09 = _load_sync_engine()
    epubs: List[str] = []
    if targets:
        for t in targets:
            if os.path.isfile(t):
                epubs.append(t)
            elif os.path.isdir(t):
                epubs.extend(_collect_epubs(t, series_filter=series_filter))
    elif force_all or series_filter:
        epubs = _collect_epubs(epub_core.COLLECTION_ROOT, series_filter=series_filter)
    else:
        raise RuntimeError(
            "Targeted-only sync policy: specify EPUB/folder target(s) or --series, "
            "or pass --all explicitly for a full library rebuild."
        )

    return mod09.sync_books_to_readest(
        epubs,
        skip_process_control=no_restart,
        dry_run=dry_run,
        refresh_thumbs=(refresh_all_thumbs if force_all and not targets else True),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Readest Targeted & Full-Rebuild Synchronizer")
    parser.add_argument("targets", nargs="*", help="Specific EPUB file(s) or folder(s) to sync")
    parser.add_argument("--series", default=None, help="Sync only books matching series/folder substring")
    parser.add_argument("--all", action="store_true", help="Explicit full-library rebuild (only when requested)")
    parser.add_argument("--thumbs", action="store_true", help="Regenerate thumbnails during sync (now always refreshed cleanly for synced books)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-restart", action="store_true")
    args = parser.parse_args()

    res = sync_readest(
        targets=args.targets or None,
        force_all=args.all,
        refresh_all_thumbs=args.thumbs,
        series_filter=args.series,
        dry_run=args.dry_run,
        no_restart=args.no_restart,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
