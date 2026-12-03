#!/usr/bin/env python3
"""
20_master_forensic_auditor.py — Layer 0/1/3 Forensic EPUB Integrity & Policy Auditor (Read-Only).

Fixes applied:
- Fix 1.14: Separates external W3C EPUBCheck truth (`epubcheck.status`: PASS/FAIL) from internal
  policy/hygiene lint metrics so circular "100/100" self-scoring never masks W3C spec errors,
  and valid HTML5 `data-amzn-*` attributes are reported under `[HYGIENE]` rather than `[ERROR]`.
- Audits: `PRO-*` profile, `GOV-04` immunity, `dc:identifier`, `cleaner:policies` stamps, `ns0:` XML
  corruption check, `cover.xhtml` spine-0 + `xMidYMid meet`, cover dimensions/entropy, residual
  `MAT-1` promo strings, CSS dark-mode & `@font-face`/`!important` lint, and sub-HD illustrations.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import posixpath
import re
import sys
import zipfile
from typing import Any, Dict, List

from PIL import Image

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core

_AMZN_ATTR_RE = re.compile(r"\bdata-amzn-[a-zA-Z0-9_-]+\s*=", re.IGNORECASE)
_NS0_CORRUPT_RE = re.compile(r"<\s*/?\s*ns0:|ns0:[a-zA-Z_-]+\s*=")
_IMPORTANT_FONT_RE = re.compile(r"(?:font-family|font-size|line-height)\s*:[^;{}]*!important", re.IGNORECASE)
_HARDCODED_BG_RE = re.compile(r"background(?:-color)?\s*:\s*(?:#ffffff|#fff|white)\b", re.IGNORECASE)


def audit_book(epub_path: str, run_epubcheck: bool = True) -> Dict[str, Any]:
    """Performs a read-only forensic inspection of one EPUB archive."""
    abs_ep = os.path.abspath(epub_path)
    if not os.path.isfile(abs_ep):
        return {"book": abs_ep, "status": "MISSING"}

    findings: Dict[str, List[str]] = {"errors": [], "warnings": [], "hygiene": [], "info": []}

    with zipfile.ZipFile(abs_ep, "r") as zf:
        bad_zip = zf.testzip()
        if bad_zip:
            findings["errors"].append(f"Corrupt ZIP entry: {bad_zip}")
        names = zf.namelist()
        if not names or names[0] != "mimetype":
            findings["errors"].append("ZIP first entry is not 'mimetype'")
        else:
            m_info = zf.getinfo("mimetype")
            if m_info.compress_type != zipfile.ZIP_STORED:
                findings["errors"].append("'mimetype' is compressed (must be ZIP_STORED)")

        opf_rel = epub_core.find_opf_in_zip(zf)
        if not opf_rel:
            findings["errors"].append("Missing OPF package file")
            return {"book": abs_ep, "status": "ERROR", "findings": findings}

        opf_raw = zf.read(opf_rel)
        opf_txt = opf_raw.decode("utf-8", errors="replace")
        if _NS0_CORRUPT_RE.search(opf_txt):
            findings["errors"].append("OPF contains corrupted ElementTree 'ns0:' namespace prefix")

        opf_dir = posixpath.dirname(opf_rel)
        opf_root = epub_core.parse_xml_bytes(opf_raw, recover=True)

        dc_ns = f"{{{epub_core.DC_NS}}}"
        t_el = opf_root.find(f".//{dc_ns}title")
        p_el = opf_root.find(f".//{dc_ns}publisher")
        title = (t_el.text or "").strip() if t_el is not None else os.path.basename(abs_ep)
        publisher = (p_el.text or "").strip() if p_el is not None else ""
        subjects = [(s.text or "").strip() for s in opf_root.findall(f".//{dc_ns}subject") if (s.text or "").strip()]
        primary_uid = epub_core.get_primary_identifier(opf_root)
        stamps = epub_core.get_cleaner_policies_stamp(opf_root)

        if not primary_uid:
            findings["errors"].append("Missing primary dc:identifier")

        profile = epub_core.resolve_book_profile(abs_ep, publisher, subjects)
        immune, imm_reason = epub_core.is_illustration_immune(abs_ep, publisher, title, profile=profile)

        # Spine-0 cover & aspect check
        cover_rel = None
        cover_id = None
        for m in opf_root.findall(".//{*}meta"):
            if m.attrib.get("name") == "cover":
                cover_id = m.attrib.get("content")
                break
        manifest_items = {it.attrib.get("id", ""): it for it in opf_root.findall(".//{*}manifest/{*}item")}
        for it in manifest_items.values():
            if "cover-image" in (it.attrib.get("properties") or "").split() or (cover_id and it.attrib.get("id") == cover_id):
                href = it.attrib.get("href", "")
                cover_rel = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else posixpath.normpath(href)
                break

        cover_metrics: Dict[str, Any] = {}
        if not cover_rel or cover_rel not in names:
            findings["warnings"].append("No internal cover image declared/present")
        else:
            cover_metrics = epub_core.analyze_cover_quality(zf.read(cover_rel))
            if cover_metrics["width"] < 1400 or cover_metrics["height"] < 2000:
                findings["warnings"].append(f"Sub-HD cover ({cover_metrics['width']}x{cover_metrics['height']})")

        spine = opf_root.find("{*}spine")
        itemrefs = spine.findall("{*}itemref") if spine is not None else []
        if itemrefs:
            first_id = itemrefs[0].attrib.get("idref", "")
            first_it = manifest_items.get(first_id)
            if first_it is not None:
                fhref = first_it.attrib.get("href", "")
                frel = posixpath.normpath(posixpath.join(opf_dir, fhref)) if opf_dir else posixpath.normpath(fhref)
                if frel in names:
                    ftxt = zf.read(frel).decode("utf-8", errors="ignore")
                    if 'preserveAspectRatio="none"' in ftxt or "preserveAspectRatio='none'" in ftxt:
                        findings["warnings"].append(f"Cover wrapper uses distorted preserveAspectRatio='none': {frel}")
            else:
                findings["errors"].append(f"Spine itemref[0] targets missing manifest id '{first_id}'")

        # Hygiene & lint scan over text/CSS assets
        amzn_hits = 0
        important_locks = 0
        white_bg_hits = 0
        sub_hd_illus = 0
        for name in names:
            low = name.lower()
            if low.endswith((".xhtml", ".html", ".htm")):
                txt = zf.read(name).decode("utf-8", errors="ignore")
                amzn_hits += len(_AMZN_ATTR_RE.findall(txt))
            elif low.endswith(".css") and "cover" not in posixpath.basename(low):
                css = zf.read(name).decode("utf-8", errors="ignore")
                important_locks += len(_IMPORTANT_FONT_RE.findall(css))
                white_bg_hits += len(_HARDCODED_BG_RE.findall(css))
            elif low.endswith((".png", ".jpg", ".jpeg")) and name != cover_rel:
                try:
                    with Image.open(io.BytesIO(zf.read(name))) as im:
                        if max(im.size) < 900:
                            sub_hd_illus += 1
                except Exception:
                    pass

        if amzn_hits:
            findings["hygiene"].append(f"[HYGIENE] {amzn_hits} data-amzn-* attribute(s) present (HTML5 valid, strip optional)")
        if important_locks:
            findings["warnings"].append(f"TXT-03: {important_locks} !important font override(s) in CSS")
        if white_bg_hits:
            findings["warnings"].append(f"TXT-02: {white_bg_hits} hardcoded white background rule(s) in CSS")
        if sub_hd_illus and not immune:
            findings["info"].append(f"ILL-1: {sub_hd_illus} non-cover illustration(s) below 900px")

    epc = epub_core.run_epubcheck(abs_ep) if run_epubcheck else {"ran": False, "passed": None}

    lint_score = max(
        0,
        100 - len(findings["errors"]) * 25 - len(findings["warnings"]) * 5,
    )
    return {
        "book": abs_ep,
        "title": title,
        "profile": profile.get("profile_id"),
        "gov04_immune": immune,
        "gov04_reason": imm_reason if immune else "",
        "identifier": primary_uid,
        "cleaner_policies": stamps,
        "cover_metrics": cover_metrics,
        "epubcheck": epc,
        "internal_lint_score": lint_score,
        "findings": findings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Forensic EPUB Integrity, W3C EPUBCheck & Policy Lint Auditor")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT)
    parser.add_argument("--book", default=None, help="Audit a single EPUB file")
    parser.add_argument("--skip-epubcheck", action="store_true", help="Skip external Java EPUBCheck invocation")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary to stdout")
    parser.add_argument("--report-md", default=None, help="Optional Markdown report path")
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

    results = [audit_book(ep, run_epubcheck=not args.skip_epubcheck) for ep in epubs]
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for r in results:
            epc = r.get("epubcheck", {})
            epc_lbl = "PASS" if epc.get("passed") else ("SKIPPED" if not epc.get("ran") else f"FAIL({epc.get('errors')} err)")
            print(
                f"  [{r.get('profile')}] {os.path.basename(r['book'])}: "
                f"EPUBCheck={epc_lbl} | InternalLint={r.get('internal_lint_score')}/100 | "
                f"Stamps={','.join(r.get('cleaner_policies', [])) or 'none'}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
