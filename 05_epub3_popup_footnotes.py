#!/usr/bin/env python3
"""
05_epub3_popup_footnotes.py: Native EPUB3 Pop-up Footnote & Backlink Enhancer
Part of the E-Book Collection Standardization Pipeline (Layer: TXT-05).

Standards Enforced:
1. Native Pop-up Modals:
   - Injects xmlns:epub="http://www.idpf.org/2007/ops" into root <html> tags.
   - Adds epub:type="noteref" and role="doc-noteref" on footnote links (<a href="...#fn...">).
   - Adds epub:type="footnote" and role="doc-footnote" on note containers (<aside|p|div|li id="fn...">).
2. Reverse Backlinks & Accessibility Fallback (Rule 9):
   - Decorates back-references inside footnote containers with role="doc-backlink" and keeps
     valid <a href="..."> fallback links intact for readers without pop-up modals.
"""

import os
import re
import sys
import zipfile
from typing import Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core


def inject_epub_namespace(html_content: str) -> str:
    """Ensures xmlns:epub is declared on the root <html> element."""
    if 'xmlns:epub="http://www.idpf.org/2007/ops"' in html_content or "xmlns:epub='http://www.idpf.org/2007/ops'" in html_content:
        return html_content
    html_match = re.search(r"(<html\b[^>]*)(>)", html_content, re.IGNORECASE)
    if html_match and "xmlns:epub" not in html_match.group(1):
        return html_content[:html_match.start(2)] + ' xmlns:epub="http://www.idpf.org/2007/ops"' + html_content[html_match.start(2):]
    return html_content


def enhance_footnotes_in_html(html_text: str) -> Tuple[str, int]:
    """Decorates footnote links, note containers, and reverse backlinks with EPUB3 ARIA roles."""
    modified_count = 0

    def decorate_noteref(match: re.Match) -> str:
        nonlocal modified_count
        tag = match.group(0)
        if 'epub:type="backlink"' in tag or "epub:type='backlink'" in tag or 'role="doc-backlink"' in tag:
            if "role=" not in tag:
                modified_count += 1
                return tag[:-2] + ' role="doc-backlink"/>' if tag.endswith("/>") else tag[:-1] + ' role="doc-backlink">'
            return tag
        if 'epub:type="noteref"' in tag or "epub:type='noteref'" in tag:
            return tag
        add = ""
        if "epub:type=" not in tag:
            add += ' epub:type="noteref"'
        if "role=" not in tag:
            add += ' role="doc-noteref"'
        if not add:
            return tag
        modified_count += 1
        return tag[:-2] + add + "/>" if tag.endswith("/>") else tag[:-1] + add + ">"

    pattern_link = re.compile(r'<a\b[^>]*href=["\'][^"\']*#(?:fn|note|ftn|endnote)[^"\']*["\'][^>]*>', re.IGNORECASE)
    new_html = pattern_link.sub(decorate_noteref, html_text)

    def decorate_container(match: re.Match) -> str:
        nonlocal modified_count
        tag = match.group(0)
        if 'epub:type="footnote"' in tag or "epub:type='footnote'" in tag or 'epub:type="endnote"' in tag:
            return tag
        add = ""
        if "epub:type=" not in tag:
            add += ' epub:type="footnote"'
        if "role=" not in tag:
            is_li = tag.lstrip()[:3].lower().startswith("<li")
            add += ' role="doc-endnote"' if is_li else ' role="doc-footnote"'
        if not add:
            return tag
        modified_count += 1
        return tag[:-1] + add + ">"

    pattern_container = re.compile(r'<(?:p|aside|div|li|dd)\b[^>]*id=["\'](?:fn|note|ftn|endnote)[^"\']*["\'][^>]*>', re.IGNORECASE)
    new_html = pattern_container.sub(decorate_container, new_html)

    # Decorate reverse backlinks pointing back from note blocks (e.g. #fnref, #back, ↩)
    def decorate_backlink(match: re.Match) -> str:
        nonlocal modified_count
        tag = match.group(0)
        if 'role="doc-backlink"' in tag or "role='doc-backlink'" in tag or 'role=' in tag:
            return tag
        modified_count += 1
        return tag[:-1] + ' role="doc-backlink">'

    pattern_backlink = re.compile(r'<a\b[^>]*href=["\'][^"\']*#(?:fnref|ref|back|note_ref)[^"\']*["\'][^>]*>', re.IGNORECASE)
    new_html = pattern_backlink.sub(decorate_backlink, new_html)

    if modified_count > 0:
        new_html = inject_epub_namespace(new_html)

    return new_html, modified_count


def process_epub_footnotes(
    epub_path: str,
    dry_run: bool = False,
    backup_root: Optional[str] = None,
    changelog_path: Optional[str] = None,
) -> Tuple[bool, int]:
    """Scans all XHTML/HTML files in an EPUB and applies EPUB3 footnote & backlink semantics."""
    total_enhanced = 0
    try:
        abs_ep = os.path.abspath(epub_path)
        with zipfile.ZipFile(abs_ep, "r") as z_in:
            file_map = {
                item.filename: z_in.read(item.filename)
                for item in z_in.infolist()
                if not item.filename.endswith("/")
            }
            opf_path = epub_core.find_opf_in_zip(z_in)

        if opf_path and opf_path in file_map:
            try:
                _opf_root = epub_core.parse_xml_bytes(file_map[opf_path], recover=True)
                _pkg_ver = (_opf_root.attrib.get("version") or "").strip()
                if not _pkg_ver.startswith("3"):
                    _has_nav = any(
                        "nav" in (el.attrib.get("properties") or "").split()
                        for el in _opf_root.iter()
                        if str(getattr(el, "tag", "")).endswith("}item") or getattr(el, "tag", "") == "item"
                    )
                    if not _has_nav:
                        return False, 0
            except Exception:
                pass

        changed_files = []
        for fname in list(file_map.keys()):
            if fname.lower().endswith((".xhtml", ".html")):
                text = file_map[fname].decode("utf-8", errors="ignore")
                new_text, count = enhance_footnotes_in_html(text)
                if count > 0:
                    total_enhanced += count
                    file_map[fname] = new_text.encode("utf-8")
                    changed_files.append(fname)

        if total_enhanced == 0:
            return False, 0

        if dry_run:
            print(f"[{os.path.basename(abs_ep)}] DRY-RUN: Would enhance {total_enhanced} footnote element(s).")
            return True, total_enhanced

        if opf_path and opf_path in file_map:
            opf_root = epub_core.parse_xml_bytes(file_map[opf_path], recover=True)
            orig_uid = epub_core.get_primary_identifier(opf_root)
            epub_core.ensure_opf_namespaces(opf_root)
            epub_core.preserve_primary_identifier(opf_root, orig_uid)
            epub_core.stamp_cleaner_policy(opf_root, "TXT-05")
            file_map[opf_path] = epub_core.serialize_xml_bytes(opf_root)

        bak_path, before_sha = epub_core.create_originals_backup(
            abs_ep,
            backup_root=backup_root,
            use_sibling_originals=(backup_root is None),
        )
        after_sha = epub_core.write_validated_epub(abs_ep, file_map)
        c_path = changelog_path or os.path.join(
            os.path.dirname(abs_ep),
            f"{os.path.splitext(os.path.basename(abs_ep))[0]}_changelog.json",
        )
        epub_core.append_book_changelog(
            c_path,
            abs_ep,
            "TXT-05_POPUP_FOOTNOTES",
            [f"Enhanced {total_enhanced} footnote/backlink element(s) across {len(changed_files)} file(s)"],
            before_sha256=before_sha,
            after_sha256=after_sha,
            backup_path=bak_path,
        )
        print(f"[{os.path.basename(abs_ep)}] Enhanced {total_enhanced} footnote/backlink element(s).")
        return True, total_enhanced

    except Exception as e:
        print(f"Error processing footnotes on {epub_path}: {e}")
        return False, 0


def process_book(
    epub_path: str,
    dry_run: bool = False,
    backup_root: Optional[str] = None,
    changelog_path: Optional[str] = None,
) -> dict:
    """Structured wrapper returning status and enhanced footnote count."""
    ok, cnt = process_epub_footnotes(
        epub_path,
        dry_run=dry_run,
        backup_root=backup_root,
        changelog_path=changelog_path,
    )
    return {
        "status": ("DRY_RUN" if dry_run else "PROCESSED") if ok else "NO_CHANGES",
        "enhanced_count": cnt,
    }


if __name__ == "__main__":
    if len(sys.argv) > 1:
        target = sys.argv[1]
        dry = "--dry-run" in sys.argv
        if os.path.isfile(target) and target.endswith(".epub"):
            process_epub_footnotes(target, dry_run=dry)
        elif os.path.isdir(target):
            for root, _, files in os.walk(target):
                for f in files:
                    if f.endswith(".epub"):
                        process_epub_footnotes(os.path.join(root, f), dry_run=dry)
    else:
        print("Usage: python 05_epub3_popup_footnotes.py <path_to_epub_or_directory> [--dry-run]")
