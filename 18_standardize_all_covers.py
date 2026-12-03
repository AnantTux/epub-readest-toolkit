#!/usr/bin/env python3
"""
18_standardize_all_covers.py — Layer 3 (VIS-02):
Canonical Internal Cover Embedding & Spine-0 SVG Wrapper Standardization.

Fixes applied:
- Replaces legacy `backups/pre_cover_standardization` with `__Backups__/pre_cover_standardization`
  or sibling `<book>_originals/`.
- Eliminates regex OPF rewriting (`re.sub` over metadata/manifest/spine) and replaces it with
  `lxml.etree` via `epub_core`, preserving namespaces, `dc:identifier`, and upgrading legacy `opf:*`.
- Guarantees every EPUB has:
  1. Embedded high-res cover image declared via `<meta name="cover" content="cover-image"/>`
     and `properties="cover-image"`.
  2. Opening cover XHTML page at **spine index 0** (`linear="yes"`) wrapping the image inside
     `<svg viewBox="0 0 W H" preserveAspectRatio="xMidYMid meet">` on `#000000` background.
  3. Clean `<guide><reference type="cover" .../></guide>` entry.
"""

from __future__ import annotations

import argparse
import io
import os
import posixpath
import re
import sys
import urllib.parse
import zipfile
from typing import Any, Dict, List, Optional

import lxml.etree as LET
from PIL import Image

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core


def _build_cover_xhtml(img_href_rel_to_cover: str, width: int, height: int, is_epub3: bool = True) -> bytes:
    if is_epub3:
        xhtml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<!DOCTYPE html>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en">\n'
            "<head>\n"
            "  <title>Cover</title>\n"
            '  <style type="text/css">\n'
            "    @page { margin: 0; padding: 0; }\n"
            "    html, body { margin: 0; padding: 0; width: 100%; height: 100%; background-color: #000000; text-align: center; }\n"
            "    svg { width: 100%; height: 100%; max-width: 100vw; max-height: 100vh; display: block; margin: auto; }\n"
            "  </style>\n"
            "</head>\n"
            '<body epub:type="cover">\n'
            f'  <svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" '
            f'width="100%" height="100%" viewBox="0 0 {width} {height}" preserveAspectRatio="xMidYMid meet">\n'
            f'    <image width="{width}" height="{height}" xlink:href="{img_href_rel_to_cover}"/>\n'
            "  </svg>\n"
            "</body>\n"
            "</html>\n"
        )
    else:
        xhtml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">\n'
            '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">\n'
            "<head>\n"
            "  <title>Cover</title>\n"
            '  <style type="text/css">\n'
            "    @page { margin: 0; padding: 0; }\n"
            "    html, body { margin: 0; padding: 0; width: 100%; height: 100%; background-color: #000000; text-align: center; }\n"
            "    svg { width: 100%; height: 100%; display: block; margin: auto; }\n"
            "  </style>\n"
            "</head>\n"
            "<body>\n"
            '  <div>\n'
            f'    <svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" '
            f'width="100%" height="100%" viewBox="0 0 {width} {height}" preserveAspectRatio="xMidYMid meet">\n'
            f'      <image width="{width}" height="{height}" xlink:href="{img_href_rel_to_cover}"/>\n'
            "    </svg>\n"
            "  </div>\n"
            "</body>\n"
            "</html>\n"
        )
    return xhtml.encode("utf-8")


def standardize_book_cover(
    epub_path: str,
    dry_run: bool = False,
    backup_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Ensures canonical OPF cover declaration and spine-0 xMidYMid-meet cover.xhtml wrapper."""
    abs_ep = os.path.abspath(epub_path)
    with zipfile.ZipFile(abs_ep, "r") as zf:
        opf_rel = epub_core.find_opf_in_zip(zf)
        if not opf_rel:
            return {"status": "ERROR", "reason": "No OPF found"}
        file_map = {info.filename: zf.read(info.filename) for info in zf.infolist()}

    opf_dir = posixpath.dirname(opf_rel)
    opf_root = epub_core.parse_xml_bytes(file_map[opf_rel], recover=True)
    is_epub3 = opf_root.attrib.get("version", "").startswith("3")
    opf_ns = LET.QName(opf_root).namespace or epub_core.OPF_NS
    manifest = opf_root.find("{*}manifest")
    spine = opf_root.find("{*}spine")
    metadata = opf_root.find("{*}metadata")
    if manifest is None or spine is None or metadata is None:
        return {"status": "ERROR", "reason": "Invalid OPF structure"}

    # Locate existing cover image item
    cover_meta_id = None
    for m in metadata.findall("{*}meta"):
        if m.attrib.get("name") == "cover":
            cover_meta_id = m.attrib.get("content")
            break

    cover_item = None
    for item in manifest.findall("{*}item"):
        if "cover-image" in (item.attrib.get("properties") or "").split():
            cover_item = item
            break
    if cover_item is None and cover_meta_id:
        for item in manifest.findall("{*}item"):
            if item.attrib.get("id") == cover_meta_id:
                cover_item = item
                break
        if cover_item is None:
            cov_base = posixpath.basename(cover_meta_id).lower()
            for item in manifest.findall("{*}item"):
                item_href = posixpath.basename(item.attrib.get("href", "")).lower()
                if item_href == cov_base:
                    cover_item = item
                    break

    if cover_item is None:
        for item in manifest.findall("{*}item"):
            mtype = item.attrib.get("media-type", "")
            if mtype.startswith("image/"):
                iid = (item.attrib.get("id") or "").lower()
                ihref = (item.attrib.get("href") or "").lower()
                if "cover" in iid or "cover" in ihref:
                    cover_item = item
                    break

    if cover_item is None:
        for rel in file_map:
            if any(rel.lower().endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp")):
                if "cover" in posixpath.basename(rel).lower():
                    rel_href = (posixpath.relpath(rel, opf_dir) if opf_dir else rel).replace("\\", "/")
                    cover_item = LET.SubElement(manifest, "item")
                    cover_item.attrib["id"] = "cover-image"
                    cover_item.attrib["href"] = rel_href
                    cover_item.attrib["media-type"] = "image/png" if rel.lower().endswith(".png") else "image/jpeg"
                    if is_epub3:
                        cover_item.attrib["properties"] = "cover-image"
                    break

    if cover_item is None:
        return {"status": "NO_COVER", "reason": "No declared cover image found in OPF"}

    cov_href = urllib.parse.unquote(cover_item.attrib.get("href", ""))
    cov_rel = posixpath.normpath(posixpath.join(opf_dir, cov_href)) if opf_dir else posixpath.normpath(cov_href)
    if cov_rel not in file_map:
        # Case-insensitive ZIP lookup fallback
        low_map = {k.lower(): k for k in file_map}
        if cov_rel.lower() in low_map:
            cov_rel = low_map[cov_rel.lower()]
        else:
            return {"status": "NO_COVER", "reason": f"Cover file missing from ZIP: {cov_rel}"}

    with Image.open(io.BytesIO(file_map[cov_rel])) as cim:
        w, h = cim.size
        cim_fmt = (cim.format or "").upper()
        cim_mode = cim.mode

    # Canonicalize non-standard/ISBN/WEBP cover filenames to <dir>/cover.<ext> for Windows Explorer (readest_thumbnail.dll) compatibility
    cov_exact_base = posixpath.basename(cov_rel)
    cov_base = cov_exact_base.lower()
    if cov_exact_base not in ("cover.jpg", "cover.jpeg", "cover.png") or cim_fmt == "WEBP":
        ext = posixpath.splitext(cov_rel)[1].lower()
        if cim_fmt == "WEBP" or ext not in (".jpg", ".jpeg", ".png"):
            target_ext = ".jpg"
        else:
            target_ext = ext
        cov_dir = posixpath.dirname(cov_rel)
        new_cov_rel = posixpath.join(cov_dir, f"cover{target_ext}") if cov_dir else (
            posixpath.join(opf_dir, "images", f"cover{target_ext}") if opf_dir else f"images/cover{target_ext}"
        )
        if not dry_run:
            orig_bytes = file_map.pop(cov_rel)
            if cim_fmt == "WEBP" or (ext not in (".jpg", ".jpeg", ".png") and target_ext == ".jpg"):
                with Image.open(io.BytesIO(orig_bytes)) as src_im:
                    if src_im.mode in ("RGBA", "LA", "P"):
                        rgba = src_im.convert("RGBA")
                        bg = Image.new("RGB", rgba.size, (255, 255, 255))
                        bg.paste(rgba, mask=rgba.split()[3])
                        rgb = bg
                    elif src_im.mode != "RGB":
                        rgb = src_im.convert("RGB")
                    else:
                        rgb = src_im
                    buf = io.BytesIO()
                    rgb.save(buf, format="JPEG", quality=95, subsampling=0)
                    orig_bytes = buf.getvalue()
                cover_item.attrib["media-type"] = "image/jpeg"
            file_map[new_cov_rel] = orig_bytes
            new_href = posixpath.relpath(new_cov_rel, opf_dir).replace("\\", "/") if opf_dir else new_cov_rel
            # Remove any duplicate unreferenced manifest item already at new_cov_rel
            for item in list(manifest.findall("{*}item")):
                if item is not cover_item:
                    irel = posixpath.normpath(posixpath.join(opf_dir, item.attrib.get("href", ""))) if opf_dir else posixpath.normpath(item.attrib.get("href", ""))
                    if irel == new_cov_rel:
                        manifest.remove(item)
            cover_item.attrib["href"] = new_href
            old_base = posixpath.basename(cov_rel)
            new_base = posixpath.basename(new_cov_rel)
            for k in list(file_map.keys()):
                if k == opf_rel or not k.lower().endswith((".xhtml", ".html", ".htm", ".css", ".ncx", ".svg")):
                    continue
                kdir = posixpath.dirname(k)
                old_from_k = posixpath.relpath(cov_rel, kdir).replace("\\", "/") if kdir else cov_rel
                new_from_k = posixpath.relpath(new_cov_rel, kdir).replace("\\", "/") if kdir else new_cov_rel
                txt = file_map[k].decode("utf-8", "replace")
                changed = False
                for old_cand in {old_from_k, urllib.parse.quote(old_from_k), cov_rel, urllib.parse.quote(cov_rel)}:
                    if old_cand in txt:
                        new_cand = urllib.parse.quote(new_from_k) if "%" in old_cand else (new_cov_rel if old_cand == cov_rel or old_cand == urllib.parse.quote(cov_rel) else new_from_k)
                        txt = txt.replace(old_cand, new_cand)
                        changed = True
                if old_base != new_base and old_base in txt and (any(ch.isdigit() for ch in old_base) or "cover" in old_base.lower() or " " in old_base):
                    txt = txt.replace(old_base, new_base)
                    changed = True
                elif old_base != new_base and urllib.parse.quote(old_base) in txt:
                    txt = txt.replace(urllib.parse.quote(old_base), new_base)
                    changed = True
                if changed:
                    file_map[k] = txt.encode("utf-8")
            cov_rel = new_cov_rel

    # Ensure EPUB 3 properties="cover-image" (EPUB 3 only), id="cover-image", and <meta name="cover">
    if is_epub3:
        props = [p for p in (cover_item.attrib.get("properties") or "").split() if p]
        if "cover-image" not in props:
            props.append("cover-image")
            cover_item.attrib["properties"] = " ".join(props)
    for item in manifest.findall("{*}item"):
        if item is not cover_item and item.attrib.get("id") == "cover-image":
            item.attrib["id"] = "cover-image-alt"
    cid = "cover-image"
    cover_item.attrib["id"] = cid
    if not cover_meta_id:
        LET.SubElement(metadata, f"{{{opf_ns}}}meta", {"name": "cover", "content": cid})
    else:
        for m in metadata.findall("{*}meta"):
            if m.attrib.get("name") == "cover":
                m.attrib["content"] = cid

    # Ensure spine-0 cover.xhtml wrapper with preserveAspectRatio="xMidYMid meet"
    cover_xhtml_rel = posixpath.join(opf_dir, "cover.xhtml") if opf_dir else "cover.xhtml"
    cover_href_rel_to_opf = "cover.xhtml"
    cover_page_id = "cover-page"

    itemrefs = spine.findall("{*}itemref")
    existing_cover_item = None
    cov_names = ("cover.xhtml", "cover.html", "titlepage.xhtml")
    # Check spine[0] first so multi-book omnibuses never grab a nested part cover (e.g. 2/OEBPS/Text/cover.html)
    if itemrefs:
        first_id = itemrefs[0].attrib.get("idref", "")
        for item in manifest.findall("{*}item"):
            ihref = item.attrib.get("href", "")
            if (
                item.attrib.get("id") == first_id
                and posixpath.basename(ihref).lower() in cov_names
                and not re.match(r"^\d+/", ihref)
            ):
                existing_cover_item = item
                break
    if existing_cover_item is None:
        for item in manifest.findall("{*}item"):
            ihref = item.attrib.get("href", "")
            # Prefer top-level cover wrapper over deeply nested anthology sub-book paths like 2/OEBPS/...
            if posixpath.basename(ihref).lower() in cov_names and not re.match(r"^\d+/", ihref):
                existing_cover_item = item
                break

    if existing_cover_item is not None:
        cover_page_id = existing_cover_item.attrib.get("id", "cover-page")
        cover_href_rel_to_opf = existing_cover_item.attrib.get("href", "cover.xhtml")
        cover_xhtml_rel = posixpath.normpath(posixpath.join(opf_dir, cover_href_rel_to_opf)) if opf_dir else posixpath.normpath(cover_href_rel_to_opf)
        if is_epub3:
            cprops = [p for p in (existing_cover_item.attrib.get("properties") or "").split() if p]
            if "svg" not in cprops:
                cprops.append("svg")
                existing_cover_item.attrib["properties"] = " ".join(cprops)
        if not (itemrefs and itemrefs[0].attrib.get("idref") == cover_page_id):
            for ir in list(itemrefs):
                if ir.attrib.get("idref") == cover_page_id:
                    spine.remove(ir)
            spine.insert(0, LET.Element(f"{{{opf_ns}}}itemref", {"idref": cover_page_id, "linear": "yes"}))
        else:
            itemrefs[0].attrib["linear"] = "yes"
    else:
        attrs = {
            "id": cover_page_id,
            "href": cover_href_rel_to_opf,
            "media-type": "application/xhtml+xml",
        }
        if is_epub3:
            attrs["properties"] = "svg"
        LET.SubElement(manifest, f"{{{opf_ns}}}item", attrs)
        spine.insert(0, LET.Element(f"{{{opf_ns}}}itemref", {"idref": cover_page_id, "linear": "yes"}))

    rel_img_from_cover = posixpath.relpath(cov_rel, posixpath.dirname(cover_xhtml_rel) or ".")
    file_map[cover_xhtml_rel] = _build_cover_xhtml(rel_img_from_cover, w, h, is_epub3=is_epub3)

    # Ensure <guide><reference type="cover" .../></guide>
    guide = opf_root.find("{*}guide")
    if guide is None:
        guide = LET.SubElement(opf_root, f"{{{opf_ns}}}guide")
    cov_ref = None
    for ref in guide.findall("{*}reference"):
        if ref.attrib.get("type") == "cover":
            cov_ref = ref
            break
    if cov_ref is None:
        cov_ref = LET.Element(f"{{{opf_ns}}}reference", {"type": "cover", "title": "Cover", "href": cover_href_rel_to_opf})
        guide.insert(0, cov_ref)
    else:
        cov_ref.attrib["href"] = cover_href_rel_to_opf

    if dry_run:
        return {"status": "DRY_RUN", "cover_xhtml": cover_xhtml_rel, "cover_image": cov_rel, "dims": f"{w}x{h}"}

    orig_uid = epub_core.get_primary_identifier(opf_root)
    opf_root = epub_core.ensure_opf_namespaces(opf_root)
    epub_core.upgrade_opf_legacy_attributes_to_epub3(opf_root)
    epub_core.preserve_primary_identifier(opf_root, orig_uid)
    epub_core.stamp_cleaner_policy(opf_root, "VIS-02")
    file_map[opf_rel] = epub_core.serialize_xml_bytes(opf_root)

    in_coll = os.path.normcase(abs_ep).startswith(
        os.path.normcase(os.path.abspath(epub_core.COLLECTION_ROOT)) + os.sep
    )
    if backup_root is not None:
        bak_path, before_sha = epub_core.create_originals_backup(
            abs_ep,
            backup_root=backup_root,
            use_sibling_originals=False,
        )
    elif not in_coll:
        bak_path, before_sha = epub_core.create_originals_backup(
            abs_ep,
            backup_root=None,
            use_sibling_originals=True,
        )
    else:
        bak_path, before_sha = epub_core.create_originals_backup(
            abs_ep,
            backup_root=os.path.join(os.path.expanduser("~"), "AppData", "Local", "Temp", "ebook_pre_cover_bak"),
            use_sibling_originals=False,
        )
    after_sha = epub_core.write_validated_epub(abs_ep, file_map)
    changelog_dir = os.path.abspath(backup_root) if backup_root is not None else os.path.dirname(abs_ep)
    epub_core.append_book_changelog(
        os.path.join(changelog_dir, f"{os.path.splitext(os.path.basename(abs_ep))[0]}_changelog.json"),
        abs_ep,
        "VIS-02_COVER_STANDARDIZE",
        [f"Cover spine-0 wrapper: {cover_xhtml_rel} -> {rel_img_from_cover} ({w}x{h})"],
        before_sha256=before_sha,
        after_sha256=after_sha,
        backup_path=bak_path,
    )
    return {"status": "STANDARDIZED", "cover_xhtml": cover_xhtml_rel, "dims": f"{w}x{h}"}


def main() -> int:
    parser = argparse.ArgumentParser(description="VIS-02 Standardize All Covers (OPF + Spine-0 SVG)")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT)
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

    ok = 0
    for ep in epubs:
        res = standardize_book_cover(ep, dry_run=args.dry_run)
        if res["status"] in ("STANDARDIZED", "DRY_RUN"):
            ok += 1
    print(f"Standardized cover wrappers across {ok}/{len(epubs)} EPUB(s) [dry_run={args.dry_run}].")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
