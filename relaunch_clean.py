#!/usr/bin/env python3
"""
relaunch_clean.py — Selective Readest Restart Utility (SYNC-01).

Terminates ONLY Readest.exe and Readest's own WebView2 processes via `psutil` cmdline filtering
(preserving Teams, Outlook, Widgets, Beetroot), clears WebView2 caches + `lockfile`, and
relaunches Readest synchronously via Task Scheduler (`Readest_Runner`).
"""

from __future__ import annotations

import argparse
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core


def relaunch_clean(dry_run: bool = False) -> None:
    if dry_run:
        print("[DRY RUN] Would selectively terminate Readest WebView2 processes, clear cache/lockfile, and trigger Readest_Runner.")
        return
    killed = epub_core.safe_kill_readest_only()
    purged = epub_core.purge_readest_caches()
    launch_msg = epub_core.relaunch_readest_detached()
    print(f"Killed PIDs: {killed or 'none'}")
    print(f"Purged caches: {len(purged)} path(s)")
    print(f"Relaunch: {launch_msg}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Selective Readest Cache Purge & Clean Relaunch")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    relaunch_clean(dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
