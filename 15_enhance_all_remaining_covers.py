#!/usr/bin/env python3
"""
15_enhance_all_remaining_covers.py — Layer 3 (COV-1 & COV-2):
Audits remaining sub-HD covers and optionally applies Tier B upscaling only when explicitly opted in.

Fixes applied:
- Replaces hardcoded `scripts/tools/realesrgan` path with `epub_core.BUNDLED_REALESRGAN_EXE`.
- Enforces POLICY COV-1 & COV-2: never blindly upgrades clean covers or injects AI artwork without
  `--allow-ai` + Tier B opt-in; writes `COVER_UNRESOLVED.md` & `COVER_REPORT.md` cleanly.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any, Dict, List

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core
import importlib.util

_MOD13_SPEC = importlib.util.spec_from_file_location(
    "cover_enhancer_13",
    os.path.join(SCRIPT_DIR, "13_batch_ai_cover_enhancer.py"),
)
_MOD13 = importlib.util.module_from_spec(_MOD13_SPEC)
assert _MOD13_SPEC and _MOD13_SPEC.loader
_MOD13_SPEC.loader.exec_module(_MOD13)


def main() -> int:
    parser = argparse.ArgumentParser(description="COV-1/COV-2 Remaining Sub-HD Cover Audit & Tier-B Helper")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT)
    parser.add_argument("--allow-ai", action="store_true", help="Permit Tier B AI upscaling where opted in")
    parser.add_argument("--opt-in-all", action="store_true", help="Allow all sub-HD covers as Tier B opt-ins")
    parser.add_argument("--min-height", type=int, default=1800)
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
        res = _MOD13.enhance_cover_with_cov1_guard(
            ep,
            allow_ai=args.allow_ai,
            opt_in_all=args.opt_in_all,
            min_height=args.min_height,
            min_width=round(args.min_height * 0.65),
            dry_run=args.dry_run,
        )
        results.append(res)

    out_dir = args.target if os.path.isdir(args.target) else os.path.dirname(os.path.abspath(args.target))
    if not args.dry_run:
        _MOD13.write_cover_reports(results, out_dir)
    print(f"Audited {len(results)} EPUB cover(s). Reports saved under {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
