"""
Comprehensive Policy Architecture & Regression Test Suite (`__Scripts__/tests/test_policy_fixes.py`).

Uses strictly isolated temporary EPUBs and temporary Readest JSON paths inside
`tempfile.TemporaryDirectory()` — never touches real collection books or live Readest state.
"""

from __future__ import annotations

import csv
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import zipfile

import lxml.etree as LET
from PIL import Image, ImageDraw

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(TESTS_DIR)
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import epub_core


def _load_script(mod_name: str, filename: str):
    spec = importlib.util.spec_from_file_location(mod_name, os.path.join(SCRIPTS_DIR, filename))
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def _make_cover_bytes(width: int = 1400, height: int = 2100, fmt: str = "JPEG", style: str = "rich", quality: int = 95) -> bytes:
    if style == "blank":
        im = Image.new("RGB", (width, height), (255, 255, 255))
    elif style == "penguin_min":
        im = Image.new("RGB", (width, height), (255, 255, 255))
        draw = ImageDraw.Draw(im)
        # Orange band top & bottom + crisp frame + grid lines (minimalist high-contrast white cover)
        draw.rectangle([0, 0, width, height // 5], fill=(235, 110, 20))
        draw.rectangle([0, height - height // 5, width, height], fill=(235, 110, 20))
        for y in range(height // 4, height // 2, 30):
            draw.line([width // 6, y, width - width // 6, y], fill=(20, 20, 20), width=6)
    else:
        im = Image.new("RGB", (width, height), (25, 45, 80))
        draw = ImageDraw.Draw(im)
        for i in range(0, width, 40):
            draw.line([i, 0, width - i, height], fill=((i * 3) % 255, 140, 210), width=5)
        draw.ellipse([width // 4, height // 4, 3 * width // 4, 3 * height // 4], outline=(240, 200, 90), width=12)

    buf = io.BytesIO()
    if fmt.upper() == "PNG":
        im.save(buf, format="PNG")
    else:
        im.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def _create_uncompressed_png_bytes(width: int = 600, height: int = 600) -> bytes:
    im = Image.new("RGB", (width, height), (20, 40, 60))
    draw = ImageDraw.Draw(im)
    for y in range(0, height, 12):
        draw.line([0, y, width, y], fill=(200, (y * 2) % 255, 120), width=3)
    buf = io.BytesIO()
    im.save(buf, format="PNG", compress_level=0)
    return buf.getvalue()


def build_valid_epub3(
    dest_path: str,
    title: str = "Test Novel",
    author: str = "Jane Writer",
    publisher: str = "Tor Books",
    identifier: str = "urn:isbn:9780765326355",
    include_cover: bool = True,
    cover_bytes: bytes | None = None,
    extra_opf_attrs: bool = False,
    chapters: dict[str, str] | None = None,
    extra_manifest_items: list[str] | None = None,
    extra_spine_refs: list[str] | None = None,
    extra_files: dict[str, bytes] | None = None,
    ncx_points: list[tuple[str, str]] | None = None,
    nav_lis: list[tuple[str, str]] | None = None,
) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    cov_bytes = cover_bytes if cover_bytes is not None else _make_cover_bytes(1400, 2100, "JPEG", "rich", 92)

    if chapters is None:
        chapters = {
            "OEBPS/text/ch1.xhtml": (
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<!DOCTYPE html>\n'
                '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">\n'
                '<head><title>Chapter 1</title><link rel="stylesheet" type="text/css" href="../css/style.css"/></head>\n'
                '<body><h1>Chapter 1</h1><p>This is authentic story prose in an EPUB 3 volume.</p></body>\n'
                '</html>\n'
            )
        }

    manifest_lines = [
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="style" href="css/style.css" media-type="text/css"/>',
    ]
    spine_lines = []
    if include_cover:
        manifest_lines.append('<item id="cover-image" href="images/cover.jpg" media-type="image/jpeg" properties="cover-image"/>')
        manifest_lines.append('<item id="cover-page" href="cover.xhtml" media-type="application/xhtml+xml"/>')
        spine_lines.append('<itemref idref="cover-page"/>')

    ch_idx = 1
    default_nav = []
    default_ncx = []
    for rel_p in chapters:
        href_rel = rel_p.replace("OEBPS/", "", 1)
        cid = f"doc{ch_idx}"
        manifest_lines.append(f'<item id="{cid}" href="{href_rel}" media-type="application/xhtml+xml"/>')
        spine_lines.append(f'<itemref idref="{cid}"/>')
        default_nav.append((href_rel, f"Section {ch_idx}"))
        default_ncx.append((href_rel, f"Section {ch_idx}"))
        ch_idx += 1

    if extra_manifest_items:
        manifest_lines.extend(extra_manifest_items)
    if extra_spine_refs:
        spine_lines.extend(extra_spine_refs)

    creator_el = (
        f'<dc:creator id="cre" opf:role="aut" opf:file-as="{author}, Test">{author}</dc:creator>'
        if extra_opf_attrs else f'<dc:creator>{author}</dc:creator>'
    )
    id_el = (
        f'<dc:identifier id="pub-id" opf:scheme="ISBN">{identifier}</dc:identifier>'
        if extra_opf_attrs else f'<dc:identifier id="pub-id">{identifier}</dc:identifier>'
    )

    opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:opf="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id">\n'
        '  <metadata>\n'
        f'    {id_el}\n'
        f'    <dc:title>{title}</dc:title>\n'
        f'    {creator_el}\n'
        f'    <dc:publisher>{publisher}</dc:publisher>\n'
        '    <dc:language>en</dc:language>\n'
        '    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>\n'
        '    <meta name="cover" content="cover-image"/>\n'
        '  </metadata>\n'
        '  <manifest>\n    ' + "\n    ".join(manifest_lines) + '\n  </manifest>\n'
        '  <spine toc="ncx">\n    ' + "\n    ".join(spine_lines) + '\n  </spine>\n'
        '</package>\n'
    )

    nav_items = nav_lis if nav_lis is not None else default_nav
    nav_li_xml = "\n      ".join(f'<li><a href="{h}">{lbl}</a></li>' for h, lbl in nav_items)
    nav_xhtml = (
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en">\n'
        '<head><title>Navigation</title></head>\n'
        f'<body><nav epub:type="toc" id="toc"><h2>Contents</h2><ol>\n      {nav_li_xml}\n</ol></nav></body>\n</html>\n'
    )

    ncx_items = ncx_points if ncx_points is not None else default_ncx
    ncx_xml_pts = "\n    ".join(
        f'<navPoint id="np{i}" playOrder="{i}"><navLabel><text>{lbl}</text></navLabel><content src="{h}"/></navPoint>'
        for i, (h, lbl) in enumerate(ncx_items, 1)
    )
    toc_ncx = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
        f'  <head><meta name="dtb:uid" content="{identifier}"/></head>\n'
        f'  <docTitle><text>{title}</text></docTitle>\n'
        f'  <navMap>\n    {ncx_xml_pts}\n  </navMap>\n'
        '</ncx>\n'
    )

    container = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        '  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>\n'
        '</container>\n'
    )

    cover_xhtml = (
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">\n'
        '<head><title>Cover</title><style type="text/css">html, body { background-color: #000000; }</style></head>\n'
        '<body><div><img src="images/cover.jpg" alt="Cover"/></div></body>\n</html>\n'
    )

    css_default = "@font-face { font-family: 'BookFont'; src: local('Serif'); }\nbody { background-color: #ffffff; color: #000000; font-family: 'BookFont' !important; font-size: 16px !important; }\n.callout { background-color: #ffffff; color: #000000; border: 1px solid #888; }\npre { background-color: #ffffff; color: #000000; }\n"

    with zipfile.ZipFile(dest_path, "w") as zf:
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", opf.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", nav_xhtml.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/toc.ncx", toc_ncx.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/css/style.css", css_default.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        if include_cover:
            zf.writestr("OEBPS/cover.xhtml", cover_xhtml.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
            zf.writestr("OEBPS/images/cover.jpg", cov_bytes, compress_type=zipfile.ZIP_DEFLATED)
        for path, txt in chapters.items():
            zf.writestr(path, txt.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        if extra_files:
            for path, data in extra_files.items():
                zf.writestr(path, data, compress_type=zipfile.ZIP_DEFLATED)


class TestPolicyArchitectureAndFixes(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ebook_policy_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_fix_1_1_and_1_2_gov04_precedence_and_lossless_asset_diet(self):
        mod06 = _load_script("m06", "06_lossless_asset_diet.py")
        big_png = _create_uncompressed_png_bytes(600, 600)
        q80_jpg = _make_cover_bytes(900, 1200, "JPEG", "rich", quality=80)
        q98_jpg = _make_cover_bytes(900, 1200, "JPEG", "rich", quality=98)

        # 1. Immune Light Novel (Yen Press / Sword Art Online) MUST be skipped by 06
        ln_epub = os.path.join(self.tmp, "Sword Art Online Vol 01.epub")
        build_valid_epub3(
            ln_epub,
            title="Sword Art Online 01",
            publisher="Yen Press",
            extra_manifest_items=['<item id="ill1" href="images/pinup.png" media-type="image/png"/>'],
            extra_files={"OEBPS/images/pinup.png": big_png},
        )
        res_ln = mod06.process_epub_asset_diet(ln_epub, min_bytes=1024)
        self.assertEqual(res_ln["status"], "IMMUNE_SKIPPED")
        with zipfile.ZipFile(ln_epub, "r") as zf:
            self.assertEqual(zf.read("OEBPS/images/pinup.png"), big_png)

        # 2. Default retail book: PNG is losslessly shrunk, Q80/Q98 JPEGs untouched by default, VIS-04 stamped -> idempotent
        reg_epub = os.path.join(self.tmp, "Regular Book.epub")
        build_valid_epub3(
            reg_epub,
            publisher="Tor Books",
            extra_manifest_items=[
                '<item id="ill_png" href="images/fig.png" media-type="image/png"/>',
                '<item id="ill_q80" href="images/q80.jpg" media-type="image/jpeg"/>',
                '<item id="ill_q98" href="images/q98.jpg" media-type="image/jpeg"/>',
            ],
            extra_files={
                "OEBPS/images/fig.png": big_png,
                "OEBPS/images/q80.jpg": q80_jpg,
                "OEBPS/images/q98.jpg": q98_jpg,
            },
        )
        res1 = mod06.process_epub_asset_diet(reg_epub, allow_lossy=False, min_bytes=1024)
        self.assertEqual(res1["status"], "PROCESSED")
        self.assertGreater(res1["bytes_saved"], 0)
        with zipfile.ZipFile(reg_epub, "r") as zf:
            self.assertLess(len(zf.read("OEBPS/images/fig.png")), len(big_png))
            self.assertEqual(zf.read("OEBPS/images/q80.jpg"), q80_jpg)
            self.assertEqual(zf.read("OEBPS/images/q98.jpg"), q98_jpg)

        # Idempotency check (second run skips via VIS-04 stamp)
        res2 = mod06.process_epub_asset_diet(reg_epub, allow_lossy=True, min_bytes=1024)
        self.assertEqual(res2["status"], "ALREADY_STAMPED")

        # Forced opt-in allow_lossy=True compresses Q98 JPEG (>90) while keeping Q80 (<91) untouched
        res3 = mod06.process_epub_asset_diet(reg_epub, allow_lossy=True, force=True, min_bytes=1024)
        with zipfile.ZipFile(reg_epub, "r") as zf:
            self.assertEqual(zf.read("OEBPS/images/q80.jpg"), q80_jpg)
            self.assertLess(len(zf.read("OEBPS/images/q98.jpg")), len(q98_jpg))

    def test_fix_1_3_safe_progress_reset_and_cfi_clean(self):
        mod_rst = _load_script("m_rst", "reset_group_progress.py")
        books_dir = os.path.join(self.tmp, "Books")
        roam_dir = os.path.join(books_dir, "hash123")
        os.makedirs(roam_dir, exist_ok=True)
        prim = os.path.join(books_dir, "library.json")
        mirr = os.path.join(self.tmp, "Readest_library.json")

        lib = [{
            "hash": "hash123",
            "title": "01 - Mistborn",
            "groupName": "Brandon Sanderson/Mistborn",
            "filePath": "C:/Books/01 - Mistborn.epub",
            "progress": [85, 320],
            "updatedAt": int(time.time() * 1000) - 5000,
            "lastLocation": "epubcfi(/6/12!/4/2)",
        }]
        epub_core.atomic_write_json(prim, lib, make_bak=False)
        epub_core.atomic_write_json(mirr, lib, make_bak=False)
        epub_core.atomic_write_json(
            os.path.join(roam_dir, "config.json"),
            {"hash": "hash123", "lastLocation": "epubcfi(/6/12!/4/2)", "progress": [85, 320]},
            make_bak=False,
        )

        # Must refuse 116-day future clock lock by default
        with self.assertRaises(ValueError):
            mod_rst.reset_group("Mistborn", bump_ms=10_000_000_000, primary_lib_path=prim, mirror_lib_path=mirr, books_dir=books_dir, skip_process_control=True)

        # Safe default +300_000 ms (+5 min) reset commits both DBs & cleans roaming CFI
        res = mod_rst.reset_group("Mistborn", primary_lib_path=prim, mirror_lib_path=mirr, books_dir=books_dir, skip_process_control=True)
        self.assertEqual(res["matched"], 1)
        self.assertLessEqual(res["bump_ms"], 86_400_000)
        for p in (prim, mirr):
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data[0]["progress"], [1, 320])
            self.assertNotIn("lastLocation", data[0])
            self.assertTrue(os.path.isfile(p + ".bak"))
        with open(os.path.join(roam_dir, "config.json"), "r", encoding="utf-8") as f:
            cfg = json.load(f)
        self.assertNotIn("lastLocation", cfg)
        self.assertNotIn("progress", cfg)

    def test_fix_1_4_selective_process_filter(self):
        self.assertTrue(epub_core.is_readest_process("Readest.exe", ["C:\\Program Files\\Readest\\Readest.exe"]))
        self.assertTrue(epub_core.is_readest_process("msedgewebview2.exe", ["--user-data-dir=~\\AppData\\Local\\com.bilingify.readest\\EBWebView"]))
        self.assertFalse(epub_core.is_readest_process("msedgewebview2.exe", ["--user-data-dir=~\\AppData\\Local\\Microsoft\\Teams\\EBWebView"]))
        self.assertFalse(epub_core.is_readest_process("msedgewebview2.exe", ["--user-data-dir=~\\AppData\\Local\\Microsoft\\Olk\\EBWebView"]))
        self.assertFalse(epub_core.is_readest_process("msedgewebview2.exe", ["--user-data-dir=~\\AppData\\Local\\Beetroot\\EBWebView"]))
        self.assertFalse(epub_core.is_readest_process("Beetroot.exe", []))

    def test_fix_1_5_paragraph_typography_leading_apostrophes_and_nfc(self):
        raw_html = (
            '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml">\n<head><title>T</title></head>\n<body>\n'
            '<p>"Hello <i>world</i>," said \'em about the \'90s, \'tis a Cafe\u0301\u200b -- right...</p>\n'
            '<p>* * *</p>\n'
            '<pre>"Keep straight" -- and ...</pre>\n'
            '</body></html>'
        ).encode("utf-8")
        out_bytes, changed = epub_core.polish_xhtml_typography(raw_html, skip_if_curly=True, normalize_scene_breaks=True)
        self.assertTrue(changed)
        out_str = out_bytes.decode("utf-8")
        self.assertIn('xmlns="http://www.w3.org/1999/xhtml"', out_str)
        # Span-safe pairing around <i>world</i>
        self.assertIn("\u201cHello ", out_str)
        self.assertIn(",\u201d said", out_str)
        # Leading apostrophes must be RIGHT single quote \u2019
        self.assertIn("\u2019em", out_str)
        self.assertIn("\u201990s", out_str)
        self.assertIn("\u2019tis", out_str)
        # NFC & invisible cleanup & em-dash & ellipsis
        self.assertIn("Caf\u00e9 \u2014 right\u2026", out_str)
        self.assertNotIn("\u200b", out_str)
        # Scene break converted & code block untouched
        self.assertIn('class="scenebreak"', out_str)
        self.assertIn('<pre>"Keep straight" -- and ...</pre>', out_str)

        # Already-curly document skips quote curling
        curly_doc = (
            '<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml"><body>'
            + "".join(f"<p>\u201cQuote {i}.\u201d</p>" for i in range(12))
            + '<p>One "stray" edge</p></body></html>'
        ).encode("utf-8")
        out2, ch2 = epub_core.polish_xhtml_typography(curly_doc, skip_if_curly=True)
        self.assertFalse(ch2)

    def test_fix_1_6_and_1_14_lxml_refines_hygiene_and_epubcheck(self):
        mod19 = _load_script("m19", "19_standards_polish_refiner.py")
        ep = os.path.join(self.tmp, "opf_test.epub")
        ch = (
            '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">\n'
            '<head><title>Ch 1</title></head>\n'
            '<body><p data-amzn-asin="B001">Clean &amp; clear text.</p></body>\n</html>\n'
        )
        build_valid_epub3(ep, chapters={"OEBPS/text/ch1.xhtml": ch}, extra_opf_attrs=True)
        res = mod19.polish_book_standards(ep, run_epubcheck_after=True)
        self.assertEqual(res["status"], "POLISHED")
        self.assertEqual(res["hygiene_amzn_stripped"], 1)
        if res["epubcheck"].get("available"):
            self.assertTrue(res["epubcheck"].get("passed"), msg=res["epubcheck"])

        with zipfile.ZipFile(ep, "r") as zf:
            opf_bytes = zf.read("OEBPS/content.opf")
            self.assertNotIn(b"ns0:", opf_bytes)
            opf_root = epub_core.parse_xml_bytes(opf_bytes)
            self.assertEqual(epub_core.get_primary_identifier(opf_root), "urn:isbn:9780765326355")
            ref_props = {m.attrib.get("property"): m.text for m in opf_root.findall(".//{*}meta") if m.attrib.get("refines")}
            self.assertEqual(ref_props.get("role"), "aut")
            self.assertEqual(ref_props.get("file-as"), "Jane Writer, Test")
            self.assertEqual(ref_props.get("identifier-type"), "ISBN")

    def test_fix_1_7_cov2_comparative_cover_guard(self):
        penguin = _make_cover_bytes(1400, 2100, "JPEG", "penguin_min", quality=92)
        blurry_thumb = _make_cover_bytes(350, 525, "JPEG", "rich", quality=75)
        blank_stub = _make_cover_bytes(1400, 2100, "PNG", "blank")
        rich_hd = _make_cover_bytes(1400, 2100, "JPEG", "rich", quality=92)

        # Penguin minimalist high-res cover must NOT be replaced by smaller low-res image
        ok_bad, _, _ = epub_core.evaluate_cover_replacement_cov2(penguin, blurry_thumb)
        self.assertFalse(ok_bad)

        # Solid white blank stub MUST be rejected even at 1400x2100
        ok_blank, _, _ = epub_core.evaluate_cover_replacement_cov2(None, blank_stub)
        self.assertFalse(ok_blank)

        # Upgrading from tiny blurry thumb to rich HD cover MUST succeed
        ok_good, _, _ = epub_core.evaluate_cover_replacement_cov2(blurry_thumb, rich_hd)
        self.assertTrue(ok_good)

    def test_fix_1_8_and_1_9_fast_hash_and_targeted_sync(self):
        p1 = os.path.join(self.tmp, "same_len.bin")
        with open(p1, "wb") as f:
            f.write(b"A" * 10000)
        h1 = epub_core.fast_content_hash(p1)
        with open(p1, "wb") as f:
            f.write(b"A" * 5000 + b"B" + b"A" * 4999)
        h2 = epub_core.fast_content_hash(p1)
        self.assertNotEqual(h1, h2)

        mod09 = _load_script("m09", "09_readest_sync_and_metadata.py")
        ep = os.path.join(self.tmp, "Brandon Sanderson", "Mistborn", "01 - Final Empire.epub")
        build_valid_epub3(ep, title="01 - Final Empire", author="Brandon Sanderson", publisher="Tor Books")
        prim = os.path.join(self.tmp, "Roam", "Books", "library.json")
        mirr = os.path.join(self.tmp, "Roam", "library.json")
        bdir = os.path.join(self.tmp, "Roam", "Books")
        tdir = os.path.join(self.tmp, "Local", "cover-thumbnails", "v1")
        b_hash = mod09.compute_book_hash(ep)

        # Seed existing Real pagination (450 pages) and page 42
        epub_core.atomic_write_json(prim, [{
            "hash": b_hash,
            "filePath": ep,
            "progress": [42, 450],
            "tags": ["Old"],
        }], make_bak=False)
        # Seed stray book.epub and stale nav.json inside roaming dir
        os.makedirs(os.path.join(bdir, b_hash), exist_ok=True)
        with open(os.path.join(bdir, b_hash, "book.epub"), "wb") as f:
            f.write(b"stray")
        with open(os.path.join(bdir, b_hash, "nav.json"), "wb") as f:
            f.write(b"{}")

        res = mod09.sync_books_to_readest(
            [ep],
            primary_lib_path=prim,
            mirror_lib_path=mirr,
            books_dir=bdir,
            thumbs_dir=tdir,
            collection_root=self.tmp,
            skip_process_control=True,
        )
        self.assertEqual(res["synced"], 1)
        with open(prim, "r", encoding="utf-8") as f:
            committed = json.load(f)
        self.assertEqual(committed[0]["progress"], [42, 450])
        self.assertTrue(os.path.isfile(mirr))
        roam_files = os.listdir(os.path.join(bdir, b_hash))
        self.assertNotIn("book.epub", roam_files)
        self.assertNotIn("nav.json", roam_files)
        self.assertIn("01 - Final Empire.epub", roam_files)
        self.assertTrue(os.path.isfile(os.path.join(tdir, f"{b_hash}.jpg")))
        self.assertTrue(os.path.isfile(os.path.join(tdir, f"{b_hash}-legacy.jpg")))

    def test_fix_1_11_mat1_backmatter_preserve_links_and_purge(self):
        mod04 = _load_script("m04", "04_backmatter_ad_cleanse.py")
        ep = os.path.join(self.tmp, "mat1.epub")
        chapters = {
            "OEBPS/text/copyright.xhtml": (
                '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
                '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Copyright</title></head>'
                '<body><p>Copyright \u00a9 2025. All rights reserved. ISBN 978-0-00-000000-0.</p></body></html>\n'
            ),
            "OEBPS/text/ch1.xhtml": (
                '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
                '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Chapter 1</title></head>'
                '<body><h1>Chapter 1</h1><p>Main story content.</p></body></html>\n'
            ),
            "OEBPS/text/about_author.xhtml": (
                '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
                '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>About the Author</title></head>'
                '<body><h1>About the Author</h1><p>Author wrote many fantasy epics. Follow at '
                '<a href="https://amazon.com/author-page">Amazon Store</a>.</p></body></html>\n'
            ),
            "OEBPS/text/also_by.xhtml": (
                '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
                '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Also by the Author</title></head>'
                '<body><h1>Also by the Author</h1><ul><li>'
                '<a href="https://amzn.to/buynow">The First Chronicles</a></li></ul></body></html>\n'
            ),
            "OEBPS/text/newsletter.xhtml": (
                '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
                '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Newsletter</title></head>'
                '<body><h1>Sign up for our Newsletter!</h1><p>Get free books via mailchimp.</p>'
                '<img src="../images/promo_banner.png" alt="Promo"/></body></html>\n'
            ),
            "OEBPS/text/mystery_extra.xhtml": (
                '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
                '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Special Reading Guide</title></head>'
                '<body><h1>Book Club Questions</h1><p>Consider how the protagonist evolves.</p></body></html>\n'
            ),
        }
        promo_png = _create_uncompressed_png_bytes(120, 60)
        build_valid_epub3(
            ep,
            chapters=chapters,
            extra_manifest_items=['<item id="promo_img" href="images/promo_banner.png" media-type="image/png"/>'],
            extra_files={"OEBPS/images/promo_banner.png": promo_png},
        )
        res = mod04.cleanse_book(ep, dry_run=False)
        self.assertEqual(res["status"], "CLEANSED")
        self.assertIn("OEBPS/text/newsletter.xhtml", res["removed_docs"])
        self.assertGreaterEqual(res["links_unwrapped"], 2)

        with zipfile.ZipFile(ep, "r") as zf:
            names = zf.namelist()
            self.assertNotIn("OEBPS/text/newsletter.xhtml", names)
            self.assertNotIn("OEBPS/images/promo_banner.png", names)
            self.assertIn("OEBPS/text/copyright.xhtml", names)
            self.assertIn("OEBPS/text/about_author.xhtml", names)
            self.assertIn("OEBPS/text/also_by.xhtml", names)
            also_txt = zf.read("OEBPS/text/also_by.xhtml").decode("utf-8")
            self.assertNotIn("amzn.to", also_txt)
            self.assertIn("The First Chronicles", also_txt)

        epc = epub_core.run_epubcheck(ep)
        if epc.get("available"):
            self.assertTrue(epc["passed"], msg=epc)

    def test_fix_1_13_css_hygiene_protects_cover_code_callouts_and_fonts(self):
        mod07 = _load_script("m07", "07_dark_mode_css_hygiene.py")
        ep = os.path.join(self.tmp, "css_test.epub")
        ch = (
            '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Ch 1</title>'
            '<link rel="stylesheet" type="text/css" href="../css/style.css"/></head>'
            '<body><div class="callout" style="background-color: #ffffff; color: #000000;"><p>Callout</p></div>'
            '<pre style="background-color:#ffffff;">code()</pre>'
            '<p style="background-color: #ffffff; color: #000000;">Body para</p></body></html>\n'
        )
        build_valid_epub3(ep, chapters={"OEBPS/text/ch1.xhtml": ch})
        res = mod07.process_book(ep, normalize_px=True)
        self.assertEqual(res["status"], "PROCESSED")

        with zipfile.ZipFile(ep, "r") as zf:
            css = zf.read("OEBPS/css/style.css").decode("utf-8")
            cov = zf.read("OEBPS/cover.xhtml").decode("utf-8")
            ch1 = zf.read("OEBPS/text/ch1.xhtml").decode("utf-8")
            self.assertIn("@font-face", css)
            self.assertNotIn("!important", css)
            self.assertIn("1em", css)
            self.assertIn(".callout { background-color: #ffffff; color: #000000;", css)
            self.assertIn("background-color: #000000;", cov)
            self.assertIn("background-color: transparent", ch1)

    def test_layers_and_ill1_audit_and_sharpness_gate(self):
        mod05 = _load_script("m05", "05_epub3_popup_footnotes.py")
        mod18 = _load_script("m18", "18_standardize_all_covers.py")
        mod22 = _load_script("m22", "22_illustration_hd_standardizer.py")

        # Test footnotes doc-backlink + cover standardization + EPUBCheck
        ep = os.path.join(self.tmp, "full_features.epub")
        ch_fn = (
            '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Ch1</title></head>'
            '<body><p>Note ref<a id="ref1" href="#fn1">1</a>.</p>'
            '<img src="../images/map_low.png" alt="Map"/>'
            '<aside id="fn1"><p>Footnote body <a href="#ref1">Back</a></p></aside></body></html>\n'
        )
        map_png = _create_uncompressed_png_bytes(160, 120)
        build_valid_epub3(
            ep,
            chapters={"OEBPS/text/ch1.xhtml": ch_fn},
            extra_manifest_items=['<item id="map1" href="images/map_low.png" media-type="image/png"/>'],
            extra_files={"OEBPS/images/map_low.png": map_png},
        )
        r05 = mod05.process_book(ep)
        self.assertEqual(r05["status"], "PROCESSED")
        with zipfile.ZipFile(ep, "r") as zf:
            ch_txt = zf.read("OEBPS/text/ch1.xhtml").decode("utf-8")
            self.assertIn('role="doc-backlink"', ch_txt)
            self.assertIn('noteref', ch_txt)

        r18 = mod18.standardize_book_cover(ep)
        self.assertEqual(r18["status"], "STANDARDIZED")
        with zipfile.ZipFile(ep, "r") as zf:
            cov_txt = zf.read("OEBPS/cover.xhtml").decode("utf-8")
            self.assertIn('preserveAspectRatio="xMidYMid meet"', cov_txt)

        # Read-only ILL-1 Step 1 audit -> ILLUSTRATION_AUDIT.csv
        audit_csv = os.path.join(self.tmp, "ILLUSTRATION_AUDIT.csv")
        rows = mod22.audit_illustrations([ep], audit_csv, min_target_dim=900)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["image_internal_path"], "OEBPS/images/map_low.png")
        self.assertEqual(rows[0]["needs_upgrade_candidate"], "True")
        self.assertEqual(rows[0]["gov04_immune"], "False")
        self.assertTrue(os.path.isfile(audit_csv))

        # Test verified replacement path in ILL-1 Step 2
        hd_map_path = os.path.join(self.tmp, "map_hd.png")
        with open(hd_map_path, "wb") as f:
            f.write(_create_uncompressed_png_bytes(1280, 960))
        r22 = mod22.upgrade_book_illustrations(
            ep,
            replacements_map={"OEBPS/images/map_low.png": hd_map_path},
            run_epubcheck_gate=True,
        )
        self.assertEqual(r22["status"], "UPGRADED")
        self.assertEqual(r22["upgraded"], 1)

        epc = epub_core.run_epubcheck(ep)
        if epc.get("available"):
            self.assertTrue(epc["passed"], msg=epc)

        # Verify GOV-04 windows path warning check
        long_p = "C:\\" + ("VeryLongAuthorSeriesFolder\\" * 10) + "Book.epub"
        self.assertIsNotNone(epub_core.check_windows_path_length(long_p))

    def test_nested_toc_catalog_cov1_guard_and_sharpness_gate(self):
        mod03 = _load_script("m03", "03_toc_and_navigation.py")
        mod12 = _load_script("m12", "12_generate_catalog.py")
        mod13 = _load_script("m13", "13_batch_ai_cover_enhancer.py")
        mod20 = _load_script("m20", "20_master_forensic_auditor.py")

        # 1. Nested multi-volume NCX & EPUB 3 Nav with landmarks
        nodes = [{
            "label": "Volume 1",
            "href": "text/v1_ch1.xhtml",
            "children": [{"label": "Chapter 1", "href": "text/v1_ch1.xhtml"}],
        }]
        ncx_xml = mod03.generate_nested_ncx("Series", "urn:uuid:1", nodes)
        nav_xml = mod03.generate_nested_nav("Series", nodes, cover_href="cover.xhtml", bodymatter_href="text/v1_ch1.xhtml")
        self.assertIn("Volume 1", ncx_xml)
        self.assertIn("Chapter 1", ncx_xml)
        self.assertIn('epub:type="landmarks"', nav_xml)
        self.assertIn('epub:type="bodymatter"', nav_xml)

        # 2. Sub-HD retail cover must remain UNRESOLVED unless --allow-ai + Tier B opt-in
        sub_hd_ep = os.path.join(self.tmp, "CatTest", "01 - SubHD.epub")
        small_cov = _make_cover_bytes(400, 600, "JPEG", "rich", quality=85)
        build_valid_epub3(sub_hd_ep, title="01 - SubHD", publisher="HarperVoyager", cover_bytes=small_cov)
        r13 = mod13.enhance_cover_with_cov1_guard(sub_hd_ep, allow_ai=False)
        self.assertEqual(r13["status"], "UNRESOLVED")

        # 3. Catalog generation includes profile, identifier, cleaner_policies
        cat_json = os.path.join(self.tmp, "cat.json")
        cat_md = os.path.join(self.tmp, "CAT.md")
        entries = mod12.generate_catalog(target_dir=os.path.dirname(sub_hd_ep), catalog_json_path=cat_json, catalog_md_path=cat_md)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["profile"], "PRO-DEFAULT")
        self.assertEqual(entries[0]["identifier"], "urn:isbn:9780765326355")

        # 4. Forensic auditor separates W3C EPUBCheck & [HYGIENE]
        r20 = mod20.audit_book(sub_hd_ep, run_epubcheck=True)
        if r20["epubcheck"].get("available"):
            self.assertTrue(r20["epubcheck"]["passed"], msg=r20["epubcheck"])

        # 5. Direct sharpness gate unit check in run_realesrgan_ill1_upscale via monkeypatch
        orig_run = epub_core.subprocess.run
        try:
            def _fake_blurry_realesrgan(cmd, **kwargs):
                # Output an upscaled but intentionally flat/blurred image with preserved mean color -> MUST fail >=1.5x sharpness gate!
                in_path = cmd[cmd.index("-i") + 1]
                out_path = cmd[cmd.index("-o") + 1]
                with Image.open(in_path) as src_im:
                    mr, mg, mb = epub_core.compute_mean_rgb(src_im)
                blur_im = Image.new("RGB", (640, 480), (int(round(mr)), int(round(mg)), int(round(mb))))
                blur_im.save(out_path, "PNG")
                class _P:
                    returncode = 0
                    stderr = ""
                return _P()

            if os.path.isfile(getattr(epub_core, "REALESRGAN_EXE", "")):
                epub_core.subprocess.run = _fake_blurry_realesrgan
                sharp_in = _create_uncompressed_png_bytes(160, 120)
                up_b, metrics = epub_core.run_realesrgan_ill1_upscale(sharp_in, min_sharpness_gain=1.5)
                self.assertIsNone(up_b)
                self.assertEqual(metrics["status"], "REJECTED_LOW_SHARPNESS_GAIN")
        finally:
            epub_core.subprocess.run = orig_run

    def test_playground_phase1_fanfic_exclusion_and_phase2_graduation(self):
        """Phase 1 excludes PRO-FANFIC from auto cover download & detects duplicates; Phase 2 runs cleanly per book."""
        mod_grad = _load_script("mod_grad", "graduate_ai_playground_books.py")
        pg = os.path.join(self.tmp, "__AI_Playground__")
        fanfic_dir = os.path.join(pg, "Fanfiction")
        os.makedirs(fanfic_dir, exist_ok=True)
        os.makedirs(os.path.join(pg, "covers"), exist_ok=True)

        fan_ep = os.path.join(fanfic_dir, "Test Fic.epub")
        ret_ep = os.path.join(pg, "Test Novel (v1).epub")
        dup_ep = os.path.join(pg, "Test Novel (Retail).epub")

        build_valid_epub3(
            fan_ep,
            title="Test Fic",
            publisher="Archive of Our Own",
            include_cover=False,
        )
        build_valid_epub3(
            ret_ep,
            title="Test Novel",
            publisher="Tor Books",
            include_cover=False,
        )
        build_valid_epub3(
            dup_ep,
            title="Test Novel",
            publisher="Tor Books",
            include_cover=True,
        )

        p1 = mod_grad.inspect_phase1(pg)
        self.assertEqual(p1["count"], 3)
        self.assertIn("Test Fic.epub", p1["fanfic_excluded_from_auto_cover"])
        self.assertIn("test novel", p1["duplicate_title_groups"])
        by_name = {b["filename"]: b for b in p1["books"]}
        self.assertFalse(by_name["Test Fic.epub"]["auto_cover_download"])
        self.assertTrue(by_name["Test Fic.epub"]["manual_cover_required"])
        self.assertTrue(by_name["Test Novel (v1).epub"]["auto_cover_download"])

        # Dry-run Phase 2 graduation leaves EPUB untouched, then apply graduates cleanly per book
        with open(ret_ep, "rb") as bf:
            before_bytes = bf.read()
        dry_res = mod_grad.graduate_book(ret_ep, dry_run=True, sync_readest=False)
        with open(ret_ep, "rb") as af:
            self.assertEqual(af.read(), before_bytes)
        self.assertEqual(dry_res["profile"], "PRO-DEFAULT")

        apply_res = mod_grad.graduate_book(dup_ep, dry_run=False, sync_readest=False)
        if epub_core.run_epubcheck(dup_ep).get("available"):
            self.assertTrue(apply_res["epubcheck_passed"], msg=apply_res)


class Part21ChainRepairTests(unittest.TestCase):
    """Verifies automated Part 21 ('The Chain Level') repairs in 19_standards_polish_refiner.py pass W3C EPUBCheck."""

    def test_part21_chain_edge_cases_automated_in_19(self) -> None:
        mod19 = _load_script("mod19_part21_test", "19_standards_polish_refiner.py")
        uid_val = "urn:uuid:22222222-2222-2222-2222-222222222222"

        with tempfile.TemporaryDirectory() as tmp:
            ep = os.path.join(tmp, "part21_broken.epub")
            with zipfile.ZipFile(ep, "w") as zf:
                zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
                zf.writestr(
                    "META-INF/container.xml",
                    b'<?xml version="1.0" encoding="utf-8"?>'
                    b'<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                    b'<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
                    b"</container>",
                )
                zf.writestr(
                    "OEBPS/content.opf",
                    f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
  <metadata>
    <dc:identifier id="uid">{uid_val}</dc:identifier>
    <dc:title>Part 21 Regression Test</dc:title>
    <dc:creator opf:role="aut" opf:file-as="Doe, Jane">Jane Doe</dc:creator>
    <dc:language>en</dc:language>
    <dc:subject></dc:subject>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="chap1" href="chap1.xhtml" media-type="application/xhtml+xml"/>
    <item id="fig" href="fig.svg" media-type="image/svg+xml" properties="svg"/>
  </manifest>
  <spine toc="ncx">
    <itemref idref="chap1"/>
    <itemref idref="orphan_missing"/>
  </spine>
  <guide>
    <reference type="text" title="Broken Guide" href="missing_guide.xhtml"/>
  </guide>
  <tours><tour id="t1"/></tours>
</package>""".encode("utf-8"),
                )
                zf.writestr(
                    "OEBPS/nav.xhtml",
                    """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" style="background:#fff">
<head><meta http-equiv="content-type" content="text/html; charset=utf-8"/><title>Nav</title></head>
<body>
  <nav epub:type=“toc”>
    <ol>
      <li>Part One
        <ol>
          <li><a href=“chap1.xhtml”>Chapter 1</a></li>
        </ol>
      </li>
      <li><a href="ghost_missing.xhtml">Ghost Link</a></li>
    </ol>
  </nav>
  <nav epub:type="landmarks">
    <ol>
      <li><a epub:type="cover" href="chap1.xhtml">Cover 1</a></li>
      <li><a epub:type="cover" href="chap1.xhtml">Cover 2</a></li>
    </ol>
  </nav>
</body>
</html>""".encode("utf-8"),
                )
                zf.writestr(
                    "OEBPS/chap1.xhtml",
                    """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">
<html xmlns="http://www.w3.org/1999/xhtml" style="color:#000">
<head><meta http-equiv="content-type" content="text/html; charset=utf-8"/><title>Chapter 1</title></head>
<body>
  <h1 id="sec1" data-amzn-removed="1">Heading One</h1>
  <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>
  <p>Before<img alt="phantom"/>Keep tail text.</p>
  <p>See <a href="kindle:embed:001">Kindle Label</a> and <a href="dead_local.xhtml">Dead Link</a>.</p>
</body>
</html>""".encode("utf-8"),
                )
                zf.writestr("OEBPS/fig.svg", b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"/>')
                zf.writestr(
                    "OEBPS/toc.ncx",
                    """<?xml version="1.0" encoding="utf-8"?>
<ncx version="2005-1">
  <head>
    <meta name="dtb:uid" content="WRONG-UID"/>
    <meta name="dtb:depth" content="2"/>
  </head>
  <docTitle><text>Part 21 Test</text></docTitle>
  <navMap>
    <navPoint id="np1" playOrder="0"><navLabel><text>Ch 1</text></navLabel><content src="chap1.xhtml"/></navPoint>
    <navPoint id="np-dead" playOrder="4"><navLabel><text>Dead</text></navLabel><content src="missing.xhtml"/></navPoint>
    <navPoint id="np-badfrag" playOrder="6"><navLabel><text>BadFrag</text></navLabel><content src="chap1.xhtml#missing_id"/></navPoint>
    <navPoint id="np2" playOrder="9"><navLabel><text>Sec 1</text></navLabel><content src="chap1.xhtml#sec1"/></navPoint>
  </navMap>
</ncx>""".encode("utf-8"),
                )

            res = mod19.polish_book_standards(ep, dry_run=False, run_epubcheck_after=True)
            epc = res.get("epubcheck", {})
            if epc.get("available"):
                self.assertTrue(epc.get("passed"), f"EPUBCheck failed after Part 21 polish: {epc.get('messages')}")

            with zipfile.ZipFile(ep, "r") as zout:
                opf_xml = epub_core.parse_xml_bytes(zout.read("OEBPS/content.opf"))
                self.assertEqual(opf_xml.attrib.get("version"), "3.0")
                self.assertEqual(epub_core.get_primary_identifier(opf_xml), uid_val)
                self.assertIsNone(opf_xml.find("{*}tours"))
                self.assertIsNone(opf_xml.find("{*}guide"))
                self.assertEqual(len(opf_xml.findall(".//{*}spine/{*}itemref")), 1)
                self.assertEqual(len(opf_xml.findall(".//{http://purl.org/dc/elements/1.1/}subject")), 0)
                mod_meta = [m for m in opf_xml.findall(".//{*}meta") if m.attrib.get("property") == "dcterms:modified"]
                self.assertEqual(len(mod_meta), 1)

                items = {it.attrib["id"]: it for it in opf_xml.findall(".//{*}manifest/{*}item")}
                self.assertIn("svg", (items["chap1"].attrib.get("properties") or "").split())
                self.assertNotIn("svg", (items["fig"].attrib.get("properties") or "").split())

                chap_txt = zout.read("OEBPS/chap1.xhtml").decode("utf-8")
                self.assertIn("<!DOCTYPE html>", chap_txt)
                self.assertIn('charset="utf-8"', chap_txt)
                self.assertNotIn("http-equiv", chap_txt.lower())
                self.assertNotIn("<html xmlns=\"http://www.w3.org/1999/xhtml\" style=", chap_txt)
                self.assertNotIn("<img", chap_txt)
                self.assertIn("Keep tail text.", chap_txt)
                self.assertNotIn("kindle:embed:", chap_txt)
                self.assertIn("Kindle Label", chap_txt)
                self.assertIn("Dead Link", chap_txt)
                self.assertNotIn("data-amzn-", chap_txt)

                nav_txt = zout.read("OEBPS/nav.xhtml").decode("utf-8")
                self.assertNotIn("“", nav_txt)
                self.assertIn("<span>Part One</span>", nav_txt)
                self.assertNotIn("Ghost Link", nav_txt)
                self.assertNotIn("Cover 2", nav_txt)

                ncx_xml = epub_core.parse_xml_bytes(zout.read("OEBPS/toc.ncx"))
                self.assertEqual(ncx_xml.nsmap.get(None), epub_core.NCX_NS)
                dtb_uid = next(m for m in ncx_xml.findall(".//{*}meta") if m.attrib.get("name") == "dtb:uid")
                self.assertEqual(dtb_uid.attrib.get("content"), uid_val)
                nps = ncx_xml.findall(".//{*}navPoint")
                self.assertEqual([np.attrib.get("playOrder") for np in nps], ["1", "2"])


class ManageBackupsTests(unittest.TestCase):
    def test_singular_three_file_backup_lifecycle_and_prune(self) -> None:
        import manage_backups

        with tempfile.TemporaryDirectory() as tmp:
            coll = os.path.join(tmp, "Collection")
            scripts_dir = os.path.join(coll, "__Scripts__")
            notes_dir = os.path.join(coll, "__Notes__")
            bdir = os.path.join(coll, "__Backups__")
            os.makedirs(scripts_dir)
            os.makedirs(notes_dir)
            os.makedirs(os.path.join(bdir, "old_mirror_dir"))
            with open(os.path.join(bdir, "old_redundant.zip"), "wb") as f:
                f.write(b"stale")
            with open(os.path.join(scripts_dir, "helper.py"), "w", encoding="utf-8") as f:
                f.write("print('ok')\n")
            with open(os.path.join(notes_dir, "ebooks.md"), "w", encoding="utf-8") as f:
                f.write("# Notes\n")

            book1 = os.path.join(coll, "Author A", "Book 1.epub")
            book2 = os.path.join(coll, "Author B", "Book 2.epub")
            build_valid_epub3(book1, title="Book 1", author="Author A")
            build_valid_epub3(book2, title="Book 2", author="Author B")

            readest_json = os.path.join(tmp, "library.json")
            epub_core.atomic_write_json(readest_json, [{"hash": "abc", "progress": [12, 100]}], make_bak=False)

            res_full = manage_backups.run_backup(
                action="full",
                reason="Initial singular consolidation",
                collection_root=coll,
                backups_dir=bdir,
                readest_lib_json=readest_json,
                prune_legacy=True,
            )
            self.assertEqual(res_full["book_count"], 2)
            self.assertEqual(
                set(res_full["backups_dir_files"]),
                {manage_backups.BOOKS_ZIP_NAME, manage_backups.CODE_ZIP_NAME, manage_backups.MANIFEST_NAME},
            )
            self.assertIn("old_mirror_dir", res_full["pruned_legacy"])
            self.assertIn("old_redundant.zip", res_full["pruned_legacy"])

            # Mutate library: remove book2, update book1, add book3
            os.remove(book2)
            with open(book1, "ab") as f:
                f.write(b"\x00")
            book3 = os.path.join(coll, "Author C", "Book 3.epub")
            build_valid_epub3(book3, title="Book 3", author="Author C")

            res_upd = manage_backups.run_backup(
                action="update",
                reason="Incremental intake & edit",
                collection_root=coll,
                backups_dir=bdir,
                readest_lib_json=readest_json,
                prune_legacy=False,
            )
            self.assertEqual(res_upd["book_count"], 2)
            self.assertEqual(res_upd["delta"]["added"], ["Author C/Book 3.epub"])
            self.assertEqual(res_upd["delta"]["updated"], ["Author A/Book 1.epub"])
            self.assertEqual(res_upd["delta"]["removed"], ["Author B/Book 2.epub"])

            ver = manage_backups.verify_backup(collection_root=coll, backups_dir=bdir, allow_legacy=False)
            self.assertTrue(ver["ok"], f"Backup verify failed: {ver}")

    def test_prune_originals_requires_verified_backup_and_cleans_dirs(self) -> None:
        import manage_backups

        with tempfile.TemporaryDirectory() as tmp:
            coll = os.path.join(tmp, "Collection")
            scripts_dir = os.path.join(coll, "__Scripts__")
            bdir = os.path.join(coll, "__Backups__")
            os.makedirs(scripts_dir)
            with open(os.path.join(scripts_dir, "helper.py"), "w", encoding="utf-8") as f:
                f.write("print('ok')\n")

            book1 = os.path.join(coll, "Author A", "Book 1.epub")
            build_valid_epub3(book1, title="Book 1", author="Author A")
            orig_dir = os.path.join(coll, "Author A", "Book 1_originals")
            os.makedirs(orig_dir)
            with open(os.path.join(orig_dir, "Book 1_original.epub"), "wb") as f:
                f.write(b"original-backup")

            # Must refuse before a verified central backup exists
            with self.assertRaises(RuntimeError):
                manage_backups.prune_originals_dirs(collection_root=coll, backups_dir=bdir)
            self.assertTrue(os.path.isdir(orig_dir))

            manage_backups.run_backup(
                action="full",
                reason="Pre-prune verified backup",
                collection_root=coll,
                backups_dir=bdir,
                readest_lib_json=os.path.join(tmp, "missing_lib.json"),
                prune_legacy=True,
            )

            dry = manage_backups.prune_originals_dirs(collection_root=coll, backups_dir=bdir, dry_run=True)
            self.assertEqual(dry["status"], "DRY_RUN")
            self.assertEqual(dry["pruned_count"], 1)
            self.assertTrue(os.path.isdir(orig_dir))

            pruned = manage_backups.prune_originals_dirs(collection_root=coll, backups_dir=bdir, dry_run=False)
            self.assertEqual(pruned["status"], "OK")
            self.assertEqual(pruned["pruned_count"], 1)
            self.assertFalse(os.path.exists(orig_dir))
            self.assertTrue(os.path.isfile(book1))
            self.assertTrue(manage_backups.verify_backup(collection_root=coll, backups_dir=bdir)["ok"])


class OpfNamespaceAndDuplicateIdTests(unittest.TestCase):
    def test_strips_ns0_promotes_meta_dedup_ids_and_prunes_orphan_link_refines(self) -> None:
        raw_opf = b"""<?xml version="1.0" encoding="utf-8"?>
<ns0:package xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:ns0="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="BookId">
  <ns0:metadata>
    <dc:title>Test Book</dc:title>
    <dc:identifier id="BookId">urn:uuid:11111111-1111-1111-1111-111111111111</dc:identifier>
    <dc:identifier id="BookId">9780000000001</dc:identifier>
    <dc:creator>Author</dc:creator>
    <dc:language>en</dc:language>
    <ns0:meta property="role" refines="#missing_author" scheme="marc:relators">aut</ns0:meta>
    <ns0:link refines="#missing_author" href="https://example.org" rel="schema:url"/>
    <meta xmlns="" property="belongs-to-collection" id="calibre-series">Test Series</meta>
  </ns0:metadata>
  <ns0:manifest>
    <ns0:item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <ns0:item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
  </ns0:manifest>
  <ns0:spine>
    <ns0:itemref idref="ch1"/>
  </ns0:spine>
</ns0:package>"""
        opf_root = epub_core.parse_xml_bytes(raw_opf)
        fmap = {
            "mimetype": b"application/epub+zip",
            "OEBPS/content.opf": raw_opf,
            "OEBPS/nav.xhtml": b"<html xmlns='http://www.w3.org/1999/xhtml'/>",
            "OEBPS/ch1.xhtml": b"<html xmlns='http://www.w3.org/1999/xhtml'/>",
        }
        state = epub_core.prepare_opf_part21(opf_root, fmap, "OEBPS/content.opf")
        clean_root = state["opf_root"]
        serialized = epub_core.serialize_xml_bytes(clean_root).decode("utf-8")

        self.assertNotIn("ns0", serialized)
        self.assertIn('xmlns="http://www.idpf.org/2007/opf"', serialized)
        self.assertNotIn('xmlns=""', serialized)

        reparsed = epub_core.parse_xml_bytes(serialized.encode("utf-8"))
        self.assertEqual(reparsed.attrib.get("unique-identifier"), "BookId")
        self.assertEqual(
            epub_core.get_primary_identifier(reparsed),
            "urn:uuid:11111111-1111-1111-1111-111111111111",
        )
        ids = [el.attrib["id"] for el in reparsed.iter() if el.attrib.get("id")]
        self.assertEqual(len(ids), len(set(ids)), f"Duplicate OPF ids remain: {ids}")
        self.assertIn("BookId", ids)
        self.assertNotIn("missing_author", serialized)

    def test_opf_integrity_dedup_date_guide_and_xhtml_nav_repair(self):
        raw_opf = b"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf"
         xmlns:dc="http://purl.org/dc/elements/1.1/"
         version="1.0" unique-identifier="MissingId">
  <metadata>
    <dc:identifier id="RealId">9780000000001</dc:identifier>
    <dc:title>OPF Structural Check</dc:title>
    <dc:language>en</dc:language>
    <dc:date>2020-01-01</dc:date>
    <dc:date>2025-05-05</dc:date>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="ch_a" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch_dup" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
  </manifest>
  <spine toc="ncx">
    <itemref idref="ch_dup"/>
  </spine>
  <guide>
    <reference type="toc" title="Contents" href="toc.ncx"/>
    <reference type="text" title="Unmanifested" href="ghost.xhtml"/>
  </guide>
</package>"""
        opf_root = epub_core.parse_xml_bytes(raw_opf)
        fmap = {
            "mimetype": b"application/epub+zip",
            "content.opf": raw_opf,
            "nav.xhtml": b"<html xmlns='http://www.w3.org/1999/xhtml'/>",
            "ch1.xhtml": b"<html xmlns='http://www.w3.org/1999/xhtml'/>",
            "toc.ncx": b"<ncx xmlns='http://www.daisy.org/z3986/2005/ncx/'/>",
        }
        state = epub_core.prepare_opf_part21(opf_root, fmap, "content.opf")
        res = state["opf_root"]
        self.assertEqual(res.attrib.get("version"), "3.0")
        self.assertEqual(res.attrib.get("unique-identifier"), "RealId")
        dc_dates = res.findall(".//{http://purl.org/dc/elements/1.1/}date")
        self.assertEqual(len(dc_dates), 1)
        items = res.findall(".//{http://www.idpf.org/2007/opf}item")
        ch_items = [i for i in items if i.attrib.get("href") == "ch1.xhtml"]
        self.assertEqual(len(ch_items), 1)
        itemrefs = res.findall(".//{http://www.idpf.org/2007/opf}itemref")
        self.assertEqual(itemrefs[0].attrib.get("idref"), ch_items[0].attrib.get("id"))
        guides = res.findall(".//{http://www.idpf.org/2007/opf}reference")
        self.assertEqual(len(guides), 1)
        self.assertEqual(guides[0].attrib.get("href"), "nav.xhtml")

        broken_xhtml = (
            b'<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml" '
            b'xmlns:epub="http://www.idpf.org/2007/ops"><body>'
            b'< id="footnote-1" epub:type="footnote" epub:type="footnote"><p>Hi&nbsp;& goodbye</p></aside>'
            b'</body></html>'
        )
        fixed_x, notes = epub_core.repair_xhtml_and_nav_bytes(broken_xhtml, is_nav=False)
        self.assertTrue(notes)
        parsed = epub_core.LET.fromstring(fixed_x, parser=epub_core.LET.XMLParser(resolve_entities=False))
        self.assertIsNotNone(parsed.find(".//{http://www.w3.org/1999/xhtml}aside"))

        broken_nav = (
            b'<?xml version="1.0" encoding="utf-8"?><!DOCTYPE html>'
            b'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><body>'
            b'<nav epub:type="toc"><ol><li><span>Empty Heading</span></li><li><a href="ch1.xhtml">Ch 1</a></li></ol></nav>'
            b'<nav epub:type="landmarks"><ol></ol></nav></body></html>'
        )
        fixed_nav, _ = epub_core.repair_xhtml_and_nav_bytes(broken_nav, is_nav=True)
        nav_root = epub_core.LET.fromstring(fixed_nav, parser=epub_core.LET.XMLParser(resolve_entities=False))
        self.assertEqual(len(nav_root.xpath(".//*[local-name()='li']")), 1)
        self.assertEqual(len(nav_root.xpath(".//*[local-name()='nav']")), 1)


class RegressionAuditFixesTests(unittest.TestCase):
    """Verifies fixes for profile gating, LOTM/FANFIC profile accuracy, Readest sync preservation, backups, and covers."""

    def test_profile_gating_lotm_isolation_and_fanfic_gov04(self) -> None:
        # 1. Non-LOTM webnovel must NOT resolve to PRO-LOTM
        orv_prof = epub_core.resolve_book_profile(
            file_path=r"C:\Lib\singNsong\Omniscient Reader's Viewpoint\01.epub",
            publisher="Ize Press",
            tags=["Webnovel", "LitRPG"],
        )
        self.assertEqual(orv_prof["profile_id"], "PRO-WEBNOVEL")

        # 2. PRO-FANFIC must enforce GOV-04 artwork immunity
        fan_prof = epub_core.resolve_book_profile(file_path=r"C:\Lib\Fanfic Avatar\Story.epub", publisher="Archive of Our Own")
        self.assertEqual(fan_prof["profile_id"], "PRO-FANFIC")
        imm, _ = epub_core.is_illustration_immune(file_path=r"C:\Lib\Fanfic Avatar\Story.epub", profile=fan_prof)
        self.assertTrue(imm)

        # 3. 08_typographical_polish --profile-gated must run on PRO-FANFIC and skip PRO-DEFAULT
        mod08 = _load_script("mod08_reg", "08_typographical_polish.py")
        with tempfile.TemporaryDirectory() as tmp:
            fan_ep = os.path.join(tmp, "Fanfiction", "Fic.epub")
            ret_ep = os.path.join(tmp, "Retail", "Book.epub")
            ch = {
                "OEBPS/text/ch1.xhtml": (
                    '<?xml version="1.0" encoding="utf-8"?><!DOCTYPE html>'
                    '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Ch 1</title></head>'
                    '<body><p>"Hello \'em," she said--quietly...</p></body></html>'
                )
            }
            build_valid_epub3(fan_ep, title="Fic", publisher="Archive of Our Own", chapters=ch)
            build_valid_epub3(ret_ep, title="Book", publisher="Tor Books", chapters=ch)

            r_fan = mod08.process_book(fan_ep, profile_gated=True, dry_run=False)
            r_ret = mod08.process_book(ret_ep, profile_gated=True, dry_run=False)
            self.assertEqual(r_fan["status"], "PROCESSED")
            self.assertGreater(r_fan["files_changed"], 0)
            self.assertEqual(r_ret["status"], "PROFILE_SKIPPED")

    def test_blank1_txt06_and_footnote_backup(self) -> None:
        raw = (
            '<body><p><i>the </i>car went\u2018em--fast</p>'
            '<code><i>keep </i>code--unchanged</code>'
            '<p class="sp">&nbsp;<br/></p></body>'
        )
        cleaned = epub_core.clean_trailing_boundary_artifacts(raw)
        self.assertNotIn('class="sp"', cleaned)
        polished = epub_core.polish_subtle_typography(cleaned)
        self.assertIn("<i>the</i> car", polished)
        self.assertIn("\u2019em\u2014fast", polished)
        self.assertIn("<code><i>keep </i>code--unchanged</code>", polished)

        mod05 = _load_script("mod05_reg", "05_epub3_popup_footnotes.py")
        with tempfile.TemporaryDirectory() as tmp:
            ep = os.path.join(tmp, "notes.epub")
            bak_dir = os.path.join(tmp, "baks")
            ch = {
                "OEBPS/text/ch1.xhtml": (
                    '<?xml version="1.0" encoding="utf-8"?><!DOCTYPE html>'
                    '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Ch 1</title></head>'
                    '<body><p>Text<a href="#fn1">1</a></p><aside id="fn1"><p>Note <a href="#fnref1">back</a></p></aside></body></html>'
                )
            }
            build_valid_epub3(ep, title="Notes", publisher="Tor Books", chapters=ch)
            res = mod05.process_book(ep, dry_run=False, backup_root=bak_dir)
            self.assertEqual(res["status"], "PROCESSED")
            self.assertTrue(os.path.isdir(bak_dir) and len(os.listdir(bak_dir)) == 1)
            self.assertTrue(os.path.isfile(os.path.join(tmp, "notes_changelog.json")))

    def test_readest_sync_preserves_config_aligns_groupid_and_writes_coverhash_thumb(self) -> None:
        mod09 = _load_script("mod09_reg", "09_readest_sync_and_metadata.py")
        with tempfile.TemporaryDirectory() as tmp:
            coll = os.path.join(tmp, "Collection")
            ep1 = os.path.join(coll, "Brandon Sanderson", "Book1.epub")
            ep2 = os.path.join(coll, "Brandon Sanderson", "Book2.epub")
            build_valid_epub3(ep1, title="Book 1", author="Brandon Sanderson")
            build_valid_epub3(ep2, title="Book 2", author="Brandon Sanderson")

            roam = os.path.join(tmp, "Roaming", "Readest")
            books_dir = os.path.join(roam, "Books")
            thumbs_dir = os.path.join(tmp, "Local", "cover-thumbnails", "v1")
            p_lib = os.path.join(books_dir, "library.json")
            m_lib = os.path.join(roam, "library.json")
            os.makedirs(books_dir, exist_ok=True)

            h1 = mod09.compute_book_hash(ep1)
            os.makedirs(os.path.join(books_dir, h1), exist_ok=True)
            with open(os.path.join(books_dir, h1, "config.json"), "w", encoding="utf-8") as cf:
                json.dump({"progress": [12, 300], "location": "epubcfi(/6/8)", "booknotes": [{"id": "n1"}]}, cf)
            with open(p_lib, "w", encoding="utf-8") as lf:
                json.dump([{"hash": h1, "title": "Book 1", "groupName": "Brandon Sanderson", "groupId": "f148e82", "filePath": ep1, "progress": [12, 300]}], lf)

            res = mod09.sync_books_to_readest(
                [ep1, ep2],
                primary_lib_path=p_lib,
                mirror_lib_path=m_lib,
                books_dir=books_dir,
                thumbs_dir=thumbs_dir,
                collection_root=coll,
                skip_process_control=True,
            )
            self.assertEqual(res["status"], "SYNCED")
            with open(os.path.join(books_dir, h1, "config.json"), "r", encoding="utf-8") as cf:
                cfg = json.load(cf)
            self.assertEqual(cfg["location"], "epubcfi(/6/8)")
            self.assertEqual(cfg["booknotes"], [{"id": "n1"}])
            self.assertEqual(cfg["progress"], [12, 300])

            with open(p_lib, "r", encoding="utf-8") as lf:
                synced_lib = json.load(lf)
            gids = {b["groupId"] for b in synced_lib}
            self.assertEqual(gids, {"f148e82"})
            cov_h = synced_lib[0]["coverHash"]
            self.assertRegex(cov_h, r"^[0-9a-f]{32}$")
            self.assertTrue(os.path.isfile(os.path.join(thumbs_dir, f"{h1}-{cov_h}.jpg")))

    def test_manage_backups_inspect_and_cover14_approved_subdir(self) -> None:
        mod_bak = _load_script("mod_bak_reg", "manage_backups.py")
        mod14 = _load_script("mod14_reg", "14_restore_blurry_and_retail_covers.py")
        with tempfile.TemporaryDirectory() as tmp:
            ln_ep = os.path.join(tmp, "Re Zero", "Vol 01.epub")
            build_valid_epub3(ln_ep, title="Vol 01", publisher="Yen Press")
            q = mod_bak._inspect_epub_quick(ln_ep, tmp)
            self.assertEqual(q["profile"], "PRO-LN")
            self.assertTrue(q["gov04_immune"])

            # Cover in covers/approved/ + RGBA PNG onto EPUB with no cover
            covers_dir = os.path.join(tmp, "covers")
            approved = os.path.join(covers_dir, "approved")
            os.makedirs(approved, exist_ok=True)
            rich_png = _make_cover_bytes(1400, 2100, "PNG", "rich")
            with Image.open(io.BytesIO(rich_png)) as src_im:
                rgba_im = src_im.convert("RGBA")
                png_cov = os.path.join(approved, "No Cover Book.png")
                rgba_im.save(png_cov, "PNG")

            nocov_ep = os.path.join(tmp, "No Cover Book.epub")
            build_valid_epub3(nocov_ep, title="No Cover Book", publisher="Tor Books", include_cover=False)
            found = mod14._find_staged_retail_cover(nocov_ep, covers_dir)
            self.assertEqual(found, png_cov)
            r14 = mod14.restore_cover_from_retail(nocov_ep, cover_file=found, backup_root=os.path.join(tmp, "baks"))
            self.assertEqual(r14["status"], "RESTORED")
            with zipfile.ZipFile(nocov_ep, "r") as zf:
                opf = zf.read("OEBPS/content.opf").decode("utf-8")
                self.assertIn('id="cover-image"', opf)
                self.assertIn("OEBPS/images/cover.jpg", zf.namelist())


if __name__ == "__main__":
    unittest.main()
