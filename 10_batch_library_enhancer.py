#!/usr/bin/env python3
"""
10_batch_library_enhancer.py — Multi-Layer Structural & Aesthetic Enhancement Engine.

Fixes applied:
- Fix 1.1 / GOV-04: Protects Light Novels and immune series from opening-spine/frontmatter pruning.
- Fix 1.6: Migrates OPF handling from `xml.etree.ElementTree` to `lxml.etree` via `epub_core`,
  preserving namespaces (zero `ns0:`), converting legacy `opf:role`/`opf:file-as`/`opf:scheme`
  attributes to EPUB 3 `<meta refines>`, and preserving primary `dc:identifier`.
- Applies SVG `preserveAspectRatio="xMidYMid meet"` aspect lock, `<guide>` & EPUB 3 landmarks
  (`cover`, `toc`, `titlepage`, `bodymatter`), dark-mode CSS hygiene (excluding cover/code/callouts),
  and `!important` font lock removal while preserving `@font-face`.
- Fixes legacy `"scripts"` directory exclude filter to skip `__*` and `*_originals`.
"""

from __future__ import annotations

import argparse
import os
import posixpath
import re
import sys
import zipfile
from typing import Any, Dict, List, Optional, Tuple

import lxml.etree as LET

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core
import importlib.util

_MOD07_SPEC = importlib.util.spec_from_file_location("css07", os.path.join(SCRIPT_DIR, "07_dark_mode_css_hygiene.py"))
_MOD07 = importlib.util.module_from_spec(_MOD07_SPEC)
assert _MOD07_SPEC and _MOD07_SPEC.loader
_MOD07_SPEC.loader.exec_module(_MOD07)

_RE_PRESERVE_AR = re.compile(r'preserveAspectRatio\s*=\s*(?:"[^"]*"|\'[^\']*\')', re.IGNORECASE)
_TEXT_TAG_STRIP = re.compile(r"<[^>]+>")


def _clean_trailing_boundary_artifacts(html: str) -> str:
    """Delegates trailing blank-page purge (POLICY BLANK-1) to epub_core."""
    return epub_core.clean_trailing_boundary_artifacts(html)


def _polish_subtle_typography(html: str) -> str:
    """Delegates inline tag spacing, contraction quotes, and prose em-dashes (POLICY TXT-06) to epub_core."""
    return epub_core.polish_subtle_typography(html)


def _detect_first_bodymatter_href(manifest_items: Dict[str, Any], spine: Any, opf_dir: str, file_map: Dict[str, bytes]) -> Optional[str]:
    front_kw = ("cover", "title", "copyright", "dedication", "epigraph", "toc", "nav", "contents", "half-title", "halftitle")
    for ir in spine.findall("{*}itemref"):
        idref = ir.attrib.get("idref", "")
        item = manifest_items.get(idref)
        if item is None:
            continue
        href = item.attrib.get("href", "")
        base = posixpath.basename(href).lower()
        if any(k in base for k in front_kw):
            continue
        return href
    return None


def _ensure_landmarks_nav(nav_bytes: bytes, cover_href: Optional[str], toc_href: str, text_href: Optional[str]) -> Tuple[bytes, bool]:
    try:
        tree = epub_core.parse_xml_bytes(nav_bytes, recover=True)
    except Exception:
        return nav_bytes, False

    epub_type_attr = f"{{{epub_core.EPUB_NS}}}type"
    for nav in tree.findall(".//{*}nav"):
        if nav.attrib.get(epub_type_attr) == "landmarks" or nav.attrib.get("epub:type") == "landmarks":
            return nav_bytes, False

    if not tree.nsmap.get("epub"):
        new_nsmap = dict(tree.nsmap)
        new_nsmap["epub"] = epub_core.EPUB_NS
        new_root = LET.Element(tree.tag, attrib=dict(tree.attrib), nsmap=new_nsmap)
        new_root.text = tree.text
        new_root.tail = tree.tail
        for ch in list(tree):
            new_root.append(ch)
        tree = new_root

    body = tree.find("{*}body")
    if body is None:
        return nav_bytes, False

    xhtml_ns = LET.QName(tree).namespace or epub_core.XHTML_NS
    nav_el = LET.SubElement(
        body,
        f"{{{xhtml_ns}}}nav",
        {epub_type_attr: "landmarks", "id": "landmarks", "hidden": ""},
    )
    h2 = LET.SubElement(nav_el, f"{{{xhtml_ns}}}h2")
    h2.text = "Landmarks"
    ol = LET.SubElement(nav_el, f"{{{xhtml_ns}}}ol")

    def _add_li(etype: str, href: str, label: str) -> None:
        li = LET.SubElement(ol, f"{{{xhtml_ns}}}li")
        a = LET.SubElement(li, f"{{{xhtml_ns}}}a", {epub_type_attr: etype, "href": href})
        a.text = label

    if cover_href:
        _add_li("cover", cover_href, "Cover")
    _add_li("toc", toc_href, "Table of Contents")
    if text_href:
        _add_li("bodymatter", text_href, "Begin Reading")

    return epub_core.serialize_xml_bytes(tree, xml_declaration=True, encoding="utf-8"), True


def enhance_book(
    epub_path: str,
    dry_run: bool = False,
    force: bool = False,
    backup_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Runs consolidated Layer 1-3 polish on a single EPUB using GOV-04 immunity and lxml AST."""
    abs_ep = os.path.abspath(epub_path)
    if not os.path.isfile(abs_ep):
        return {"status": "ERROR", "reason": f"Not found: {abs_ep}", "changes": 0}

    with zipfile.ZipFile(abs_ep, "r") as zf:
        opf_rel = epub_core.find_opf_in_zip(zf)
        if not opf_rel:
            return {"status": "ERROR", "reason": "No OPF found", "changes": 0}
        file_map = {info.filename: zf.read(info.filename) for info in zf.infolist()}

    opf_dir = posixpath.dirname(opf_rel)
    opf_root = epub_core.parse_xml_bytes(file_map[opf_rel], recover=True)
    stamps = epub_core.get_cleaner_policies_stamp(opf_root)
    if "STR-01" in stamps and "TXT-03" in stamps and not force:
        return {"status": "ALREADY_STAMPED", "changes": 0}

    dc_ns = f"{{{epub_core.DC_NS}}}"
    t_el = opf_root.find(f".//{dc_ns}title")
    p_el = opf_root.find(f".//{dc_ns}publisher")
    title = (t_el.text or "").strip() if t_el is not None else ""
    publisher = (p_el.text or "").strip() if p_el is not None else ""
    profile = epub_core.resolve_book_profile(abs_ep, publisher)
    immune, _ = epub_core.is_illustration_immune(abs_ep, publisher, title, profile=profile)

    changes: List[str] = []
    manifest = opf_root.find("{*}manifest")
    spine = opf_root.find("{*}spine")
    if manifest is None or spine is None:
        return {"status": "ERROR", "reason": "Missing manifest or spine", "changes": 0}

    manifest_by_id = {item.attrib.get("id", ""): item for item in manifest.findall("{*}item") if item.attrib.get("id")}
    protected_docs, protected_css = _MOD07._detect_protected_paths(opf_root, opf_dir)

    # 1. Opening obsolete duplicate-cover spine pruner (STRICTLY skipped for GOV-04 immune LNs/series!)
    if not immune:
        itemrefs = spine.findall("{*}itemref")
        # Check index 1..2 only; keep spine[0] canonical cover intact
        for idx in (1, 2):
            if idx >= len(itemrefs):
                continue
            idref = itemrefs[idx].attrib.get("idref", "")
            item = manifest_by_id.get(idref)
            if item is None:
                continue
            href = item.attrib.get("href", "")
            rel = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else posixpath.normpath(href)
            if rel in file_map and rel.lower().endswith((".xhtml", ".html")):
                raw_txt = file_map[rel].decode("utf-8", errors="ignore")
                plain = re.sub(r"\s+", " ", _TEXT_TAG_STRIP.sub(" ", raw_txt)).strip()
                has_img = bool(re.search(r"<img|<image", raw_txt, re.I))
                is_map_or_art = any(k in rel.lower() for k in ("map", "illus", "frontis", "character", "title"))
                if has_img and len(plain) < 20 and not is_map_or_art and "cover" in raw_txt.lower():
                    spine.remove(itemrefs[idx])
                    changes.append(f"Pruned duplicate opening cover spine ref: {rel}")
                    break

    # 2. Aspect ratio xMidYMid meet lock + CSS hygiene (protecting cover/code/callouts)
    for rel_name, raw in list(file_map.items()):
        low = rel_name.lower()
        if low.endswith(".css"):
            new_css, ch = _MOD07.clean_css_stylesheet(
                raw.decode("utf-8", errors="replace"),
                is_cover_css=(rel_name in protected_css),
            )
            if ch:
                file_map[rel_name] = new_css.encode("utf-8")
                changes.append(f"CSS hygiene: {rel_name}")
        elif low.endswith((".xhtml", ".html", ".htm")):
            txt = raw.decode("utf-8", errors="replace")
            orig_txt = txt
            if "preserveAspectRatio" in txt:
                fixed_ar = _RE_PRESERVE_AR.sub('preserveAspectRatio="xMidYMid meet"', txt)
                if fixed_ar != txt:
                    txt = fixed_ar
                    changes.append(f"Aspect ratio lock: {rel_name}")

            # Blank-page trailing artifact cleanse (BLANK-1)
            cleaned_boundary = _clean_trailing_boundary_artifacts(txt)
            if cleaned_boundary != txt:
                txt = cleaned_boundary
                changes.append(f"Purged trailing blank boundary tags: {rel_name}")

            # Subtle typography & spacing polish (TXT-06)
            polished = _polish_subtle_typography(txt)
            if polished != txt:
                txt = polished
                changes.append(f"Polished typography & spacing: {rel_name}")

            new_html, ch2 = _MOD07.clean_xhtml_styles(txt.encode("utf-8"), rel_name, is_protected_doc=(rel_name in protected_docs))
            if ch2:
                txt = new_html.decode("utf-8", errors="replace")
                changes.append(f"XHTML style hygiene: {rel_name}")

            if txt != orig_txt:
                file_map[rel_name] = txt.encode("utf-8")

    # 3. OPF namespaces, EPUB 3 refines upgrade, primary dc:identifier lock & <guide>/landmarks
    orig_uid = epub_core.get_primary_identifier(opf_root)
    epub_core.ensure_opf_namespaces(opf_root)
    converted = epub_core.upgrade_opf_legacy_attributes_to_epub3(opf_root)
    if converted:
        changes.append(f"Upgraded {converted} opf:* attribute(s) to EPUB 3 meta refines")
    epub_core.preserve_primary_identifier(opf_root, orig_uid)

    opf_ns = LET.QName(opf_root).namespace or epub_core.OPF_NS
    guide = opf_root.find("{*}guide")
    if guide is None:
        guide = LET.SubElement(opf_root, f"{{{opf_ns}}}guide")
    ref_types = {r.attrib.get("type"): r for r in guide.findall("{*}reference")}

    first_href = None
    first_ir = spine.find("{*}itemref")
    if first_ir is not None and first_ir.attrib.get("idref") in manifest_by_id:
        first_href = manifest_by_id[first_ir.attrib["idref"]].attrib.get("href")
    if first_href and "cover" not in ref_types and "cover" in first_href.lower():
        LET.SubElement(guide, f"{{{opf_ns}}}reference", {"type": "cover", "title": "Cover", "href": first_href})
        changes.append("Added cover guide reference")

    body_href = _detect_first_bodymatter_href(manifest_by_id, spine, opf_dir, file_map)
    if body_href and "text" not in ref_types:
        LET.SubElement(guide, f"{{{opf_ns}}}reference", {"type": "text", "title": "Begin Reading", "href": body_href})
        changes.append(f"Added Begin Reading guide ref: {body_href}")

    # Inject EPUB 3 landmarks into nav document if EPUB 3
    if opf_root.attrib.get("version", "").startswith("3"):
        for item in manifest.findall("{*}item"):
            if "nav" in (item.attrib.get("properties") or "").split():
                nhref = item.attrib.get("href", "")
                nrel = posixpath.normpath(posixpath.join(opf_dir, nhref)) if opf_dir else posixpath.normpath(nhref)
                if nrel in file_map:
                    rel_to_nav = posixpath.dirname(nhref)
                    cov_rel_nav = posixpath.relpath(first_href, rel_to_nav) if first_href else None
                    txt_rel_nav = posixpath.relpath(body_href, rel_to_nav) if body_href else None
                    new_nav, n_ch = _ensure_landmarks_nav(file_map[nrel], cov_rel_nav, posixpath.basename(nhref), txt_rel_nav)
                    if n_ch:
                        file_map[nrel] = new_nav
                        changes.append(f"Added EPUB 3 landmarks: {nrel}")
                break

    if dry_run:
        return {"status": "DRY_RUN", "changes": len(changes), "details": changes, "immune": immune}

    epub_core.stamp_cleaner_policy(opf_root, "STR-01", "STR-02", "TXT-02", "TXT-03")
    file_map[opf_rel] = epub_core.serialize_xml_bytes(opf_root)

    bak_path, before_sha = epub_core.create_originals_backup(
        abs_ep,
        backup_root=backup_root,
        use_sibling_originals=(backup_root is None),
    )
    after_sha = epub_core.write_validated_epub(abs_ep, file_map)
    epub_core.append_book_changelog(
        os.path.join(os.path.dirname(abs_ep), f"{os.path.splitext(os.path.basename(abs_ep))[0]}_changelog.json"),
        abs_ep,
        "BATCH_LIBRARY_ENHANCE",
        changes or ["Verified structure, OPF refines, landmarks, and CSS hygiene"],
        before_sha256=before_sha,
        after_sha256=after_sha,
        backup_path=bak_path,
    )
    return {"status": "ENHANCED", "changes": len(changes), "details": changes, "immune": immune}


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
    parser = argparse.ArgumentParser(description="Consolidated EPUB Structural & CSS Library Enhancer")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT)
    parser.add_argument("--book", default=None, help="Single EPUB path override")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    epubs = [args.book] if args.book else iter_target_epubs(args.target)
    mod = 0
    for ep in epubs:
        res = enhance_book(ep, dry_run=args.dry_run, force=args.force)
        if res.get("changes", 0) > 0:
            mod += 1
            print(f"  [{res['status']}] {os.path.basename(ep)}: {res['changes']} improvement(s)")
    print(f"Library enhancement complete: {mod}/{len(epubs)} book(s) updated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
