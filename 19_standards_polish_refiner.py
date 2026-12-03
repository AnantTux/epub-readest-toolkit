#!/usr/bin/env python3
"""
19_standards_polish_refiner.py — Layer 1 & 2 (STR-01, STR-03, TXT-02, TXT-03):
OPF Refines Upgrade, HTML5/XHTML Hygiene & Standards Polish Engine.

Fixes applied:
- Fix 1.6: Replaces regex OPF `ns0:` band-aids with `lxml.etree` via `epub_core`:
  preserves declared namespaces, converts legacy `opf:role`/`opf:file-as`/`opf:scheme` into
  EPUB 3 `<meta refines="#id">` annotations, and locks primary `dc:identifier`.
- Fix 1.14: Distinguishes true W3C EPUBCheck structural validation (`--epubcheck`) from
  store/Kindle attribute cleanup (`data-amzn-*`, Calibre layout classes), logging those as
  `[HYGIENE]` rather than standards errors.
- Preserves `@font-face` and strips `!important` font overrides cleanly.
"""

from __future__ import annotations

import argparse
import os
import posixpath
import re
import sys
import zipfile
from typing import Any, Dict, List, Optional

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core
import importlib.util

_MOD07_SPEC = importlib.util.spec_from_file_location("css07_19", os.path.join(SCRIPT_DIR, "07_dark_mode_css_hygiene.py"))
_MOD07 = importlib.util.module_from_spec(_MOD07_SPEC)
assert _MOD07_SPEC and _MOD07_SPEC.loader
_MOD07_SPEC.loader.exec_module(_MOD07)

_DATA_AMZN_RE = re.compile(r"""\s+data-amzn[a-zA-Z0-9_-]*\s*=\s*(?:"[^"]*"|'[^']*')""", re.IGNORECASE)
_FONT_FACE_RE = re.compile(r"@font-face\s*\{[^}]*\}", re.IGNORECASE | re.DOTALL)
_CSS_URL_RE = re.compile(r"""url\(\s*(?:"([^"]+)"|'([^']+)'|([^)\s]+))\s*\)""", re.IGNORECASE)


def _strip_broken_font_faces(css_text: str, css_rel: str, valid_archive: set) -> tuple[str, int]:
    """Removes CSS `@font-face` rules whose local `url(...)` assets do not exist in the archive."""
    removed = 0
    css_dir = posixpath.dirname(css_rel.replace("\\", "/").lstrip("./"))

    def _check_block(m: re.Match) -> str:
        nonlocal removed
        block = m.group(0)
        urls = [u for g in _CSS_URL_RE.findall(block) for u in g if u]
        if not urls:
            return block  # e.g. src: local(...)
        local_urls = [u for u in urls if not u.lower().startswith(("http://", "https://", "data:"))]
        if not local_urls:
            return block
        for raw_u in local_urls:
            clean_u = raw_u.split("#", 1)[0].split("?", 1)[0].strip()
            resolved = posixpath.normpath(posixpath.join(css_dir, clean_u)) if css_dir else posixpath.normpath(clean_u)
            resolved = resolved.replace("\\", "/").lstrip("./")
            if resolved in valid_archive:
                return block
        removed += 1
        return ""

    cleaned = _FONT_FACE_RE.sub(_check_block, css_text)
    return cleaned, removed


def polish_book_standards(
    epub_path: str,
    dry_run: bool = False,
    run_epubcheck_after: bool = False,
    backup_root: Optional[str] = None,
) -> Dict[str, Any]:
    abs_ep = os.path.abspath(epub_path)
    if not os.path.isfile(abs_ep):
        return {"status": "ERROR", "reason": f"Not found: {abs_ep}"}

    with zipfile.ZipFile(abs_ep, "r") as zf:
        opf_rel = epub_core.find_opf_in_zip(zf)
        if not opf_rel:
            return {"status": "ERROR", "reason": "No OPF found"}
        file_map = {info.filename: zf.read(info.filename) for info in zf.infolist()}

    opf_dir = posixpath.dirname(opf_rel)
    opf_root = epub_core.parse_xml_bytes(file_map[opf_rel], recover=True)

    structural_changes: List[str] = []
    hygiene_count = 0

    opf_state = epub_core.prepare_opf_part21(opf_root, file_map, opf_rel)
    opf_root = opf_state.get("opf_root", opf_root)
    structural_changes.extend(opf_state["changes"])
    is_epub3 = bool(opf_state["is_epub3"])
    nav_rels = opf_state["nav_rels"]
    ncx_rels = opf_state["ncx_rels"]
    primary_uid = opf_state["primary_uid"]
    spine_arcs = opf_state.get("spine_arcs") or set()
    spine_order = opf_state.get("spine_order") or []
    valid_archive = {k.replace("\\", "/").lstrip("./") for k in file_map.keys()}

    if is_epub3 and not nav_rels:
        synth_nav = epub_core.ensure_epub3_nav_part21(
            opf_root, file_map, opf_rel, nav_rels, ncx_rels, spine_order, spine_arcs
        )
        if synth_nav:
            valid_archive.add(synth_nav.replace("\\", "/").lstrip("./"))
            structural_changes.append(f"Synthesized EPUB 3 Navigation Document: {synth_nav}")

    protected_docs, protected_css = _MOD07._detect_protected_paths(opf_root, opf_dir)

    for rel_name, raw in list(file_map.items()):
        low = rel_name.lower()
        norm_rel = rel_name.replace("\\", "/").lstrip("./")
        if low.endswith(".css"):
            css_txt = raw.decode("utf-8", errors="replace")
            css_txt, broken_ff = _strip_broken_font_faces(css_txt, rel_name, valid_archive)
            if broken_ff:
                structural_changes.append(f"Removed {broken_ff} broken @font-face rule(s): {rel_name}")
            new_css, ch = _MOD07.clean_css_stylesheet(css_txt, is_cover_css=(rel_name in protected_css))
            if ch or broken_ff:
                file_map[rel_name] = new_css.encode("utf-8")
                if ch:
                    structural_changes.append(f"CSS polish: {rel_name}")
        elif low.endswith((".xhtml", ".html", ".htm")):
            txt = raw.decode("utf-8", errors="replace")
            matches = _DATA_AMZN_RE.findall(txt)
            if matches:
                hygiene_count += len(matches)
                txt = _DATA_AMZN_RE.sub("", txt)
            txt, curly_n = epub_core.sanitize_curly_xml_attr_quotes(txt)
            if curly_n:
                structural_changes.append(f"Fixed {curly_n} curly attr quote(s) in {rel_name}")
            if matches or curly_n:
                raw = txt.encode("utf-8")
            new_html, ch2 = _MOD07.clean_xhtml_styles(raw, rel_name, is_protected_doc=(rel_name in protected_docs))
            if ch2:
                raw = new_html
                structural_changes.append(f"XHTML style polish: {rel_name}")
            if norm_rel not in nav_rels:
                polished_raw, ch_list = epub_core.polish_xhtml_part21(
                    raw, rel_name, is_epub3=is_epub3, valid_archive=valid_archive, is_nav=False, spine_arcs=spine_arcs
                )
                if ch_list:
                    raw = polished_raw
                    structural_changes.extend(ch_list)
            file_map[rel_name] = raw

    file_ids = epub_core.collect_xhtml_fragment_ids(file_map)
    frag_changes = epub_core.polish_xhtml_fragments_part21(file_map, nav_rels, file_ids, is_epub3=is_epub3)
    if frag_changes:
        structural_changes.extend(frag_changes)

    if nav_rels or ncx_rels:
        for rel_name in list(file_map.keys()):
            norm_rel = rel_name.replace("\\", "/").lstrip("./")
            if norm_rel in nav_rels:
                polished_nav, nav_changes = epub_core.polish_nav_part21(
                    file_map[rel_name], rel_name, valid_archive=valid_archive, file_ids=file_ids, spine_arcs=spine_arcs
                )
                if nav_changes:
                    file_map[rel_name] = polished_nav
                    structural_changes.extend(nav_changes)
            elif norm_rel in ncx_rels:
                polished_ncx, ncx_changes = epub_core.polish_ncx_part21(
                    file_map[rel_name],
                    rel_name,
                    primary_uid=primary_uid,
                    valid_archive=valid_archive,
                    file_ids=file_ids,
                    spine_arcs=spine_arcs,
                    spine_order=spine_order,
                )
                if ncx_changes:
                    file_map[rel_name] = polished_ncx
                    structural_changes.extend(ncx_changes)

    # Fix OPF <guide><reference href="...#missing_frag"> after post-polish fragment IDs are known
    _guide = opf_root.find(f"{{{epub_core.OPF_NS}}}guide")
    if _guide is None:
        _guide = opf_root.find("{*}guide")
    if _guide is not None:
        for _ref in list(_guide):
            if epub_core._xml_localname(_ref) != "reference":
                continue
            _ghref = (_ref.attrib.get("href") or "").strip()
            if not _ghref or "#" not in _ghref:
                continue
            _t_arc, _frag = epub_core._resolve_archive_href(opf_rel, _ghref)
            if _t_arc and _frag and _t_arc in file_ids and _frag not in file_ids[_t_arc]:
                _xfrag = f"x{_frag}"
                if _xfrag in file_ids[_t_arc]:
                    _ref.attrib["href"] = f"{_ghref.split('#', 1)[0]}#{_xfrag}"
                    structural_changes.append(f"Remapped OPF <guide> fragment #{_frag} -> #{_xfrag}")
                else:
                    _ref.attrib["href"] = _ghref.split("#", 1)[0]
                    structural_changes.append(f"Stripped missing OPF <guide> fragment #{_frag}")

    svg_changes = epub_core.sync_opf_svg_properties_part21(opf_root, file_map, opf_rel)
    if svg_changes:
        structural_changes.extend(svg_changes)

    if dry_run:
        return {
            "status": "DRY_RUN",
            "structural_changes": structural_changes,
            "hygiene_amzn_stripped": hygiene_count,
        }

    epub_core.stamp_cleaner_policy(opf_root, "STR-01", "STR-03")
    file_map[opf_rel] = epub_core.serialize_xml_bytes(opf_root)

    bak_path, before_sha = epub_core.create_originals_backup(
        abs_ep,
        backup_root=backup_root,
        use_sibling_originals=(backup_root is None),
    )
    after_sha = epub_core.write_validated_epub(abs_ep, file_map)

    epc_res = epub_core.run_epubcheck(abs_ep) if run_epubcheck_after else {"ran": False}
    changelog_dir = os.path.abspath(backup_root) if backup_root is not None else os.path.dirname(abs_ep)
    epub_core.append_book_changelog(
        os.path.join(changelog_dir, f"{os.path.splitext(os.path.basename(abs_ep))[0]}_changelog.json"),
        abs_ep,
        "STANDARDS_POLISH_19",
        structural_changes + ([f"[HYGIENE] Stripped {hygiene_count} data-amzn-* attribute(s)"] if hygiene_count else []),
        before_sha256=before_sha,
        after_sha256=after_sha,
        backup_path=bak_path,
        extra={"hygiene_amzn_stripped": hygiene_count, "epubcheck": epc_res},
    )
    return {
        "status": "POLISHED",
        "structural_changes": structural_changes,
        "hygiene_amzn_stripped": hygiene_count,
        "epubcheck": epc_res,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="STR-01/STR-03 Standards Polish & Refines Engine")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT)
    parser.add_argument("--book", default=None, help="Single EPUB path override")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--epubcheck", action="store_true", help="Run W3C EPUBCheck after polish")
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

    for ep in epubs:
        res = polish_book_standards(ep, dry_run=args.dry_run, run_epubcheck_after=args.epubcheck)
        print(
            f"  [{res['status']}] {os.path.basename(ep)}: "
            f"struct={len(res.get('structural_changes', []))}, "
            f"[HYGIENE] amzn={res.get('hygiene_amzn_stripped', 0)}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
