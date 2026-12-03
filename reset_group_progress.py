#!/usr/bin/env python3
"""
reset_group_progress.py — Layer 7 (OPS-01 / Policy 28 Safe Progress Reset Runbook).

Fixes applied:
- Fix 1.3 (Policy 28): Eliminates the dangerous `+10,000,000,000 ms` (~116-day future clock lock)
  that prevents real reading progress updates from syncing for four months. Defaults to a small,
  safe bump (`--bump-ms 300000` = +5 minutes, capped at 24h unless `--unsafe-force-large-bump`).
- Resets BOTH Readest's `library.json` entries (dual-committed atomically with `.bak` backups)
  AND per-book roaming `<hash>/config.json` CFI / reading location keys cleanly.
- Fix 1.4: Uses `epub_core.safe_kill_readest_only()` (`psutil` cmdline filtering) instead of
  terminating Teams, Outlook, Widgets, or Beetroot WebView2 hosts.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Any, Dict, List, Optional

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core

DEFAULT_SAFE_BUMP_MS = 300_000  # +5 minutes
MAX_SAFE_BUMP_MS = 86_400_000   # +24 hours hard safety cap
_CFI_KEYS = ("lastLocation", "location", "cfi", "progress", "progressPct", "currentPage", "readingProgress")


def list_groups(primary_lib_path: Optional[str] = None) -> List[str]:
    lib_data = epub_core.load_library_json(primary_lib_path)
    groups = sorted({(b.get("groupName") or b.get("groupId") or "").strip() for b in lib_data if isinstance(b, dict)} - {""})
    return groups


def reset_group(
    group_query: str,
    bump_ms: int = DEFAULT_SAFE_BUMP_MS,
    unsafe_force_large_bump: bool = False,
    primary_lib_path: Optional[str] = None,
    mirror_lib_path: Optional[str] = None,
    books_dir: Optional[str] = None,
    ebwebview_dir: Optional[str] = None,
    skip_process_control: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Resets reading progress for all Readest books matching `group_query` safely without 116-day cloud lock."""
    if bump_ms < 0:
        raise ValueError("bump_ms must be non-negative")
    if bump_ms > MAX_SAFE_BUMP_MS and not unsafe_force_large_bump:
        raise ValueError(
            f"Refusing unsafe timestamp bump {bump_ms} ms (> 24h = {MAX_SAFE_BUMP_MS} ms). "
            f"Large future timestamps (~116 days) cause Readest cloud sync to drop real progress!"
        )

    p_lib = primary_lib_path or epub_core.READEST_PRIMARY_LIB_JSON
    m_lib = mirror_lib_path or epub_core.READEST_MIRROR_LIB_JSON
    r_books_dir = books_dir or os.path.dirname(p_lib)

    lib_data = epub_core.load_library_json(p_lib)
    q_low = group_query.strip().lower()
    now_ms = int(time.time() * 1000)

    matched_hashes: List[str] = []
    matched_titles: List[str] = []
    for entry in lib_data:
        if not isinstance(entry, dict):
            continue
        grp = (entry.get("groupName") or entry.get("groupId") or "").lower()
        fp = (entry.get("filePath") or "").lower()
        if q_low in grp or q_low in fp:
            prog = entry.get("progress")
            total = prog[1] if isinstance(prog, list) and len(prog) >= 2 and isinstance(prog[1], (int, float)) else 1
            entry["progress"] = [1, max(1, int(total))]
            prev_ts = int(entry.get("updatedAt") or 0)
            target_ts = max(now_ms, prev_ts) + bump_ms
            entry["updatedAt"] = target_ts
            entry.pop("finishedAt", None)
            entry.pop("lastLocation", None)
            if entry.get("hash"):
                matched_hashes.append(entry["hash"])
            matched_titles.append(entry.get("title") or entry.get("hash") or "Unknown")

    if not matched_titles:
        return {"status": "NO_MATCH", "matched": 0, "bump_ms": bump_ms}

    res: Dict[str, Any] = {
        "status": "DRY_RUN" if dry_run else "RESET",
        "matched": len(matched_titles),
        "titles": matched_titles,
        "bump_ms": bump_ms,
    }
    if dry_run:
        return res

    if not skip_process_control:
        res["killed_pids"] = epub_core.safe_kill_readest_only()

    # Clear local roaming config.json CFI / lastLocation keys
    configs_cleaned = 0
    for bh in matched_hashes:
        cfg_path = os.path.join(r_books_dir, bh, "config.json")
        if os.path.isfile(cfg_path):
            try:
                import json
                with open(cfg_path, "r", encoding="utf-8") as cf:
                    cfg = json.load(cf)
                if isinstance(cfg, dict):
                    for k in _CFI_KEYS:
                        cfg.pop(k, None)
                    cfg["updatedAt"] = now_ms + bump_ms
                    epub_core.atomic_write_json(cfg_path, cfg, make_bak=False)
                    configs_cleaned += 1
            except Exception:
                pass
    res["configs_cleaned"] = configs_cleaned
    res["committed_paths"] = epub_core.atomic_dual_commit_library(
        lib_data,
        primary_path=p_lib,
        mirror_path=m_lib,
    )

    if not skip_process_control:
        res["purged_caches"] = epub_core.purge_readest_caches(ebwebview_dir)
        res["launch_method"] = epub_core.relaunch_readest_detached()

    return res


def main() -> int:
    parser = argparse.ArgumentParser(description="OPS-01 Safe Readest Reading Progress Reset")
    parser.add_argument("--list", action="store_true", help="List available Readest book groups")
    parser.add_argument("--group", default=None, help="Group / Series substring to reset")
    parser.add_argument("--bump-ms", type=int, default=DEFAULT_SAFE_BUMP_MS, help="Safe timestamp bump in ms (default: 300000 = +5 min)")
    parser.add_argument("--unsafe-force-large-bump", action="store_true", help="Allow > 24h timestamp bump (not recommended)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-restart", action="store_true")
    args = parser.parse_args()

    if args.list:
        for grp in list_groups():
            print(f"  - {grp}")
        return 0

    if not args.group:
        parser.error("Provide --group '<Author/Series>' or --list")

    res = reset_group(
        args.group,
        bump_ms=args.bump_ms,
        unsafe_force_large_bump=args.unsafe_force_large_bump,
        skip_process_control=args.no_restart,
        dry_run=args.dry_run,
    )
    print(res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
