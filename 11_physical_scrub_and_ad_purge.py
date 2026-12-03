#!/usr/bin/env python3
"""
11_physical_scrub_and_ad_purge.py — Layer 0/1/2 (POLICY MAT-1):
Unified Physical Backmatter Scrub, Orphan Purge, and Link Hygiene.

Aligned with `04_backmatter_ad_cleanse.py` and `epub_core.classify_mat1_document`:
- Enforces GOV-04 Light Novel shield (never strips LN backmatter/foldouts).
- Preserves retail Keep-list items (`About the Author`, author bio, `Acknowledgments`, and
  plain-text `Also by` lists with commercial store/tracking links unwrapped via
  `strip_store_links_preserve_text`).
- Never removes the last remaining copyright page (`count_copyright_documents`).
- Routes borderline candidates to `REVIEW_NEEDED.md` without automatic deletion.
- Atomically removes verified commercial ads, newsletters, and unrelated teasers across
  `<manifest>`, `<spine>`, `<guide>`, `toc.ncx`, `nav.xhtml`, and orphaned ZIP files/images.
- Fixes `xml.etree.ElementTree` `ns0:` corruption via `lxml.etree` and fixes stale `scripts` filter.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import List

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core
import importlib.util

_MOD04_SPEC = importlib.util.spec_from_file_location(
    "backmatter04",
    os.path.join(SCRIPT_DIR, "04_backmatter_ad_cleanse.py"),
)
_MOD04 = importlib.util.module_from_spec(_MOD04_SPEC)
assert _MOD04_SPEC and _MOD04_SPEC.loader
_MOD04_SPEC.loader.exec_module(_MOD04)

# Re-export canonical MAT-1 helpers for callers importing module 11
cleanse_book = _MOD04.cleanse_book


def iter_target_epubs(target_path: str) -> List[str]:
    if os.path.isfile(target_path):
        return [target_path] if target_path.lower().endswith(".epub") else []
    out: List[str] = []
    for root, dirs, files in os.walk(target_path):
        dirs[:] = [
            d for d in dirs
            if not d.startswith("__") and not d.endswith("_originals") and d not in ("epub_cleaner", "completeness_auditor")
        ]
        for fn in sorted(files):
            if fn.lower().endswith(".epub"):
                out.append(os.path.join(root, fn))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="POLICY MAT-1 Physical Dead-Weight & Orphan Cleanse")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT)
    parser.add_argument("--book", default=None, help="Single EPUB path override")
    parser.add_argument("--dry-run", action="store_true", help="Inspect without modifying EPUBs")
    parser.add_argument("--review-md", default=None, help="Path to write REVIEW_NEEDED.md borderlines")
    args = parser.parse_args()

    epubs = [args.book] if args.book else iter_target_epubs(args.target)
    base_dir = args.target if os.path.isdir(args.target) else os.path.dirname(os.path.abspath(args.target if not args.book else args.book))
    review_path = args.review_md or os.path.join(base_dir, "REVIEW_NEEDED.md")

    all_review: List[str] = []
    removed_total = 0
    unwrapped_total = 0

    for ep in epubs:
        res = _MOD04.cleanse_book(ep, dry_run=args.dry_run)
        removed_total += len(res.get("removed_docs", []))
        unwrapped_total += res.get("links_unwrapped", 0)
        for rev in res.get("review_needed", []):
            all_review.append(f"- `{os.path.basename(ep)}`: `{rev}`")
        if res.get("removed_docs") or res.get("links_unwrapped"):
            print(
                f"  [{res['status']}] {os.path.basename(ep)}: "
                f"-{len(res.get('removed_docs', []))} ad/teaser(s), "
                f"{res.get('links_unwrapped', 0)} link(s) unwrapped"
            )

    if all_review and not args.dry_run:
        with open(review_path, "w", encoding="utf-8") as rf:
            rf.write("# REVIEW_NEEDED (MAT-1 Borderline Front/Backmatter)\n\n" + "\n".join(all_review) + "\n")

    print(
        f"MAT-1 Physical Scrub finished across {len(epubs)} EPUB(s): "
        f"{removed_total} ad doc(s) purged, {unwrapped_total} store link(s) unwrapped, "
        f"{len(all_review)} borderline item(s)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
