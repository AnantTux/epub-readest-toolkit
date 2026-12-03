#!/usr/bin/env python3
"""
03_toc_and_navigation.py: Table of Contents (TOC) & Landmarks Sidebar Drawer Indexer
Part of the E-Book Collection Standardization Pipeline (Layer: STR-04).

Standards Enforced:
1. Complete Hierarchical & Multi-Volume Navigation:
   - Supports nested toc.ncx (<navPoint> nesting) and EPUB 3 nav.xhtml (nested <ol> lists).
   - Generates Landmarks (<nav epub:type="landmarks">) declaring cover, toc, titlepage, and bodymatter.
2. No Stub TOCs:
   - Flags stub TOCs (<= 2 entries) and checks XML health with namespace-preserving lxml.
"""

import html
import os
import sys
import zipfile
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core


def audit_toc(epub_path: str) -> Dict[str, Any]:
    """Audits NCX depth/entries and EPUB 3 nav.xhtml + landmarks structures cleanly via lxml."""
    result: Dict[str, Any] = {
        "has_ncx": False,
        "has_nav": False,
        "has_landmarks": False,
        "ncx_entries": 0,
        "nav_entries": 0,
        "nested_ncx_depth": 0,
        "is_stub": False,
        "entries": [],
    }
    try:
        with zipfile.ZipFile(epub_path, "r") as z:
            names = z.namelist()
            ncx_files = [n for n in names if n.lower().endswith(".ncx")]
            if ncx_files:
                result["has_ncx"] = True
                try:
                    root = epub_core.parse_xml_bytes(z.read(ncx_files[0]))
                    navpoints = root.findall(".//{*}navPoint")
                    result["ncx_entries"] = len(navpoints)
                    max_depth = 0
                    for np_el in navpoints:
                        depth = 0
                        cur = np_el
                        while cur is not None:
                            if str(cur.tag).endswith("navPoint"):
                                depth += 1
                            cur = cur.getparent()
                        max_depth = max(max_depth, depth)
                        lbl = np_el.find("./{*}navLabel/{*}text")
                        src = np_el.find("./{*}content")
                        if lbl is not None and lbl.text:
                            result["entries"].append({
                                "label": lbl.text.strip(),
                                "src": src.attrib.get("src", "") if src is not None else "",
                                "depth": depth,
                            })
                    result["nested_ncx_depth"] = max_depth
                except Exception as e:
                    print(f"  Warning reading NCX in {epub_path}: {e}")

            nav_files = [n for n in names if "nav" in os.path.basename(n).lower() and n.lower().endswith((".xhtml", ".html"))]
            if nav_files:
                result["has_nav"] = True
                try:
                    nav_bytes = z.read(nav_files[0])
                    nav_txt = nav_bytes.decode("utf-8", errors="ignore")
                    root = epub_core.parse_xml_bytes(nav_bytes, recover=True)
                    result["nav_entries"] = len(root.findall(".//{*}a"))
                    if 'epub:type="landmarks"' in nav_txt or "epub:type='landmarks'" in nav_txt:
                        result["has_landmarks"] = True
                except Exception:
                    pass

            if max(result["ncx_entries"], result["nav_entries"]) <= 2:
                result["is_stub"] = True
    except Exception as e:
        print(f"Error auditing TOC on {epub_path}: {e}")

    return result


def _render_ncx_nodes(nodes: List[Dict[str, Any]], play_counter: List[int], indent: int = 4) -> Tuple[List[str], int]:
    lines: List[str] = []
    max_d = 1
    pad = " " * indent
    for node in nodes:
        idx = play_counter[0]
        play_counter[0] += 1
        label = html.escape(str(node["label"]), quote=False)
        src = html.escape(str(node.get("src") or node.get("href") or ""), quote=True)
        lines.append(f'{pad}<navPoint id="navPoint-{idx}" playOrder="{idx}">')
        lines.append(f'{pad}  <navLabel><text>{label}</text></navLabel>')
        lines.append(f'{pad}  <content src="{src}"/>')
        children = node.get("children") or []
        if children:
            child_lines, child_d = _render_ncx_nodes(children, play_counter, indent + 2)
            lines.extend(child_lines)
            max_d = max(max_d, 1 + child_d)
        lines.append(f"{pad}</navPoint>")
    return lines, max_d


def generate_nested_ncx(title: str, identifier: str, entries: List[Dict[str, Any]]) -> str:
    """Generates an EPUB 2 toc.ncx supporting multi-volume / nested part hierarchies."""
    play_counter = [1]
    nav_lines, depth = _render_ncx_nodes(entries, play_counter)
    safe_title = html.escape(title, quote=False)
    safe_id = html.escape(identifier, quote=True)
    header = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">',
        "  <head>",
        f'    <meta name="dtb:uid" content="{safe_id}"/>',
        f'    <meta name="dtb:depth" content="{depth}"/>',
        '    <meta name="dtb:totalPageCount" content="0"/>',
        '    <meta name="dtb:maxPageNumber" content="0"/>',
        "  </head>",
        f"  <docTitle><text>{safe_title}</text></docTitle>",
        "  <navMap>",
    ]
    return "\n".join(header + nav_lines + ["  </navMap>", "</ncx>"])


def _render_nav_ol(nodes: List[Dict[str, Any]], indent: int = 6) -> List[str]:
    pad = " " * indent
    lines = [f"{pad}<ol>"]
    for node in nodes:
        label = html.escape(str(node["label"]), quote=False)
        src = html.escape(str(node.get("src") or node.get("href") or ""), quote=True)
        children = node.get("children") or []
        if children:
            lines.append(f'{pad}  <li><a href="{src}">{label}</a>')
            lines.extend(_render_nav_ol(children, indent + 4))
            lines.append(f"{pad}  </li>")
        else:
            lines.append(f'{pad}  <li><a href="{src}">{label}</a></li>')
    lines.append(f"{pad}</ol>")
    return lines


def generate_nested_nav(
    title: str,
    entries: List[Dict[str, Any]],
    landmarks: Optional[Dict[str, str]] = None,
    cover_href: Optional[str] = None,
    titlepage_href: Optional[str] = None,
    toc_href: Optional[str] = None,
    bodymatter_href: Optional[str] = None,
) -> str:
    """Generates an EPUB 3 nav.xhtml supporting nested volumes/parts plus landmarks."""
    safe_title = html.escape(title, quote=False)
    toc_ol = _render_nav_ol(entries, indent=4)
    lm = dict(landmarks or {})
    if cover_href and "cover" not in lm:
        lm["cover"] = cover_href
    if titlepage_href and "titlepage" not in lm:
        lm["titlepage"] = titlepage_href
    if toc_href and "toc" not in lm:
        lm["toc"] = toc_href
    if bodymatter_href and "bodymatter" not in lm:
        lm["bodymatter"] = bodymatter_href
    lm_lines: List[str] = []
    if lm:
        lm_lines = ['  <nav epub:type="landmarks" hidden="">', "    <h2>Guide</h2>", "    <ol>"]
        if lm.get("cover"):
            lm_lines.append(f'      <li><a epub:type="cover" href="{html.escape(lm["cover"], quote=True)}">Cover</a></li>')
        if lm.get("titlepage"):
            lm_lines.append(f'      <li><a epub:type="titlepage" href="{html.escape(lm["titlepage"], quote=True)}">Title Page</a></li>')
        if lm.get("toc"):
            lm_lines.append(f'      <li><a epub:type="toc" href="{html.escape(lm["toc"], quote=True)}">Table of Contents</a></li>')
        if lm.get("bodymatter"):
            lm_lines.append(f'      <li><a epub:type="bodymatter" href="{html.escape(lm["bodymatter"], quote=True)}">Begin Reading</a></li>')
        lm_lines.extend(["    </ol>", "  </nav>"])

    return "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<!DOCTYPE html>",
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="en">',
        "<head>",
        f"  <title>{safe_title}</title>",
        "</head>",
        "<body>",
        '  <nav epub:type="toc" id="toc">',
        f"    <h1>{safe_title}</h1>",
        *toc_ol,
        "  </nav>",
        *lm_lines,
        "</body>",
        "</html>",
    ])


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


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="STR-02/04 TOC & Landmarks Navigation Auditor")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT, help="EPUB file or directory")
    parser.add_argument("--dry-run", action="store_true", help="Read-only audit mode (accepted for pipeline parity)")
    args = parser.parse_args()

    epubs = iter_target_epubs(args.target)
    if not epubs:
        print(f"No EPUBs found under {args.target}")
        raise SystemExit(1)

    stub_count = 0
    for ep in epubs:
        audit = audit_toc(ep)
        if audit["is_stub"]:
            stub_count += 1
        if len(epubs) == 1 or audit["is_stub"] or not audit["has_landmarks"]:
            print(f"TOC Audit for {os.path.basename(ep)}:")
            print(f"  Has NCX: {audit['has_ncx']} (Entries: {audit['ncx_entries']}, Depth: {audit['nested_ncx_depth']})")
            print(f"  Has EPUB3 Nav: {audit['has_nav']} (Entries: {audit['nav_entries']}, Landmarks: {audit['has_landmarks']})")
            print(f"  Is Stub / Incomplete: {audit['is_stub']}")
            for e in audit["entries"][:5]:
                print(f"    - [d{e['depth']}] {e['label']} -> {e['src']}")
    print(f"TOC audit complete across {len(epubs)} EPUB(s); stub/incomplete={stub_count}.")
