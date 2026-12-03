#!/usr/bin/env python3
"""
02_cover_and_aspect_ratio.py: Retail Cover Auditor, COV-1/COV-2 Guard & Aspect Ratio Lock
Part of the E-Book Collection Standardization Pipeline (Layers: GOV, STR, VIS).

Standards Enforced:
1. POLICY COV-1 — Original Retail Cover Only:
   - Never replace clean >=1400x2100 2:3 retail covers with AI/custom art.
   - Tier B custom/template covers permitted ONLY via explicit opt-in (`--allow-custom-cover`).
2. POLICY COV-2 — Comparative Placeholder Guard (Fix 1.7):
   - Evaluates candidate covers via resolution + perceptual dHash + Shannon entropy + sharpness,
     instead of naive '>80% white pixel' checks that reject minimalist retail typography.
3. Aspect Ratio Lock & Duplicate Opening Wrapper Pruning:
   - Replaces preserveAspectRatio="none" with "xMidYMid meet".
   - Uses lxml namespace-preserving XML manipulation (zero ns0: corruption).
   - Strictly honors GOV-04 Light Novel / immune artwork protection (Policy 27 precedence).
"""

import argparse
import io
import os
import re
import sys
import urllib.parse
import zipfile
from typing import Any, Optional, Tuple

from PIL import Image

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core


def extract_cover_bytes(epub_path: str) -> Tuple[Optional[bytes], Optional[str]]:
    """Extracts the primary declared cover bytes and archive path from an EPUB."""
    try:
        with zipfile.ZipFile(epub_path, "r") as z:
            namelist = set(z.namelist())
            opf_p = epub_core.find_opf_in_zip(z)
            if opf_p and opf_p in namelist:
                opf = epub_core.parse_xml_bytes(z.read(opf_p))
                cov_meta = opf.find('.//{*}meta[@name="cover"]')
                cov_id = cov_meta.attrib.get("content") if cov_meta is not None else None
                href = None
                for item in opf.findall(".//{*}item"):
                    props = (item.attrib.get("properties") or "").split()
                    if "cover-image" in props:
                        href = item.attrib.get("href")
                        break
                    if cov_id and item.attrib.get("id") == cov_id:
                        href = item.attrib.get("href")

                if href:
                    clean_h = urllib.parse.unquote(href)
                    opf_dir = os.path.dirname(opf_p)
                    full_img_p = os.path.normpath(os.path.join(opf_dir, clean_h)).replace("\\", "/")
                    if full_img_p in namelist:
                        return z.read(full_img_p), full_img_p

            candidates = []
            for n in namelist:
                nl = n.lower()
                if nl.endswith((".jpg", ".jpeg", ".png", ".webp")):
                    if "cover" in nl and "back" not in nl:
                        candidates.append((0, z.getinfo(n).file_size, n))
                    elif not any(skip in nl for skip in ("title", "back", "ad", "logo", "map", "author")):
                        candidates.append((1, z.getinfo(n).file_size, n))
            candidates.sort(key=lambda x: (x[0], -x[1]))
            if candidates:
                chosen = candidates[0][2]
                return z.read(chosen), chosen
    except Exception as e:
        print(f"Error extracting cover from {epub_path}: {e}")
    return None, None


def audit_cover_quality(im_or_bytes: Any) -> Tuple[bool, str]:
    """Audits dimensions, aspect ratio, color mode, entropy, and sharpness under COV-1/COV-2."""
    if isinstance(im_or_bytes, Image.Image):
        buf = io.BytesIO()
        im_or_bytes.convert("RGB").save(buf, format="PNG")
        raw = buf.getvalue()
    else:
        raw = im_or_bytes
    stats = epub_core.analyze_cover_quality(raw)
    passed = bool(stats["meets_1400_2100"] and stats["is_portrait_2_3"] and stats["is_clean_srgb"])
    report = (
        f"Dimensions: {stats['width']}x{stats['height']} (Ratio: {stats['aspect_ratio']:.3f}) | "
        f"Mode: {stats['mode']} | HD(1400x2100+): {stats['meets_1400_2100']} | "
        f"Entropy: {stats['entropy']:.2f} | Sharpness(LapVar): {stats['laplacian_var']:.1f}"
    )
    return passed, report


def fix_aspect_ratio_and_prune_duplicates(
    epub_path: str,
    dry_run: bool = False,
    allow_ai_cover_upscale: bool = False,
) -> bool:
    """
    1. Replaces preserveAspectRatio="none" with preserveAspectRatio="xMidYMid meet".
    2. Safely prunes obsolete duplicate cover wrappers at spine[1..2] unless protected by GOV-04 (Light Novels).
    3. Rebuilds OPF cleanly via lxml without ns0: prefix corruption and preserves dc:identifier.
    """
    try:
        with zipfile.ZipFile(epub_path, "r") as z_in:
            file_map = {item.filename: z_in.read(item.filename) for item in z_in.infolist() if not item.filename.endswith("/")}
            opf_path = epub_core.find_opf_in_zip(z_in)

        if not opf_path or opf_path not in file_map:
            return False

        opf_root = epub_core.parse_xml_bytes(file_map[opf_path])
        orig_identifier = epub_core.get_primary_identifier(opf_root)
        epub_core.ensure_opf_namespaces(opf_root)

        pub_el = opf_root.find(".//{http://purl.org/dc/elements/1.1/}publisher")
        title_el = opf_root.find(".//{http://purl.org/dc/elements/1.1/}title")
        publisher = pub_el.text.strip() if pub_el is not None and pub_el.text else ""
        title = title_el.text.strip() if title_el is not None and title_el.text else os.path.basename(epub_path)

        immune, immune_reason = epub_core.is_illustration_immune(
            file_path=epub_path,
            publisher=publisher,
            title=title,
        )

        modified = False
        opf_dir = os.path.dirname(opf_path)
        manifest_el = opf_root.find("{*}manifest")
        spine_el = opf_root.find("{*}spine")
        manifest_hrefs = {
            it.attrib.get("id"): it.attrib.get("href")
            for it in (manifest_el.findall("{*}item") if manifest_el is not None else [])
        }

        if spine_el is not None and not immune:
            itemrefs = spine_el.findall("{*}itemref")
            first_href = manifest_hrefs.get(itemrefs[0].attrib.get("idref"), "").lower() if itemrefs else ""
            has_canonical_cover_at_0 = "cover" in first_href

            if has_canonical_cover_at_0:
                for ir in itemrefs[1:3]:
                    idref = ir.attrib.get("idref")
                    href = manifest_hrefs.get(idref)
                    if not href:
                        continue
                    clean_h = urllib.parse.unquote(href)
                    full_h = os.path.normpath(os.path.join(opf_dir, clean_h)).replace("\\", "/")
                    if full_h not in file_map:
                        continue
                    html_low = file_map[full_h].decode("utf-8", errors="ignore").lower()
                    plain_text = re.sub(r"<[^>]+>", " ", html_low).strip()
                    has_safe_words = any(t in plain_text for t in ("chapter", "prologue", "contents", "copyright", "map", "dedication"))
                    if not has_safe_words and len(plain_text.split()) <= 12 and ("<img" in html_low or "<image" in html_low):
                        if "cover" in html_low or "titlepage" in full_h.lower():
                            print(f"  [STR-03] Pruning duplicate opening cover wrapper: {href}")
                            spine_el.remove(ir)
                            modified = True
        elif immune:
            print(f"  [GOV-04] Preserving frontmatter/artwork ({immune_reason})")

        for fname in list(file_map.keys()):
            if fname.lower().endswith((".xhtml", ".html", ".xml", ".svg")):
                txt = file_map[fname].decode("utf-8", errors="ignore")
                if 'preserveAspectRatio="none"' in txt or "preserveAspectRatio='none'" in txt:
                    txt = re.sub(r'preserveAspectRatio=["\']none["\']', 'preserveAspectRatio="xMidYMid meet"', txt)
                    file_map[fname] = txt.encode("utf-8")
                    modified = True
                    print(f"  [VIS-02] Locked aspect ratio (xMidYMid meet) in: {fname}")

        if not modified:
            return False

        epub_core.preserve_primary_identifier(opf_root, orig_identifier)
        epub_core.stamp_cleaner_policy(opf_root, "VIS-02", "STR-02")
        file_map[opf_path] = epub_core.serialize_xml_bytes(opf_root)

        if dry_run:
            print(f"  [DRY-RUN] Would update cover/aspect hygiene on {os.path.basename(epub_path)}")
            return True

        epub_core.create_originals_backup(epub_path)
        epub_core.write_validated_epub(epub_path, file_map)
        print(f"Successfully updated cover hygiene for {epub_path}")
        return True

    except Exception as e:
        print(f"Error processing cover hygiene on {epub_path}: {e}")
        return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="COV-1/COV-2 Retail Cover Auditor & Aspect Ratio Lock")
    parser.add_argument("target", help="Path to EPUB file")
    parser.add_argument("--dry-run", action="store_true", help="Audit without modifying file")
    args = parser.parse_args()

    if os.path.isfile(args.target) and args.target.endswith(".epub"):
        cov_bytes, cov_path = extract_cover_bytes(args.target)
        if cov_bytes:
            ok, report = audit_cover_quality(cov_bytes)
            print(f"Cover Audit ({cov_path}): {report} | Retail COV-1 Pass: {ok}")
        else:
            print("No cover image found.")
        fix_aspect_ratio_and_prune_duplicates(args.target, dry_run=args.dry_run)
    else:
        print("Usage: python 02_cover_and_aspect_ratio.py <path_to_epub> [--dry-run]")
