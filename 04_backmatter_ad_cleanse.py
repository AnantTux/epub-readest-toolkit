#!/usr/bin/env python3
"""
04_backmatter_ad_cleanse.py: POLICY MAT-1 Retail Front & Back Matter Cleanse Engine
Part of the E-Book Collection Standardization Pipeline (Layers: GOV, STR, TXT).

Standards Enforced (POLICY MAT-1):
1. Retail Keep List (Never Deleted):
   - Copyright (never delete the last remaining copyright page), title/colophon, dedication,
     epigraph, TOC, maps, cast list, foreword/preface/intro, glossary, appendices, notes,
     acknowledgments, afterword/postscript, 'About the Author' (bio+photo), plain-text 'Also by'
     bibliography (with commercial store buy/tracking links cleanly unwrapped).
2. Remove List:
   - Store buy/review/rate prompts, publisher newsletters / QR / social promo cards, unrelated book
     teasers/excerpts, Patreon/Ko-fi/PayPal/Discord promos, pirate/ripper watermarks.
3. Borderline Items -> REVIEW_NEEDED.md (preserved safely).
4. Full Atomic Removal:
   - Removes approved files from OPF manifest, spine, <guide>, toc.ncx, nav.xhtml, AND ZIP archive.
   - Backs up original EPUB in <book>_originals/, logs SHA-256 rollback changelog, verifies ZIP + EPUBCheck.
"""

import argparse
import os
import re
import sys
import urllib.parse
import zipfile
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core


def _prune_ncx_and_nav(file_map: Dict[str, bytes], pruned_rel_paths: List[str]) -> None:
    """Removes references to deleted documents from toc.ncx and nav.xhtml via lxml."""
    pruned_basenames = {os.path.basename(p).lower() for p in pruned_rel_paths}
    pruned_full = {p.lower() for p in pruned_rel_paths}

    for fname in list(file_map.keys()):
        low = fname.lower()
        base_dir = os.path.dirname(fname)
        if low.endswith(".ncx"):
            try:
                ncx = epub_core.parse_xml_bytes(file_map[fname])
                changed = False
                for np_el in list(ncx.findall(".//{*}navPoint")):
                    c_el = np_el.find("./{*}content")
                    src = (c_el.attrib.get("src", "").split("#")[0] if c_el is not None else "")
                    resolved = os.path.normpath(os.path.join(base_dir, urllib.parse.unquote(src))).replace("\\", "/").lower()
                    if resolved in pruned_full or os.path.basename(src).lower() in pruned_basenames:
                        parent = np_el.getparent()
                        if parent is not None:
                            parent.remove(np_el)
                            changed = True
                if changed:
                    for idx_po, rem_np in enumerate(ncx.findall(".//{*}navPoint"), 1):
                        rem_np.attrib["playOrder"] = str(idx_po)
                    file_map[fname] = epub_core.serialize_xml_bytes(ncx)
            except Exception:
                pass
        elif "nav" in os.path.basename(low) and low.endswith((".xhtml", ".html")):
            txt = file_map[fname].decode("utf-8", errors="ignore")
            orig = txt
            for p_base in pruned_basenames:
                txt = re.sub(
                    rf"<li\b[^>]*>\s*<a\b[^>]*href=['\"][^'\"]*{re.escape(p_base)}[^'\"]*['\"][^>]*>.*?</a>\s*</li>\s*",
                    "",
                    txt,
                    flags=re.I | re.S,
                )
            if txt != orig:
                file_map[fname] = txt.encode("utf-8")


def _collect_referenced_images_in_remaining(file_map: Dict[str, bytes]) -> set:
    refs = set()
    img_pat = re.compile(r'(?:src|xlink:href)\s*=\s*["\']([^"\'#?]+)', re.I)
    css_pat = re.compile(r'url\(["\']?([^"\'()#?]+)', re.I)
    for rel, data in file_map.items():
        low = rel.lower()
        if not low.endswith((".xhtml", ".html", ".htm", ".css", ".svg")):
            continue
        txt = data.decode("utf-8", errors="ignore")
        doc_dir = os.path.dirname(rel)
        pat = css_pat if low.endswith(".css") else img_pat
        for m in pat.findall(txt):
            resolved = os.path.normpath(os.path.join(doc_dir, urllib.parse.unquote(m))).replace("\\", "/")
            refs.add(resolved.lower())
    return refs


def cleanse_book(
    epub_path: str,
    dry_run: bool = False,
    review_log_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Structured POLICY MAT-1 entry point returning detailed counts/lists for callers (`11`, `graduate`, tests).
    """
    pruned_items: List[str] = []
    review_items: List[Tuple[str, str]] = []
    links_stripped_docs: List[Tuple[str, int]] = []
    removed_images: List[str] = []

    try:
        with zipfile.ZipFile(epub_path, "r") as z_in:
            file_map = {
                item.filename: z_in.read(item.filename)
                for item in z_in.infolist()
                if not item.filename.endswith("/")
            }
            opf_path = epub_core.find_opf_in_zip(z_in)

        if not opf_path or opf_path not in file_map:
            return {"status": "ERROR", "removed_docs": [], "links_unwrapped": 0, "review_needed": []}

        opf_root = epub_core.parse_xml_bytes(file_map[opf_path])
        orig_id = epub_core.get_primary_identifier(opf_root)
        epub_core.ensure_opf_namespaces(opf_root)
        opf_dir = os.path.dirname(opf_path)

        pub_el = opf_root.find(".//{http://purl.org/dc/elements/1.1/}publisher")
        publisher = pub_el.text.strip() if pub_el is not None and pub_el.text else ""
        immune, _ = epub_core.is_illustration_immune(file_path=epub_path, publisher=publisher)

        manifest_el = opf_root.find("{*}manifest")
        spine_el = opf_root.find("{*}spine")
        if manifest_el is None or spine_el is None:
            return {"status": "ERROR", "removed_docs": [], "links_unwrapped": 0, "review_needed": []}

        id_to_item = {it.attrib.get("id"): it for it in manifest_el.findall("{*}item") if it.attrib.get("id")}
        spine_refs = spine_el.findall("{*}itemref")

        doc_plain_map: Dict[str, str] = {}
        doc_title_map: Dict[str, str] = {}
        for fn, data in file_map.items():
            if fn.lower().endswith((".xhtml", ".html", ".htm")):
                txt = data.decode("utf-8", errors="ignore")
                t_m = re.search(r"<title[^>]*>(.*?)</title>", txt, re.I | re.S)
                b_m = re.search(r"<body[^>]*>(.*?)</body>", txt, re.I | re.S)
                doc_title_map[fn] = re.sub(r"<[^>]+>", "", t_m.group(1)).strip() if t_m else ""
                doc_plain_map[fn] = re.sub(r"<[^>]+>", " ", b_m.group(1) if b_m else txt).strip()

        copyright_total = epub_core.count_copyright_documents(doc_plain_map)
        removed_ids = set()
        removed_zip_paths: List[str] = []

        n_spine = len(spine_refs)
        for idx, ir in enumerate(spine_refs):
            idref = ir.attrib.get("idref", "")
            m_item = id_to_item.get(idref)
            if m_item is None:
                continue
            href = urllib.parse.unquote(m_item.attrib.get("href", ""))
            full_h = os.path.normpath(os.path.join(opf_dir, href)).replace("\\", "/")
            if full_h not in file_map or full_h not in doc_plain_map:
                continue

            is_edge = idx < 4 or idx >= max(0, n_spine - 12)
            base_low = os.path.basename(full_h).lower()
            has_remove_fn = any(base_low.startswith(p) for p in epub_core.MAT1_REMOVE_FILENAME_PREFIXES)
            if not (is_edge or has_remove_fn):
                continue

            decision = epub_core.classify_mat1_document(
                rel_path=href,
                title=doc_title_map[full_h],
                body_text=doc_plain_map[full_h],
                copyright_count_total=copyright_total,
                is_light_novel=immune,
            )
            if decision == "REMOVE":
                removed_ids.add(idref)
                removed_zip_paths.append(full_h)
                pruned_items.append(href)
                if epub_core.is_copyright_document(doc_plain_map[full_h], full_h):
                    copyright_total = max(0, copyright_total - 1)
            elif decision == "STRIP_STORE_LINKS":
                cleaned_bytes, stripped_n = epub_core.strip_store_links_preserve_text(file_map[full_h])
                if stripped_n > 0:
                    links_stripped_docs.append((full_h, stripped_n))
                    file_map[full_h] = cleaned_bytes
            elif decision == "REVIEW_NEEDED":
                review_items.append((href, doc_title_map[full_h] or os.path.basename(href)))

        if review_items and not dry_run:
            rev_dir = review_log_dir or os.path.dirname(os.path.abspath(epub_path))
            rev_md = os.path.join(rev_dir, "REVIEW_NEEDED.md")
            lines = [f"\n## {os.path.basename(epub_path)}\n"] + [
                f"- `{h}` ({t}) — borderline content preserved per MAT-1; inspect manually.\n"
                for h, t in review_items
            ]
            os.makedirs(rev_dir, exist_ok=True)
            with open(rev_md, "a", encoding="utf-8") as rf:
                rf.writelines(lines)

        total_unwrapped = sum(n for _, n in links_stripped_docs)
        if not pruned_items and not links_stripped_docs:
            return {
                "status": "NO_CHANGES",
                "removed_docs": [],
                "removed_images": [],
                "links_unwrapped": 0,
                "review_needed": [h for h, _ in review_items],
            }

        if dry_run:
            return {
                "status": "DRY_RUN",
                "removed_docs": removed_zip_paths,
                "removed_images": [],
                "links_unwrapped": total_unwrapped,
                "review_needed": [h for h, _ in review_items],
            }

        pruned_refs = _collect_referenced_images_in_remaining({p: file_map[p] for p in removed_zip_paths if p in file_map})
        for full_h in removed_zip_paths:
            file_map.pop(full_h, None)
        remaining_refs = _collect_referenced_images_in_remaining(file_map)

        orphan_imgs = pruned_refs - remaining_refs
        for it in list(manifest_el.findall("{*}item")):
            if it.attrib.get("id") in removed_ids:
                manifest_el.remove(it)
                continue
            props = (it.attrib.get("properties") or "").split()
            ihref = urllib.parse.unquote(it.attrib.get("href", ""))
            irel = os.path.normpath(os.path.join(opf_dir, ihref)).replace("\\", "/")
            mtype = it.attrib.get("media-type", "").lower()
            if mtype.startswith("image/") and "cover-image" not in props and irel.lower() in orphan_imgs and "cover" not in irel.lower():
                manifest_el.remove(it)
                file_map.pop(irel, None)
                removed_images.append(irel)

        for ir in list(spine_refs):
            if ir.attrib.get("idref") in removed_ids:
                spine_el.remove(ir)

        guide_el = opf_root.find("{*}guide")
        removed_basenames = {os.path.basename(p).lower() for p in removed_zip_paths}
        if guide_el is not None:
            for ref in list(guide_el.findall("{*}reference")):
                rh = ref.attrib.get("href", "").split("#")[0]
                if rh.lower() in {p.lower() for p in pruned_items} or os.path.basename(rh).lower() in removed_basenames:
                    guide_el.remove(ref)

        _prune_ncx_and_nav(file_map, removed_zip_paths)

        epub_core.preserve_primary_identifier(opf_root, orig_id)
        epub_core.stamp_cleaner_policy(opf_root, "MAT-1", "STR-03")
        file_map[opf_path] = epub_core.serialize_xml_bytes(opf_root)

        bak_path, before_sha = epub_core.create_originals_backup(epub_path)
        after_sha = epub_core.write_validated_epub(epub_path, file_map)

        changelog_p = os.path.join(os.path.dirname(bak_path), "cleanup_changelog.json")
        epub_core.append_book_changelog(
            changelog_p,
            epub_path,
            action="MAT-1_BACKMATTER_CLEANSE",
            details=[f"removed:{h}" for h in pruned_items]
            + [f"removed_orphan_img:{im}" for im in removed_images]
            + [f"links_stripped:{d}({n})" for d, n in links_stripped_docs],
            before_sha256=before_sha,
            after_sha256=after_sha,
            backup_path=bak_path,
        )
        return {
            "status": "CLEANSED",
            "removed_docs": removed_zip_paths,
            "removed_images": removed_images,
            "links_unwrapped": total_unwrapped,
            "review_needed": [h for h, _ in review_items],
            "backup_path": bak_path,
        }
    except Exception as e:
        print(f"Error executing MAT-1 cleanse on {epub_path}: {e}")
        return {"status": "ERROR", "removed_docs": [], "links_unwrapped": 0, "review_needed": [], "reason": str(e)}


def purge_dead_weight(
    epub_path: str,
    dry_run: bool = False,
    review_log_dir: Optional[str] = None,
) -> Tuple[bool, List[str]]:
    """Backward-compatible MAT-1 entry point returning `(changed, removed_docs_list)`."""
    res = cleanse_book(epub_path, dry_run=dry_run, review_log_dir=review_log_dir)
    removed = res.get("removed_docs", [])
    changed = res.get("status") in ("CLEANSED", "DRY_RUN") and (bool(removed) or res.get("links_unwrapped", 0) > 0)
    if changed:
        print(f"[{os.path.basename(epub_path)}] MAT-1 Audit: {len(removed)} removal(s), {res.get('links_unwrapped', 0)} link(s) unwrapped.")
    return changed, removed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="POLICY MAT-1 Retail Front & Back Matter Cleanse")
    parser.add_argument("target", help="Path to EPUB file or directory")
    parser.add_argument("--dry-run", action="store_true", help="Inspect and propose removals without modifying EPUB")
    args = parser.parse_args()

    if os.path.isfile(args.target) and args.target.endswith(".epub"):
        purge_dead_weight(args.target, dry_run=args.dry_run)
    elif os.path.isdir(args.target):
        for root, _, files in os.walk(args.target):
            for f in files:
                if f.endswith(".epub"):
                    purge_dead_weight(os.path.join(root, f), dry_run=args.dry_run)
    else:
        print("Usage: python 04_backmatter_ad_cleanse.py <path_to_epub_or_directory> [--dry-run]")
