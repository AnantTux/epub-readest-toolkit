#!/usr/bin/env python3
"""
backfill_readest_cover_hashes.py — Backfill Readest 32-char partialMD5 coverHashes
and 512px JPEG thumbnails (`<bookHash>-<coverHash>.jpg`) across existing Readest
books without touching `.epub` files or reading progress.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core

_MD5_32_RE = re.compile(r"^[0-9a-f]{32}$")


def backfill_cover_hashes(
    primary_lib_path: Optional[str] = None,
    mirror_lib_path: Optional[str] = None,
    books_dir: Optional[str] = None,
    thumbs_dir: Optional[str] = None,
    ebwebview_dir: Optional[str] = None,
    dry_run: bool = False,
    skip_process_control: bool = False,
    skip_relaunch: bool = False,
    clean_stale: bool = False,
    workers: int = 16,
) -> Dict[str, Any]:
    p_lib = primary_lib_path or epub_core.READEST_PRIMARY_LIB_JSON
    m_lib = mirror_lib_path or epub_core.READEST_MIRROR_LIB_JSON
    r_books_dir = books_dir or os.path.dirname(p_lib)
    t_dir = thumbs_dir or epub_core.READEST_LOCAL_THUMBS

    if not dry_run and not skip_process_control:
        killed_pids = epub_core.safe_kill_readest_only()
    else:
        killed_pids = []

    lib_data = epub_core.load_library_json(p_lib)
    os.makedirs(t_dir, exist_ok=True)

    # Phase 1: compute Readest-compatible 32-char partialMD5(cover.png) per live book
    updated_hashes = 0
    already_valid = 0
    missing_cover = 0
    thumb_tasks: List[Tuple[str, str, str]] = []
    valid_thumb_names: Dict[str, str] = {}

    for entry in lib_data:
        if not isinstance(entry, dict) or entry.get("deletedAt"):
            continue
        b_hash = entry.get("hash")
        if not b_hash:
            continue
        cover_png = os.path.join(r_books_dir, b_hash, "cover.png")
        if not os.path.isfile(cover_png):
            missing_cover += 1
            continue

        with open(cover_png, "rb") as cf:
            cov_h = epub_core.compute_readest_partial_md5_bytes(cf.read())

        if entry.get("coverHash") == cov_h:
            already_valid += 1
        else:
            if not dry_run:
                entry["coverHash"] = cov_h
            updated_hashes += 1

        thumb_name = f"{b_hash}-{cov_h}.jpg"
        valid_thumb_names[b_hash] = thumb_name
        thumb_path = os.path.join(t_dir, thumb_name)
        if not os.path.isfile(thumb_path):
            thumb_tasks.append((cover_png, thumb_path, b_hash))

    created_thumbs = 0
    pruned_stale = 0
    failed_thumbs: List[str] = []

    if not dry_run:
        def _build_thumb(task: Tuple[str, str, str]) -> Tuple[str, Optional[str]]:
            src_png, dst_jpg, bh = task
            tmp_jpg = f"{dst_jpg}.tmp_{os.getpid()}"
            try:
                with Image.open(src_png) as im:
                    rgb = im.convert("RGB")
                    rgb.thumbnail((512, 512), Image.Resampling.LANCZOS)
                    rgb.save(tmp_jpg, format="JPEG", quality=85)
                os.replace(tmp_jpg, dst_jpg)
                return ("ok", None)
            except Exception as exc:
                if os.path.exists(tmp_jpg):
                    try:
                        os.remove(tmp_jpg)
                    except OSError:
                        pass
                return ("err", f"{bh}: {exc}")

        if thumb_tasks:
            with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
                for status, err in pool.map(_build_thumb, thumb_tasks):
                    if status == "ok":
                        created_thumbs += 1
                    elif err:
                        failed_thumbs.append(err)

        if clean_stale and os.path.isdir(t_dir):
            for fn in os.listdir(t_dir):
                low = fn.lower()
                if not low.endswith(".jpg"):
                    continue
                if "-" in fn:
                    prefix = fn.split("-", 1)[0]
                    keep_name = valid_thumb_names.get(prefix)
                    if keep_name and fn != keep_name and os.path.isfile(os.path.join(t_dir, keep_name)):
                        try:
                            os.remove(os.path.join(t_dir, fn))
                            pruned_stale += 1
                        except OSError:
                            pass
                else:
                    prefix = fn[:-4]
                    keep_name = valid_thumb_names.get(prefix)
                    if keep_name and os.path.isfile(os.path.join(t_dir, keep_name)):
                        try:
                            os.remove(os.path.join(t_dir, fn))
                            pruned_stale += 1
                        except OSError:
                            pass

        committed = epub_core.atomic_dual_commit_library(
            lib_data,
            primary_path=p_lib,
            mirror_path=m_lib,
        )
        purged_caches = (
            epub_core.purge_readest_caches(ebwebview_dir)
            if not skip_process_control
            else []
        )
        if not skip_process_control and not skip_relaunch:
            epub_core.relaunch_readest_detached()
    else:
        committed = []
        purged_caches = []

    return {
        "status": "DRY_RUN" if dry_run else "BACKFILLED",
        "already_valid_hashes": already_valid,
        "updated_hashes": updated_hashes,
        "missing_covers": missing_cover,
        "missing_thumbnails_needed": len(thumb_tasks),
        "created_thumbnails": created_thumbs,
        "pruned_stale_thumbnails": pruned_stale,
        "failed_thumbnails": failed_thumbs,
        "killed_pids": killed_pids,
        "committed_paths": committed,
        "purged_caches": purged_caches,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Backfill Readest 32-char partialMD5 coverHash & v1 thumbnails cleanly"
    )
    parser.add_argument("--dry-run", action="store_true", help="Inspect without writing files")
    parser.add_argument(
        "--clean-stale",
        action="store_true",
        help="Remove duplicate/stale <bookHash>.jpg and mismatched <bookHash>-*.jpg files once the matching 32-hex thumbnail exists",
    )
    parser.add_argument("--no-restart", action="store_true", help="Skip killing/relaunching Readest")
    args = parser.parse_args()

    res = backfill_cover_hashes(
        dry_run=args.dry_run,
        skip_relaunch=args.no_restart,
        clean_stale=args.clean_stale,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
