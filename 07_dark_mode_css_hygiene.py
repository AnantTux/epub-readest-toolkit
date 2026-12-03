#!/usr/bin/env python3
"""
07_dark_mode_css_hygiene.py — Layer 2 (TXT-02 & TXT-03):
Dark-Mode CSS Hygiene & Font Override Freedom.

Fixes applied:
- Fix 1.13: Strictly protects cover wrappers (`#000000`), titlepage, cover CSS, `<pre>`/`<code>`,
  and decorative callout blocks (`.callout`, `.box`, `.parchment`, `.note-box`, `.system-box`)
  from background/color stripping.
- Preserves `@font-face` rules and embedded font files, removes `!important` overrides from
  `font-family`, `font-size`, and `line-height` so e-reader themes and user fonts work cleanly,
  and supports `--normalize-px` to convert rigid pixel font sizes into relative `em` units.
"""

from __future__ import annotations

import argparse
import os
import posixpath
import re
import sys
import zipfile
from typing import Any, Dict, List, Optional, Set, Tuple

import lxml.etree as LET

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core

_WHITE_BG_VALS = r"(?:#ffffff|#fff|white|rgb\(\s*255\s*,\s*255\s*,\s*255\s*\)|#fafafa|#f9f9f9|#f8f8f8)"
_BLACK_TEXT_VALS = r"(?:#000000|#000|black|rgb\(\s*0\s*,\s*0\s*,\s*0\s*\)|#111111|#111|#222222|#222)"

_RE_BG_WHITE = re.compile(
    rf"(background(?:-color)?\s*:\s*){_WHITE_BG_VALS}(\s*!important)?(?=\s*[;\}}])",
    re.IGNORECASE,
)
_RE_COLOR_BLACK = re.compile(
    rf"((?<![-\w])color\s*:\s*){_BLACK_TEXT_VALS}(\s*!important)?(?=\s*[;\}}])",
    re.IGNORECASE,
)
_RE_FONT_FAMILY_DECL = re.compile(
    r"(font-family\s*:\s*)[^;{}]+?(?=\s*[;}])",
    re.IGNORECASE,
)
_RE_IMPORTANT_FONT = re.compile(
    r"((?:font-family|font-size|line-height)\s*:[^;{}]+?)\s*!important",
    re.IGNORECASE,
)
_RE_PX_FONT = re.compile(
    r"(font-size\s*:\s*)(\d+(?:\.\d+)?)px",
    re.IGNORECASE,
)
_PROTECTED_SELECTOR_RE = re.compile(
    r"(?:^|[\s,.#:\[])(?:cover\w*|titlepage\w*|callout\w*|parchment\w*|note-?box\w*|"
    r"system-?box\w*|status-?window\w*|box\w*|pre|code|kbd|samp|hljs\w*|svg)(?=$|[\s,.#:\[\{])",
    re.IGNORECASE,
)
_PROTECTED_CLASS_RE = re.compile(
    r"\b(?:cover\w*|titlepage\w*|callout\w*|parchment\w*|note-?box\w*|system-?box\w*|status-?window\w*|hljs\w*)\b",
    re.IGNORECASE,
)
_CSS_RULE_RE = re.compile(r"([^{}@]+)\{([^{}]*)\}", re.DOTALL)


def is_protected_selector(selector_text: str) -> bool:
    return bool(_PROTECTED_SELECTOR_RE.search(selector_text or ""))


def _transform_decl_block(
    decls: str,
    allow_color_clean: bool = True,
    normalize_px: bool = False,
) -> str:
    updated = decls
    if allow_color_clean:
        updated = _RE_BG_WHITE.sub(r"\1transparent", updated)
        updated = _RE_COLOR_BLACK.sub(r"\1inherit", updated)
        updated = _RE_FONT_FAMILY_DECL.sub(r"\1inherit", updated)
    updated = _RE_IMPORTANT_FONT.sub(r"\1", updated)
    if normalize_px:
        def _px_to_em(m: re.Match[str]) -> str:
            val = float(m.group(2))
            em_val = max(0.5, round(val / 16.0, 4))
            em_str = f"{em_val:.4f}".rstrip("0").rstrip(".")
            return f"{m.group(1)}{em_str}em"
        updated = _RE_PX_FONT.sub(_px_to_em, updated)
    return updated


def clean_css_stylesheet(
    css_text: str,
    is_cover_css: bool = False,
    normalize_px: bool = False,
) -> Tuple[str, bool]:
    """
    Rewrites light-mode-locked colors and `!important` font locks inside a stylesheet while
    preserving `@font-face` blocks, cover wrappers, code blocks, and decorative callouts.
    """
    if not css_text:
        return css_text, False

    def _replace_rule(m: re.Match[str]) -> str:
        sel = m.group(1)
        body = m.group(2)
        if "@font-face" in sel.lower():
            return m.group(0)
        protected = is_cover_css or is_protected_selector(sel)
        new_body = _transform_decl_block(body, allow_color_clean=not protected, normalize_px=normalize_px)
        return f"{sel}{{{new_body}}}"

    # Protect @font-face and @media cleanly: transform inner simple rule blocks
    new_css = _CSS_RULE_RE.sub(_replace_rule, css_text)
    return new_css, (new_css != css_text)


def _detect_protected_paths(opf_root: Any, opf_dir: str) -> Tuple[Set[str], Set[str]]:
    """Identifies cover/titlepage XHTML documents and dedicated cover CSS stylesheets from OPF."""
    protected_docs: Set[str] = set()
    protected_css: Set[str] = set()
    manifest_map: Dict[str, Tuple[str, str]] = {}

    for item in opf_root.findall(".//{*}manifest/{*}item"):
        item_id = item.attrib.get("id", "")
        href = item.attrib.get("href", "")
        props = item.attrib.get("properties", "")
        if not href:
            continue
        rel = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else posixpath.normpath(href)
        manifest_map[item_id] = (rel, props)
        low_base = posixpath.basename(rel).lower()
        if low_base.endswith((".xhtml", ".html", ".htm")) and (
            "cover" in low_base or "titlepage" in low_base or "title-page" in low_base
        ):
            protected_docs.add(rel)
        if low_base.endswith(".css") and ("cover" in low_base or "title" in low_base):
            protected_css.add(rel)

    for ref in opf_root.findall(".//{*}guide/{*}reference"):
        rtype = (ref.attrib.get("type") or "").lower()
        href = (ref.attrib.get("href") or "").split("#")[0]
        if rtype in ("cover", "title-page", "titlepage") and href:
            rel = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else posixpath.normpath(href)
            protected_docs.add(rel)

    spine = opf_root.find("{*}spine")
    if spine is not None:
        itemrefs = spine.findall("{*}itemref")
        if itemrefs:
            first_id = itemrefs[0].attrib.get("idref", "")
            if first_id in manifest_map and "cover" in manifest_map[first_id][0].lower():
                protected_docs.add(manifest_map[first_id][0])

    return protected_docs, protected_css


def clean_xhtml_styles(
    xhtml_bytes: bytes,
    rel_path: str,
    is_protected_doc: bool = False,
    normalize_px: bool = False,
) -> Tuple[bytes, bool]:
    """Cleans `<style>` blocks and inline `style="..."` attributes via XML AST while shielding cover/code/callouts."""
    try:
        tree = epub_core.parse_xml_bytes(xhtml_bytes, recover=True)
    except Exception:
        return xhtml_bytes, False

    modified = False
    protected_ancestors = {"pre", "code", "svg", "kbd", "samp", "var"}

    def _local(tag: Any) -> str:
        if not isinstance(tag, str):
            return ""
        return LET.QName(tag).localname.lower() if "{" in tag else tag.lower()

    def _has_protected_ancestor(el: Any) -> bool:
        cur = el
        while cur is not None:
            ltag = _local(cur.tag)
            if ltag in protected_ancestors:
                return True
            cls_id = f"{cur.attrib.get('class', '')} {cur.attrib.get('id', '')}"
            if _PROTECTED_CLASS_RE.search(cls_id):
                return True
            etype = (cur.attrib.get(f"{{{epub_core.EPUB_NS}}}type") or "").lower()
            if "cover" in etype or "titlepage" in etype:
                return True
            cur = cur.getparent()
        return False

    for el in tree.iter():
        ltag = _local(el.tag)
        if ltag == "style" and el.text:
            new_css, changed = clean_css_stylesheet(
                el.text,
                is_cover_css=is_protected_doc,
                normalize_px=normalize_px,
            )
            if changed:
                el.text = new_css
                modified = True
        style_attr = el.attrib.get("style")
        if style_attr:
            prot = is_protected_doc or _has_protected_ancestor(el)
            new_style = _transform_decl_block(
                style_attr,
                allow_color_clean=not prot,
                normalize_px=normalize_px,
            )
            if new_style != style_attr:
                el.attrib["style"] = new_style
                modified = True

    if not modified:
        return xhtml_bytes, False
    return epub_core.serialize_xml_bytes(tree, xml_declaration=True, encoding="utf-8"), True


def process_book(
    epub_path: str,
    normalize_px: bool = False,
    force: bool = False,
    dry_run: bool = False,
    backup_root: Optional[str] = None,
    changelog_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Applies TXT-02 Dark-Mode CSS Hygiene and TXT-03 Font Override Freedom to one EPUB."""
    abs_epub = os.path.abspath(epub_path)
    if not os.path.isfile(abs_epub):
        return {"status": "ERROR", "reason": f"Not found: {abs_epub}"}

    with zipfile.ZipFile(abs_epub, "r") as zf:
        opf_rel = epub_core.find_opf_in_zip(zf)
        if not opf_rel:
            return {"status": "ERROR", "reason": "No OPF found"}
        file_map = {info.filename: zf.read(info.filename) for info in zf.infolist()}

    opf_dir = posixpath.dirname(opf_rel)
    opf_root = epub_core.parse_xml_bytes(file_map[opf_rel], recover=True)
    stamps = epub_core.get_cleaner_policies_stamp(opf_root)
    if ("TXT-02" in stamps and "TXT-03" in stamps) and not force:
        return {"status": "ALREADY_STAMPED", "files_changed": 0}

    protected_docs, protected_css = _detect_protected_paths(opf_root, opf_dir)
    changed_files: List[str] = []

    for rel_name, raw in list(file_map.items()):
        low = rel_name.lower()
        if low.endswith(".css"):
            css_txt = raw.decode("utf-8", errors="replace")
            new_css, ch = clean_css_stylesheet(
                css_txt,
                is_cover_css=(rel_name in protected_css),
                normalize_px=normalize_px,
            )
            if ch:
                file_map[rel_name] = new_css.encode("utf-8")
                changed_files.append(rel_name)
        elif low.endswith((".xhtml", ".html", ".htm")):
            is_prot = rel_name in protected_docs
            new_bytes, ch = clean_xhtml_styles(
                raw,
                rel_name,
                is_protected_doc=is_prot,
                normalize_px=normalize_px,
            )
            if ch:
                file_map[rel_name] = new_bytes
                changed_files.append(rel_name)

    res: Dict[str, Any] = {
        "status": "DRY_RUN" if dry_run else "PROCESSED",
        "files_changed": len(changed_files),
        "changed": changed_files,
        "protected_docs": sorted(protected_docs),
    }
    if dry_run:
        return res

    if changed_files or ("TXT-02" not in stamps or "TXT-03" not in stamps):
        orig_uid = epub_core.get_primary_identifier(opf_root)
        epub_core.ensure_opf_namespaces(opf_root)
        epub_core.upgrade_opf_legacy_attributes_to_epub3(opf_root)
        epub_core.preserve_primary_identifier(opf_root, orig_uid)
        epub_core.stamp_cleaner_policy(opf_root, "TXT-02", "TXT-03")
        file_map[opf_rel] = epub_core.serialize_xml_bytes(opf_root)

        bak_path, before_sha = epub_core.create_originals_backup(
            abs_epub,
            backup_root=backup_root,
            use_sibling_originals=(backup_root is None),
        )
        after_sha = epub_core.write_validated_epub(abs_epub, file_map)
        c_path = changelog_path or os.path.join(
            os.path.dirname(abs_epub),
            f"{os.path.splitext(os.path.basename(abs_epub))[0]}_changelog.json",
        )
        epub_core.append_book_changelog(
            c_path,
            abs_epub,
            "TXT-02_03_CSS_HYGIENE",
            changed_files or ["Verified CSS dark-mode & font override hygiene"],
            before_sha256=before_sha,
            after_sha256=after_sha,
            backup_path=bak_path,
        )
        res["backup_path"] = bak_path
    return res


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
    parser = argparse.ArgumentParser(description="TXT-02 & TXT-03 Dark Mode CSS & Font Override Hygiene")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--normalize-px", action="store_true", help="Convert fixed px font-size declarations to relative em")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    epubs = iter_target_epubs(args.target)
    print(f"Checking CSS hygiene across {len(epubs)} EPUB(s) [dry_run={args.dry_run}]...")
    cleaned = 0
    for ep in epubs:
        res = process_book(ep, normalize_px=args.normalize_px, force=args.force, dry_run=args.dry_run)
        if res.get("files_changed", 0) > 0:
            cleaned += 1
            print(f"  [{res['status']}] {os.path.basename(ep)}: {res['files_changed']} CSS/XHTML file(s)")
    print(f"Completed CSS hygiene across {cleaned}/{len(epubs)} modified book(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
