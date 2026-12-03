#!/usr/bin/env python3
"""
21_epubcheck_validator.py — Layer 1 (STR-01):
Official W3C EPUBCheck 5.4.0 Structural Validator Wrapper.

Delegates to `epub_core.run_epubcheck` against bundled `__Scripts__/tools/epubcheck-5.4.0/epubcheck.jar`
so every validation run shares identical JSON parsing and exit-code semantics.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core


def validate_epub(epub_path: str, timeout: int = 60) -> Dict[str, Any]:
    res = epub_core.run_epubcheck(epub_path, timeout=timeout)
    res["book"] = os.path.abspath(epub_path)
    return res


def main() -> int:
    parser = argparse.ArgumentParser(description="STR-01 Official W3C EPUBCheck 5.4.0 Validator")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT)
    parser.add_argument("--book", default=None)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--report", default=None, help="Optional Markdown validation report output")
    args = parser.parse_args()

    epubs: List[str] = []
    if args.book:
        epubs = [args.book]
    elif os.path.isfile(args.target):
        epubs = [args.target]
    else:
        for root, dirs, files in os.walk(args.target):
            dirs[:] = [d for d in dirs if not d.startswith("__") and not d.endswith("_originals")]
            for fn in sorted(files):
                if fn.lower().endswith(".epub"):
                    epubs.append(os.path.join(root, fn))

    results = [validate_epub(ep) for ep in epubs]
    failed = [r for r in results if not r.get("passed")]

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for r in results:
            status = "PASS" if r.get("passed") else ("ERROR" if not r.get("ran") else f"FAIL ({r.get('errors')} err, {r.get('fatal')} fatal)")
            print(f"  [{status}] {os.path.basename(r['book'])}")

    if args.report:
        lines = ["# W3C EPUBCheck Report\n", "| Book | Status | Fatal | Errors | Warnings |", "|---|---|---:|---:|---:|"]
        for r in results:
            st = "PASS" if r.get("passed") else "FAIL"
            lines.append(
                f"| {os.path.basename(r['book'])} | {st} | {r.get('fatal', 0)} | {r.get('errors', 0)} | {r.get('warnings', 0)} |"
            )
        with open(args.report, "w", encoding="utf-8") as rf:
            rf.write("\n".join(lines) + "\n")

    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
