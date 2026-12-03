#!/usr/bin/env python3
"""
epub_core.py: Shared Governance, Structure, Typography, Imaging, and Sync Engine.

Implements the layered policy architecture (GOV -> STR -> TXT -> VIS -> LIB -> SYNC -> PRO -> OPS)
for the E-Book Collection toolchain so scripts share one tested, non-duplicated implementation.
"""

from __future__ import annotations

import copy
import hashlib
import html
import io
import json
import math
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
import urllib.parse
import zipfile
from datetime import datetime, timezone
from html.entities import name2codepoint
from typing import Any, Dict, List, Optional, Sequence, Tuple

import lxml.etree as LET
import lxml.html
import numpy as np
import psutil
from PIL import Image, ImageFilter

# ---------------------------------------------------------------------------
# 0. PATHS & TOOLCHAIN DISCOVERY
# ---------------------------------------------------------------------------

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
COLLECTION_ROOT = os.path.dirname(SCRIPT_DIR)
PROFILES_DIR = os.path.join(SCRIPT_DIR, "profiles")
BOOK_OVERRIDES_PATH = os.path.join(PROFILES_DIR, "book_overrides.json")
TOOLS_DIR = os.path.join(SCRIPT_DIR, "tools")

BUNDLED_EPUBCHECK_JAR = os.path.join(TOOLS_DIR, "epubcheck-5.4.0", "epubcheck.jar")
BUNDLED_REALESRGAN_EXE = os.path.join(TOOLS_DIR, "realesrgan", "realesrgan-ncnn-vulkan.exe")
BUNDLED_REALESRGAN_MODELS = os.path.join(TOOLS_DIR, "realesrgan", "models")

READEST_ROAMING_ROOT = os.path.expandvars(r"%APPDATA%\com.bilingify.readest\Readest")
READEST_ROAMING_BOOKS = os.path.join(READEST_ROAMING_ROOT, "Books")
READEST_PRIMARY_LIB_JSON = os.path.join(READEST_ROAMING_BOOKS, "library.json")
READEST_MIRROR_LIB_JSON = os.path.join(READEST_ROAMING_ROOT, "library.json")
READEST_LOCAL_THUMBS = os.path.expandvars(r"%LOCALAPPDATA%\com.bilingify.readest\cover-thumbnails\v1")
READEST_LOCAL_EBWEBVIEW = os.path.expandvars(r"%LOCALAPPDATA%\com.bilingify.readest\EBWebView")
_READEST_LOCAL_EXE = os.path.expandvars(r"%LOCALAPPDATA%\Programs\Readest\readest.exe")
READEST_EXE_PATH = (
    _READEST_LOCAL_EXE
    if os.path.isfile(_READEST_LOCAL_EXE)
    else r"C:\Program Files\Readest\Readest.exe"
)

MAX_SAFE_WIN_PATH = 240

OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
DCTERMS_NS = "http://purl.org/dc/terms/"
XHTML_NS = "http://www.w3.org/1999/xhtml"
EPUB_NS = "http://www.idpf.org/2007/ops"
NCX_NS = "http://www.daisy.org/z3986/2005/ncx/"
XML_NS = "http://www.w3.org/XML/1998/namespace"

CLEANER_META_NAME = "cleaner:policies"
WORDS_PER_PAGE_FALLBACK = 215


# ---------------------------------------------------------------------------
# 1. GOVERNANCE (GOV) & PROFILES (PRO)
# ---------------------------------------------------------------------------

IMMUNE_SERIES_KEYWORDS: Tuple[str, ...] = (
    "re:zero", "re_zero", "rezero",
    "mushoku tensei",
    "konosuba",
    "overlord",
    "baccano",
    "so i'm a spider", "so im a spider", "kumo desu",
    "classroom of the elite",
    "ascendance of a bookworm",
    "the beginning after the end", "tbate",
    "omniscient reader",
    "lord of the mysteries", "circle of inevitability",
    "harry potter",
    "a song of ice and fire", "game of thrones", "clash of kings", "storm of swords", "feast for crows", "dance with dragons",
    "the stormlight archive", "way of kings", "words of radiance", "oathbringer", "rhythm of war", "wind and truth",
    "mistborn",
    "the wheel of time", "eye of the world", "great hunt", "dragon reborn", "shadow rising",
    "the first law",
    "lord of the rings", "fellowship of the ring", "two towers", "return of the king",
    "the hobbit",
    "dune",
    "red rising",
    "sapiens",
    "1984",
)

LIGHT_NOVEL_PUBLISHERS: Tuple[str, ...] = (
    "yen press", "yen on", "j-novel club", "seven seas", "airship", "one peace books", "tentai books"
)


def load_profile(profile_id: str = "PRO-DEFAULT") -> Dict[str, Any]:
    """Loads a named JSON profile from profiles/, resolving single inheritance cleanly."""
    clean_id = (profile_id or "PRO-DEFAULT").strip()
    path = os.path.join(PROFILES_DIR, f"{clean_id}.json")
    if not os.path.isfile(path):
        path = os.path.join(PROFILES_DIR, "PRO-DEFAULT.json")
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    merged_overrides: Dict[str, Any] = {}
    for parent_id in data.get("inherits", []):
        parent = load_profile(parent_id)
        merged_overrides.update(parent.get("overrides", {}))
    merged_overrides.update(data.get("overrides", {}))
    data["overrides"] = merged_overrides
    return data


def load_book_overrides(path: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """Loads declarative per-book exceptions from profiles/book_overrides.json."""
    target = path or BOOK_OVERRIDES_PATH
    if not os.path.isfile(target):
        return {}
    try:
        with open(target, "r", encoding="utf-8") as f:
            data = json.load(f)
        books = data.get("books", {}) if isinstance(data, dict) else {}
        return books if isinstance(books, dict) else {}
    except Exception:
        return {}


def get_book_override(
    file_path: str = "",
    identifier: str = "",
    overrides_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Looks up a declarative per-book override by collection-relative path, basename, or identifier."""
    books = load_book_overrides(overrides_path)
    if not books:
        return {}
    norm_fp = (file_path or "").replace("\\", "/")
    rel_fp = ""
    if file_path:
        try:
            rel_fp = os.path.relpath(os.path.abspath(file_path), os.path.abspath(COLLECTION_ROOT)).replace("\\", "/")
        except ValueError:
            rel_fp = norm_fp
    base_fp = posixpath.basename(norm_fp).lower() if norm_fp else ""
    id_low = (identifier or "").strip().lower()

    for key, val in books.items():
        if not isinstance(val, dict):
            continue
        k_norm = key.replace("\\", "/").strip().lower()
        if rel_fp and rel_fp.lower() == k_norm:
            return val
        if norm_fp and norm_fp.lower().endswith("/" + k_norm):
            return val
        if id_low and k_norm == id_low:
            return val
        if base_fp and "/" not in k_norm and k_norm == base_fp:
            return val
    return {}


def should_skip_policy(
    file_path: str,
    policy_id: str,
    identifier: str = "",
    overrides_path: Optional[str] = None,
) -> bool:
    """Returns True when profiles/book_overrides.json explicitly exempts this book from `policy_id`."""
    ov = get_book_override(file_path=file_path, identifier=identifier, overrides_path=overrides_path)
    skips = ov.get("skip_policies") or []
    p_low = (policy_id or "").strip().lower()
    return any(str(s).strip().lower() == p_low for s in skips)


def resolve_book_profile(
    file_path: str = "",
    publisher: str = "",
    tags: Optional[Sequence[str]] = None,
    explicit_profile: Optional[str] = None,
) -> Dict[str, Any]:
    """Determines the active PRO-* profile for a book without bypassing GOV precedence."""
    if explicit_profile:
        return load_profile(explicit_profile)

    override = get_book_override(file_path=file_path)
    if override.get("profile"):
        return load_profile(str(override["profile"]))

    fp_low = (file_path or "").lower().replace("\\", "/")
    pub_low = (publisher or "").lower()
    tags_low = " ".join(t.lower() for t in (tags or []))

    for pid in ("PRO-LOTM", "PRO-LN", "PRO-FANFIC", "PRO-WEBNOVEL"):
        prof = load_profile(pid)
        hints = prof.get("detect_hints", {})
        folder_match = any(h.lower() in fp_low for h in hints.get("folders", []) if h)
        pub_match = any(h.lower() in pub_low for h in hints.get("publishers", []) if h)
        tag_match = any(h.lower() in tags_low for h in hints.get("tags", []) if h)
        if folder_match or pub_match or tag_match:
            return prof

    return load_profile("PRO-DEFAULT")


def is_illustration_immune(
    file_path: str = "",
    publisher: str = "",
    title: str = "",
    profile: Optional[Dict[str, Any]] = None,
    explicit_unlock: bool = False,
) -> Tuple[bool, str]:
    """
    Implements Policy 27 / GOV-04 precedence: protects light novel frontmatter and
    interior illustrations across immune series from silent modification or lossy compression.
    """
    if explicit_unlock:
        return False, "Explicit user/CLI unlock enabled"

    override = get_book_override(file_path=file_path)
    if override.get("gov04_illustration_immune") is True:
        return True, f"GOV-04 immunity enforced by book_overrides.json ({override.get('notes', 'override')})"

    if profile is None:
        profile = resolve_book_profile(file_path=file_path, publisher=publisher)

    if profile.get("overrides", {}).get("GOV-04_illustration_immune"):
        return True, f"GOV-04 immunity enforced by profile {profile.get('profile_id')}"

    haystack = " ".join([(file_path or ""), (publisher or ""), (title or "")]).lower()
    if any(pub in haystack for pub in LIGHT_NOVEL_PUBLISHERS):
        return True, "GOV-04 Light Novel publisher artwork immunity"

    for kw in IMMUNE_SERIES_KEYWORDS:
        if kw in haystack:
            return True, f"GOV-04 immune series keyword matched: '{kw}'"

    return False, "Not in GOV-04 immune list"


def is_tier_b_cover_opted_in(
    title_or_path: str,
    profile: Optional[Dict[str, Any]] = None,
    explicit_opt_in: bool = False,
) -> bool:
    """Checks COV-1 Tier B opt-in: custom/AI/template covers require explicit per-title opt-in."""
    if explicit_opt_in:
        return True
    if not profile:
        return False
    low = (title_or_path or "").lower()
    for pat in profile.get("tier_b_opt_in_titles", []):
        if pat.lower() in low:
            return True
    return False


def create_originals_backup(
    epub_path: str,
    backup_root: Optional[str] = None,
    use_sibling_originals: bool = True,
) -> Tuple[str, str]:
    """
    Creates an immutable original backup copy in `<book>_originals/` (per COV-1 / ILL-1)
    or a specified backup directory, returning `(backup_path, sha256_before)`.
    """
    abs_src = os.path.abspath(epub_path)
    stem, ext = os.path.splitext(os.path.basename(abs_src))
    if backup_root:
        dest_dir = backup_root
    elif use_sibling_originals:
        dest_dir = os.path.join(os.path.dirname(abs_src), f"{stem}_originals")
    else:
        dest_dir = os.path.join(COLLECTION_ROOT, "__Backups__", "script_backups")

    os.makedirs(dest_dir, exist_ok=True)
    orig_bak = os.path.join(dest_dir, f"{stem}_original{ext}")
    if not os.path.exists(orig_bak):
        shutil.copy2(abs_src, orig_bak)
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        orig_bak = os.path.join(dest_dir, f"{stem}_{stamp}{ext}")
        shutil.copy2(abs_src, orig_bak)

    return orig_bak, compute_sha256_file(abs_src) or ""


def append_book_changelog(
    changelog_path: str,
    epub_path: str,
    action: str,
    details: Sequence[str],
    before_sha256: str = "",
    after_sha256: str = "",
    backup_path: str = "",
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    """Appends an immutable entry to a JSON per-book/batch changelog & rollback log."""
    os.makedirs(os.path.dirname(os.path.abspath(changelog_path)), exist_ok=True)
    entries: List[Dict[str, Any]] = []
    if os.path.isfile(changelog_path):
        try:
            with open(changelog_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, list):
                    entries = loaded
        except Exception:
            entries = []

    entries.append({
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "epub_path": os.path.abspath(epub_path),
        "action": action,
        "before_sha256": before_sha256,
        "after_sha256": after_sha256,
        "backup_path": backup_path,
        "details": list(details),
        "extra": extra or {},
    })
    atomic_write_json(changelog_path, entries, make_bak=False)


# ---------------------------------------------------------------------------
# 2. HASHING, ATOMIC I/O, PATH SAFETY & ZIP/OCF PACKAGING (STR-01)
# ---------------------------------------------------------------------------

def compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_readest_partial_md5_bytes(data: bytes) -> str:
    """
    Matches Readest's `partialMD5()` (`apps/readest-app/src/utils/md5.ts`) byte-for-byte
    so `book.coverHash` satisfies Rust `cover_thumbnail.rs` `is_md5()` (32 hex chars).
    """
    size = len(data)
    h = hashlib.md5()
    for i in range(-1, 11):
        shift = (2 * i) & 31
        start = min(size, (1024 << shift) & 0xFFFFFFFF)
        if start >= size:
            break
        end = min(start + 1024, size)
        h.update(data[start:end])
    return h.hexdigest()


def normalize_cover_png_bytes(cover_bytes: bytes) -> bytes:
    """Normalizes raw cover artwork bytes into the exact PNG payload saved as Readest `cover.png`."""
    with Image.open(io.BytesIO(cover_bytes)) as im:
        buf = io.BytesIO()
        im.convert("RGBA" if "A" in im.mode else "RGB").save(buf, format="PNG")
        return buf.getvalue()


def compute_sha256_file(file_path: str) -> Optional[str]:
    if not os.path.isfile(file_path):
        return None
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def fast_content_hash(file_path: str) -> str:
    """
    Computes a fast content signature combining file size, mtime_ns, and sampled SHA-1 chunks
    so Readest sync detects same-length internal EPUB edits immediately (Fix 1.8).
    """
    st = os.stat(file_path)
    size = st.st_size
    h = hashlib.sha1()
    h.update(str(size).encode("ascii"))
    with open(file_path, "rb") as f:
        if size <= 4 * 1024 * 1024:
            h.update(f.read())
        else:
            chunk = 65536
            h.update(f.read(chunk))
            f.seek(size // 2)
            h.update(f.read(chunk))
            f.seek(max(0, size - chunk))
            h.update(f.read(chunk))
    return f"{size}:{st.st_mtime_ns}:{h.hexdigest()[:16]}"


def atomic_write_bytes(target_path: str, data: bytes, create_backup: bool = False) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(target_path)), exist_ok=True)
    if create_backup and os.path.isfile(target_path):
        shutil.copy2(target_path, target_path + ".bak")
    tmp = f"{target_path}.tmp_{os.getpid()}"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, target_path)


def atomic_write_json(target_path: str, obj: Any, make_bak: bool = True) -> None:
    text = json.dumps(obj, indent=2, ensure_ascii=False)
    # Sanitize exotic Unicode line/paragraph separators (U+2028, U+2029) to prevent editor warnings
    if "\u2028" in text or "\u2029" in text:
        text = text.replace("\u2028", "\n").replace("\u2029", " ")
    payload = text.encode("utf-8")
    atomic_write_bytes(target_path, payload, create_backup=make_bak)


def check_windows_path_length(path: str, limit: int = MAX_SAFE_WIN_PATH) -> Optional[str]:
    """Returns a warning message if path approaches Windows MAX_PATH (260)."""
    norm = os.path.abspath(path)
    if len(norm) >= limit:
        return f"Path length {len(norm)} >= {limit} (Windows MAX_PATH 260 risk): {norm}"
    return None


def ensure_windows_thumbnail_provider_registration() -> bool:
    """Ensures Readest's readest_thumbnail.dll is registered as IThumbnailProvider in HKCU for all ebook formats."""
    if os.name != "nt":
        return False
    try:
        import winreg, ctypes
        clsid = "{A1B2C3D4-E5F6-7890-ABCD-EF1234567890}"
        tp_guid = "{e357fccd-a995-4576-b01f-234630154e96}"
        exts = [".epub", ".mobi", ".azw3", ".azw", ".fb2"]
        changed = False
        for ext in exts:
            path = rf"Software\Classes\{ext}\ShellEx\{tp_guid}"
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
                    val, _ = winreg.QueryValueEx(k, "")
                    if val != clsid:
                        raise ValueError("Mismatch")
            except Exception:
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as k:
                    winreg.SetValueEx(k, "", 0, winreg.REG_SZ, clsid)
                changed = True
        if changed:
            # Broadcast SHCNE_ASSOCCHANGED (0x08000000) to Windows Shell
            ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
        return True
    except Exception:
        return False


def find_opf_in_zip(zf: zipfile.ZipFile) -> Optional[str]:
    """Locates the primary OPF path from META-INF/container.xml with safe fallback."""
    names = zf.namelist()
    if "META-INF/container.xml" in names:
        try:
            tree = LET.fromstring(zf.read("META-INF/container.xml"))
            rf = tree.find(".//{*}rootfile")
            if rf is not None and rf.attrib.get("full-path"):
                candidate = rf.attrib["full-path"].replace("\\", "/")
                if candidate in names:
                    return candidate
        except Exception:
            pass
    return next((n for n in names if n.lower().endswith(".opf")), None)


def repack_epub_bytes(file_map: Dict[str, bytes]) -> bytes:
    """
    Repacks a map of archive paths -> bytes into a valid EPUB container:
    byte-0 uncompressed `mimetype` (`ZIP_STORED`), `META-INF/container.xml` next,
    and all remaining files `ZIP_DEFLATED`. Verifies CRC with `testzip()`.
    """
    work_map = dict(file_map)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zout:
        mimetype_data = work_map.pop("mimetype", b"application/epub+zip")
        clean_mimetype = b"application/epub+zip" if not mimetype_data else (mimetype_data.strip() if isinstance(mimetype_data, bytes) else mimetype_data.encode("ascii").strip())
        zout.writestr("mimetype", clean_mimetype, compress_type=zipfile.ZIP_STORED)

        if "META-INF/container.xml" in work_map:
            zout.writestr("META-INF/container.xml", work_map.pop("META-INF/container.xml"), compress_type=zipfile.ZIP_DEFLATED)

        for name in sorted(work_map.keys()):
            if name.endswith("/"):
                continue
            zout.writestr(name, work_map[name], compress_type=zipfile.ZIP_DEFLATED)

    raw = out.getvalue()
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zver:
        bad = zver.testzip()
        if bad is not None:
            raise zipfile.BadZipFile(f"EPUB ZIP CRC failure on member: {bad}")
    return raw


def write_validated_epub(epub_path: str, file_map: Dict[str, bytes]) -> str:
    """Repacks and atomically commits an EPUB archive, returning its new SHA-256."""
    raw = repack_epub_bytes(file_map)
    atomic_write_bytes(epub_path, raw, create_backup=False)
    return compute_sha256_bytes(raw)


# ---------------------------------------------------------------------------
# 3. LXML NAMESPACE-PRESERVING XML/OPF & METADATA ENGINE (STR-02, GOV-05)
# ---------------------------------------------------------------------------

_XML_SAFE_ENTITIES = {"amp", "lt", "gt", "apos", "quot"}


def expand_html_named_entities(xml_text: str) -> str:
    """
    Replaces undefined HTML named entities (e.g. &nbsp;, &mdash;) with numeric XML
    entities (&#160;) so strict XML parsers never fail (Fix 1.6).
    """
    def _repl(match: re.Match) -> str:
        name = match.group(1)
        if name in _XML_SAFE_ENTITIES:
            return match.group(0)
        cp = name2codepoint.get(name)
        if cp is not None:
            return f"&#{cp};"
        return match.group(0)

    return re.sub(r"&([a-zA-Z][a-zA-Z0-9]+);", _repl, xml_text)


def parse_xml_bytes(raw_bytes: bytes, recover: bool = False) -> LET._Element:
    """Parses XML/OPF/NCX cleanly with `lxml`, expanding undefined HTML entities safely."""
    text = raw_bytes.decode("utf-8", errors="replace")
    if text.startswith("\ufeff"):
        text = text.lstrip("\ufeff")
    text = expand_html_named_entities(text)
    parser = LET.XMLParser(resolve_entities=False, huge_tree=False, recover=recover, remove_blank_text=False)
    return LET.fromstring(text.encode("utf-8"), parser=parser)


def serialize_xml_bytes(root: LET._Element, xml_declaration: bool = True, encoding: str = "utf-8") -> bytes:
    """Serializes an `lxml` element tree preserving original prefixes and namespaces (never ns0:)."""
    target = root
    if isinstance(getattr(root, "tag", None), str) and _xml_localname(root) == "package":
        has_ns0 = any("ns0" in (el.nsmap or {}) for el in root.iter() if isinstance(el.tag, str))
        missing_opf_default = (root.nsmap or {}).get(None) != OPF_NS
        has_unprefixed_meta = any(
            isinstance(el.tag, str) and LET.QName(el).namespace is None and _xml_localname(el) in _OPF_STRUCTURAL_LOCALNAMES
            for el in root.iter()
        )
        if has_ns0 or missing_opf_default or has_unprefixed_meta:
            target = ensure_opf_namespaces(root)
    return LET.tostring(target, xml_declaration=xml_declaration, encoding=encoding, pretty_print=False)


_OPF_STRUCTURAL_LOCALNAMES = frozenset({
    "package", "metadata", "manifest", "spine", "guide", "meta", "link",
    "item", "itemref", "reference", "bindings", "mediaType", "collection",
    "tours", "tour", "site",
})

_AUTO_NS_PREFIX_RE = re.compile(r"^ns\d+$")
_WELL_KNOWN_NS_PREFIXES: Dict[str, str] = {
    OPF_NS: "opf",
    DC_NS: "dc",
    DCTERMS_NS: "dcterms",
    "http://www.w3.org/2001/XMLSchema-instance": "xsi",
    "http://www.w3.org/1999/xlink": "xlink",
    "http://www.w3.org/2000/svg": "svg",
    EPUB_NS: "epub",
    "http://calibre-ebook.com/x-calibre-metadata": "calibre",
}


def ensure_opf_namespaces(root: LET._Element) -> LET._Element:
    """
    Rebuilds an OPF `<package>` element tree with clean, canonical namespaces
    (`xmlns`, `xmlns:opf`, `xmlns:dc`, `xmlns:dcterms`), stripping `ns0:`/`ns1:` prefixes
    and promoting un-namespaced OPF elements (`<meta>` inside `<opf:metadata>`) into
    `OPF_NS`. Returns the clean normalized root element. (Fix 1.6)
    """
    clean_nsmap: Dict[Optional[str], str] = {
        None: OPF_NS,
        "opf": OPF_NS,
        "dc": DC_NS,
        "dcterms": DCTERMS_NS,
    }
    uri_to_prefix: Dict[str, str] = {
        OPF_NS: "opf",
        DC_NS: "dc",
        DCTERMS_NS: "dcterms",
    }

    # Collect valid existing non-auto prefixes first, then ensure every foreign URI gets a named prefix
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        for prefix, uri in (el.nsmap or {}).items():
            if not uri or prefix in (None, "xml", "opf", "dc", "dcterms") or (prefix and _AUTO_NS_PREFIX_RE.match(prefix)):
                continue
            if uri in (OPF_NS, DC_NS, DCTERMS_NS):
                continue
            if prefix not in clean_nsmap and uri not in uri_to_prefix:
                clean_nsmap[prefix] = uri
                uri_to_prefix[uri] = prefix

    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        tags_and_attrs = [el.tag] + list(el.attrib.keys())
        for qn in tags_and_attrs:
            if not isinstance(qn, str) or not qn.startswith("{"):
                continue
            q = LET.QName(qn)
            uri = q.namespace
            if not uri or uri in (OPF_NS, DC_NS, DCTERMS_NS, XML_NS) or uri in uri_to_prefix:
                continue
            pref = _WELL_KNOWN_NS_PREFIXES.get(uri)
            if not pref or pref in clean_nsmap:
                idx = 1
                base = pref or "ext"
                pref = base
                while pref in clean_nsmap:
                    idx += 1
                    pref = f"{base}{idx}"
            clean_nsmap[pref] = uri
            uri_to_prefix[uri] = pref

    def _norm_tag(raw_tag: str) -> str:
        q = LET.QName(raw_tag)
        if q.namespace == OPF_NS or (q.namespace is None and q.localname in _OPF_STRUCTURAL_LOCALNAMES):
            return f"{{{OPF_NS}}}{q.localname}"
        return raw_tag

    def _clone_node(src: LET._Element, parent_new: Optional[LET._Element] = None) -> LET._Element:
        new_tag = _norm_tag(src.tag)
        new_attrib = dict(src.attrib)
        if parent_new is None:
            node = LET.Element(new_tag, attrib=new_attrib, nsmap=clean_nsmap)
        else:
            node = LET.SubElement(parent_new, new_tag, attrib=new_attrib)
        node.text = src.text
        node.tail = src.tail
        for child in src:
            if not isinstance(child.tag, str):
                node.append(copy.deepcopy(child))
            else:
                _clone_node(child, node)
        return node

    new_root = _clone_node(root, None)
    # Keep legacy callers working cleanly when root itself isn't reassigned if no ns0 exists,
    # while callers capturing return value receive `new_root` with canonical nsmap.
    return new_root


def upgrade_opf_legacy_attributes_to_epub3(root: LET._Element) -> int:
    """
    Converts legacy EPUB 2 `opf:role`, `opf:file-as`, `opf:scheme`, and `opf:event`
    attributes on Dublin Core elements into EPUB 3 `<meta refines="#id">` nodes instead
    of deleting author sort keys and relator roles (Fix 1.6). Returns count converted.
    """
    version = root.attrib.get("version", "")
    if not version.startswith("3"):
        return 0

    meta_el = root.find(f"{{{OPF_NS}}}metadata")
    if meta_el is None:
        meta_el = root.find("{*}metadata")
    if meta_el is None:
        return 0

    converted = 0
    existing_ids = {el.attrib.get("id") for el in root.iter() if el.attrib.get("id")}
    counter = 1

    def _alloc_id(prefix: str) -> str:
        nonlocal counter
        while f"{prefix}{counter}" in existing_ids:
            counter += 1
        new_id = f"{prefix}{counter}"
        existing_ids.add(new_id)
        return new_id

    dc_elements = list(meta_el)
    for el in dc_elements:
        if not isinstance(el.tag, str):
            continue
        local = LET.QName(el).localname
        ns = LET.QName(el).namespace
        if ns != DC_NS:
            continue

        role_val = el.attrib.pop(f"{{{OPF_NS}}}role", None)
        file_as_val = el.attrib.pop(f"{{{OPF_NS}}}file-as", None)
        scheme_val = el.attrib.pop(f"{{{OPF_NS}}}scheme", None)
        event_val = el.attrib.pop(f"{{{OPF_NS}}}event", None)

        if not any((role_val, file_as_val, scheme_val, event_val)):
            continue

        target_id = el.attrib.get("id")
        if not target_id:
            target_id = _alloc_id(f"{local}_")
            el.attrib["id"] = target_id

        if role_val:
            m = LET.SubElement(meta_el, f"{{{OPF_NS}}}meta", {"refines": f"#{target_id}", "property": "role", "scheme": "marc:relators"})
            m.text = role_val
            converted += 1
        if file_as_val:
            m = LET.SubElement(meta_el, f"{{{OPF_NS}}}meta", {"refines": f"#{target_id}", "property": "file-as"})
            m.text = file_as_val
            converted += 1
        if scheme_val and local == "identifier":
            m = LET.SubElement(meta_el, f"{{{OPF_NS}}}meta", {"refines": f"#{target_id}", "property": "identifier-type"})
            m.text = scheme_val
            converted += 1
        if event_val and local == "date":
            # EPUB 3 uses dc:date for publication; strip legacy opf:event safely
            converted += 1

    return converted


def get_primary_identifier(root: LET._Element) -> Optional[str]:
    """Reads the package primary <dc:identifier> text without altering it."""
    uid_id = root.attrib.get("unique-identifier")
    meta = root.find("{*}metadata")
    if meta is None:
        return None
    if uid_id:
        for el in meta.findall(f"{{{DC_NS}}}identifier"):
            if el.attrib.get("id") == uid_id and el.text and el.text.strip():
                return el.text.strip()
    first = meta.find(f"{{{DC_NS}}}identifier")
    return first.text.strip() if first is not None and first.text else None


def get_primary_author(root: LET._Element) -> str:
    """Returns primary author dc:creator, preferring role='aut' or display-seq='1' over illustrators/translators."""
    dc_ns = f"{{{DC_NS}}}"
    creators = [c for c in root.findall(f".//{dc_ns}creator") if (c.text or "").strip()]
    if not creators:
        return "Unknown Author"
    if len(creators) == 1:
        return (creators[0].text or "").strip()

    roles_by_id: Dict[str, str] = {}
    seq_by_id: Dict[str, int] = {}
    for m in root.findall(".//{*}meta"):
        ref = (m.attrib.get("refines") or "").lstrip("#")
        prop = (m.attrib.get("property") or "").lower()
        val = (m.text or "").strip().lower()
        if not ref or not val:
            continue
        if prop == "role":
            roles_by_id[ref] = val
        elif prop == "display-seq":
            try:
                seq_by_id[ref] = int(val)
            except ValueError:
                pass

    def _score(idx_el: Tuple[int, LET._Element]) -> Tuple[int, int, int]:
        idx, el = idx_el
        cid = el.attrib.get("id", "")
        role = roles_by_id.get(cid, "") or (el.attrib.get(f"{{{OPF_NS}}}role") or "").lower()
        role_rank = 0 if role == "aut" else (2 if role in ("ill", "trl", "edt", "nrt", "pht") else 1)
        seq_rank = seq_by_id.get(cid, 999)
        return (role_rank, seq_rank, idx)

    best = min(enumerate(creators), key=_score)[1]
    return (best.text or "").strip()


def preserve_primary_identifier(root: LET._Element, original_identifier: Optional[str]) -> None:
    """Restores the original primary dc:identifier if missing/emptied during metadata edits (GOV-05)."""
    if not original_identifier:
        return
    current = get_primary_identifier(root)
    if current:
        return
    meta = root.find("{*}metadata")
    if meta is None:
        return
    uid_id = root.attrib.get("unique-identifier") or "bookid"
    if not root.attrib.get("unique-identifier"):
        root.attrib["unique-identifier"] = uid_id
    ident = LET.SubElement(meta, f"{{{DC_NS}}}identifier", {"id": uid_id})
    ident.text = original_identifier


def get_cleaner_policies_stamp(root: LET._Element) -> List[str]:
    meta = root.find("{*}metadata")
    if meta is None:
        return []
    for el in meta.findall("{*}meta"):
        if el.attrib.get("name") == CLEANER_META_NAME:
            content = el.attrib.get("content", "")
            return [p.strip() for p in content.split(",") if p.strip()]
    return []


def stamp_cleaner_policy(root: LET._Element, *policy_ids: str) -> None:
    """Records applied idempotent policy markers inside OPF `<meta name="cleaner:policies">`."""
    meta = root.find("{*}metadata")
    if meta is None:
        return
    existing = set(get_cleaner_policies_stamp(root))
    existing.update(p.strip() for p in policy_ids if p.strip())
    joined = ",".join(sorted(existing))

    for el in meta.findall("{*}meta"):
        if el.attrib.get("name") == CLEANER_META_NAME:
            el.attrib["content"] = joined
            return

    ns = LET.QName(root).namespace or OPF_NS
    m = LET.SubElement(meta, f"{{{ns}}}meta", {"name": CLEANER_META_NAME, "content": joined})
    m.tail = "\n  "


def run_epubcheck(epub_path: str, jar_path: Optional[str] = None, timeout: int = 45) -> Dict[str, Any]:
    """Executes W3C EPUBCheck 5.4.0 as external source of truth (Fix 1.14)."""
    jar = jar_path or (BUNDLED_EPUBCHECK_JAR if os.path.isfile(BUNDLED_EPUBCHECK_JAR) else None)
    if not jar:
        return {"available": False, "passed": False, "fatals": 0, "errors": 1, "warnings": 0, "messages": ["epubcheck.jar missing"]}

    proc = subprocess.run(
        ["java", "-jar", jar, epub_path],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        timeout=timeout,
    )
    out = proc.stdout + "\n" + proc.stderr
    m_f = re.search(r"(\d+)\s+fatals?(?:\s+error)?\b", out, re.I)
    m_e = re.search(r"(\d+)\s+errors?\b", out, re.I)
    m_w = re.search(r"(\d+)\s+warnings?\b", out, re.I)
    fatals = int(m_f.group(1)) if m_f else (1 if "fatal(" in out.lower() or "fatal:" in out.lower() else 0)
    errors = int(m_e.group(1)) if m_e else (1 if "error(" in out.lower() or "error:" in out.lower() else 0)
    warnings = int(m_w.group(1)) if m_w else 0
    return {
        "ran": True,
        "available": True,
        "passed": (fatals == 0 and errors == 0 and proc.returncode == 0),
        "fatals": fatals,
        "errors": errors,
        "warnings": warnings,
        "messages": [ln.strip() for ln in out.splitlines() if any(k in ln.lower() for k in ("error(", "error:", "fatal(", "fatal:"))][:10],
        "raw_output": out.strip(),
    }


_RE_XML_TAG_NONCOMMENT = re.compile(r"<(?!!--|!\[|\?)[A-Za-z_:][^<>]*>")
_RE_CURLY_ATTR = re.compile(r'(\b[A-Za-z_:][A-Za-z0-9_.:-]*\s*=\s*)[“”]([^“”<>]*?)[“”]')
_EXTERNAL_SCHEMES = ("http://", "https://", "mailto:", "tel:", "data:", "javascript:", "ftp://")


def _xml_localname(el: Any) -> str:
    tag = getattr(el, "tag", None)
    if not isinstance(tag, str):
        return ""
    return LET.QName(tag).localname if "{" in tag else tag


def sanitize_curly_xml_attr_quotes(xml_text: str) -> Tuple[str, int]:
    """Replaces typographic curly quotes used as XML attribute delimiters inside tags."""
    count = 0

    def _fix_tag(match: re.Match[str]) -> str:
        nonlocal count
        fixed, n = _RE_CURLY_ATTR.subn(r'\1"\2"', match.group(0))
        count += n
        return fixed

    return _RE_XML_TAG_NONCOMMENT.sub(_fix_tag, xml_text), count


def _resolve_archive_href(base_doc_rel: str, href: str) -> Tuple[str, str]:
    """
    Resolves a local archive `href` relative to `base_doc_rel`, returning
    `(resolved_archive_path, fragment)`. Returns `("", fragment)` for external/kindle URIs.
    """
    raw = (href or "").strip()
    if not raw:
        return "", ""
    low = raw.lower()
    if low.startswith(_EXTERNAL_SCHEMES) or low.startswith("kindle:"):
        return "", ""
    path_part, _, frag = raw.partition("#")
    base_norm = base_doc_rel.replace("\\", "/").lstrip("./")
    if not path_part:
        return base_norm, urllib.parse.unquote(frag)
    unquoted = urllib.parse.unquote(path_part).replace("\\", "/")
    base_dir = posixpath.dirname(base_norm)
    joined = posixpath.join(base_dir, unquoted) if base_dir else unquoted
    resolved = posixpath.normpath(joined).lstrip("./")
    if resolved in ("", ".") or resolved.startswith("../"):
        return "", urllib.parse.unquote(frag)
    return resolved, urllib.parse.unquote(frag)


def collect_xhtml_fragment_ids(file_map: Dict[str, bytes]) -> Dict[str, set]:
    """Collects valid fragment IDs (`id`, `xml:id`, and legacy `<a name>`) per XHTML archive path."""
    id_map: Dict[str, set] = {}
    xml_id_attr = "{http://www.w3.org/XML/1998/namespace}id"
    for rel, raw in file_map.items():
        if not rel.lower().endswith((".xhtml", ".html", ".htm")):
            continue
        ids: set = set()
        try:
            text, _ = sanitize_curly_xml_attr_quotes(raw.decode("utf-8", errors="replace").lstrip("\ufeff"))
            root = parse_xml_bytes(text.encode("utf-8"), recover=True)
            for el in root.iter():
                for key in ("id", xml_id_attr):
                    val = (el.attrib.get(key) or "").strip()
                    if val:
                        ids.add(val)
                if _xml_localname(el).lower() == "a":
                    nm = (el.attrib.get("name") or "").strip()
                    if nm:
                        ids.add(nm)
        except Exception:
            pass
        id_map[rel.replace("\\", "/").lstrip("./")] = ids
    return id_map


def _remove_xml_element_preserve_tail(el: Any) -> None:
    parent = el.getparent()
    if parent is None:
        return
    idx = list(parent).index(el)
    if el.tail:
        if idx > 0:
            prev = parent[idx - 1]
            prev.tail = (prev.tail or "") + el.tail
        else:
            parent.text = (parent.text or "") + el.tail
    parent.remove(el)


def _unwrap_xml_element(el: Any) -> None:
    parent = el.getparent()
    if parent is None:
        return
    orig_idx = list(parent).index(el)
    if el.text:
        if orig_idx > 0:
            prev = parent[orig_idx - 1]
            prev.tail = (prev.tail or "") + el.text
        else:
            parent.text = (parent.text or "") + el.text
    children = list(el)
    insert_at = orig_idx
    for child in children:
        el.remove(child)
        parent.insert(insert_at, child)
        insert_at += 1
    if el.tail:
        if children:
            last = children[-1]
            last.tail = (last.tail or "") + el.tail
        elif orig_idx > 0:
            prev = parent[orig_idx - 1]
            prev.tail = (prev.tail or "") + el.tail
        else:
            parent.text = (parent.text or "") + el.tail
    parent.remove(el)


_NCNAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9._-]*$")


def _to_valid_ncname(raw_id: str, used: set) -> str:
    """Normalizes an XML id into a unique, strictly valid ASCII NCName."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (raw_id or "").strip())
    if not cleaned or not re.match(r"^[A-Za-z_]", cleaned):
        cleaned = f"x{cleaned}" if cleaned else "x_id"
    candidate = cleaned
    n = 1
    while candidate in used:
        n += 1
        candidate = f"{cleaned}_{n}"
    used.add(candidate)
    return candidate


def prepare_opf_part21(
    opf_root: LET._Element,
    file_map: Dict[str, bytes],
    opf_rel: str,
) -> Dict[str, Any]:
    """
    Part 21 Stage 1 OPF harmonization:
    - Sanitizes invalid XML NCName IDs in metadata/manifest/spine/refines.
    - Upgrades EPUB 2.0 -> 3.0 when a manifest item carries `properties="nav"` or `page-progression-direction`.
    - Upgrades legacy `opf:*` attrs to EPUB 3 `<meta refines>` and ensures `dcterms:modified` + `<dc:language>`.
    - Deletes empty optional `<dc:*>` metadata tags, `<spine page-map>`, and obsolete `<tours>` elements.
    - Prunes orphaned `<itemref>` spine items and fixes dead/image `<guide>` references.
    Returns summary dict (`changes`, `is_epub3`, `nav_rels`, `ncx_rels`, `primary_uid`, `spine_arcs`, `spine_order`).
    """
    changes: List[str] = []
    valid_archive = {k.replace("\\", "/").lstrip("./") for k in file_map.keys()}
    orig_uid = get_primary_identifier(opf_root)
    unique_id_attr = (opf_root.attrib.get("unique-identifier") or "").strip()

    nav_rels: set = set()
    ncx_rels: set = set()
    manifest_arc: Dict[str, str] = {}
    manifest_mtype: Dict[str, str] = {}

    metadata = opf_root.find(f"{{{OPF_NS}}}metadata")
    if metadata is None:
        metadata = opf_root.find("{*}metadata")
    manifest = opf_root.find(f"{{{OPF_NS}}}manifest")
    if manifest is None:
        manifest = opf_root.find("{*}manifest")
    spine = opf_root.find(f"{{{OPF_NS}}}spine")
    if spine is None:
        spine = opf_root.find("{*}spine")

    if manifest is not None:
        for item in list(manifest):
            if _xml_localname(item) != "item":
                continue
            item_id = (item.attrib.get("id") or "").strip()
            href = item.attrib.get("href") or ""
            arc_path, _ = _resolve_archive_href(opf_rel, href)
            props = (item.attrib.get("properties") or "").split()
            mtype = (item.attrib.get("media-type") or "").strip().lower()
            if item_id and arc_path:
                manifest_arc[item_id] = arc_path
                manifest_mtype[item_id] = mtype
            if "nav" in props and arc_path:
                nav_rels.add(arc_path)
            if mtype == "application/x-dtbncx+xml" and arc_path:
                ncx_rels.add(arc_path)

    pkg_ver = (opf_root.attrib.get("version") or "").strip()
    has_ppd = spine is not None and bool((spine.attrib.get("page-progression-direction") or "").strip())
    if pkg_ver not in ("2.0", "3.0", "3.1", "3.2", "3.3") or ((nav_rels or has_ppd) and pkg_ver in ("", "2.0", "2.1")):
        opf_root.attrib["version"] = "3.0"
        reason = "unsupported version" if pkg_ver not in ("", "2.0", "2.1", "3.0", "3.1", "3.2", "3.3") else ("properties='nav'" if nav_rels else "page-progression-direction")
        changes.append(f"Upgraded OPF <package version='{pkg_ver or 'unset'}'> -> '3.0' ({reason})")

    is_epub3 = (opf_root.attrib.get("version") or "").strip().startswith("3")
    opf_root = ensure_opf_namespaces(opf_root)
    refines_added = upgrade_opf_legacy_attributes_to_epub3(opf_root)
    if refines_added:
        changes.append(f"Upgraded {refines_added} legacy opf:* attr(s) to EPUB 3 <meta refines>")
    preserve_primary_identifier(opf_root, orig_uid)
    primary_uid = get_primary_identifier(opf_root) or orig_uid

    # Re-bind metadata/manifest/spine after namespace normalization in case child nodes were cloned
    metadata = opf_root.find(f"{{{OPF_NS}}}metadata")
    if metadata is None:
        metadata = opf_root.find("{*}metadata")
    manifest = opf_root.find(f"{{{OPF_NS}}}manifest")
    if manifest is None:
        manifest = opf_root.find("{*}manifest")
    spine = opf_root.find(f"{{{OPF_NS}}}spine")
    if spine is None:
        spine = opf_root.find("{*}spine")
    unique_id_attr = (opf_root.attrib.get("unique-identifier") or "").strip()

    # Sanitize invalid XML NCName id attributes & deduplicate duplicate XML IDs safely across OPF
    used_ids: set = set()
    id_remap: Dict[str, str] = {}
    dup_renamed = 0
    for container in (metadata, manifest, spine):
        if container is None:
            continue
        for el in list(container):
            eid = (el.attrib.get("id") or "").strip()
            if not eid:
                continue
            if _NCNAME_RE.match(eid):
                if eid not in used_ids:
                    used_ids.add(eid)
                else:
                    # First owner keeps `eid`; assign duplicate a fresh ID without breaking primary references
                    el.attrib["id"] = _to_valid_ncname(eid, used_ids)
                    dup_renamed += 1
            else:
                new_id = _to_valid_ncname(eid, used_ids)
                el.attrib["id"] = new_id
                if eid not in id_remap:
                    id_remap[eid] = new_id
    if dup_renamed:
        changes.append(f"Deduplicated {dup_renamed} duplicate XML id(s) in OPF")
    if id_remap:
        changes.append(f"Sanitized {len(id_remap)} invalid XML NCName id(s) in OPF")
        if unique_id_attr in id_remap:
            opf_root.attrib["unique-identifier"] = id_remap[unique_id_attr]
            unique_id_attr = id_remap[unique_id_attr]
        if metadata is not None:
            for m in list(metadata):
                if _xml_localname(m) == "meta":
                    if (m.attrib.get("name") or "").strip().lower() == "cover":
                        c_id = (m.attrib.get("content") or "").strip()
                        if c_id in id_remap:
                            m.attrib["content"] = id_remap[c_id]
                    ref = (m.attrib.get("refines") or "").strip()
                    if ref.startswith("#") and ref[1:] in id_remap:
                        m.attrib["refines"] = f"#{id_remap[ref[1:]]}"
        if spine is not None:
            toc_ref = (spine.attrib.get("toc") or "").strip()
            if toc_ref in id_remap:
                spine.attrib["toc"] = id_remap[toc_ref]
            for ir in list(spine):
                if _xml_localname(ir) == "itemref":
                    idr = (ir.attrib.get("idref") or "").strip()
                    if idr in id_remap:
                        ir.attrib["idref"] = id_remap[idr]

    manifest_arc = {}
    manifest_mtype = {}
    nav_rels = set()
    ncx_rels = set()
    if manifest is not None:
        # Deduplicate multiple manifest items pointing to the exact same archive resource (OPF-074)
        by_arc: Dict[str, List[LET._Element]] = {}
        for item in list(manifest):
            if _xml_localname(item) != "item":
                continue
            arc_path, _ = _resolve_archive_href(opf_rel, item.attrib.get("href") or "")
            if arc_path:
                by_arc.setdefault(arc_path, []).append(item)
        dup_item_remap: Dict[str, str] = {}
        removed_dup_items = 0
        for arc_path, grp in by_arc.items():
            if len(grp) <= 1:
                continue
            def _item_rank(el):
                props = set((el.attrib.get("properties") or "").split())
                return (
                    1 if ("cover-image" in props or "nav" in props) else 0,
                    len(props),
                )
            keep = max(grp, key=_item_rank)
            keep_id = (keep.attrib.get("id") or "").strip()
            merged_props: List[str] = []
            for g in grp:
                for p in (g.attrib.get("properties") or "").split():
                    if p not in merged_props:
                        merged_props.append(p)
            if merged_props:
                keep.attrib["properties"] = " ".join(merged_props)
            for g in grp:
                if g is keep:
                    continue
                gid = (g.attrib.get("id") or "").strip()
                if gid and keep_id:
                    dup_item_remap[gid] = keep_id
                manifest.remove(g)
                removed_dup_items += 1
        if removed_dup_items:
            changes.append(f"Deduplicated {removed_dup_items} duplicate manifest resource item(s) (OPF-074)")
            if dup_item_remap:
                if metadata is not None:
                    for m in list(metadata):
                        if _xml_localname(m) == "meta" and (m.attrib.get("name") or "").strip().lower() == "cover":
                            c_id = (m.attrib.get("content") or "").strip()
                            if c_id in dup_item_remap:
                                m.attrib["content"] = dup_item_remap[c_id]
                if spine is not None:
                    t_id = (spine.attrib.get("toc") or "").strip()
                    if t_id in dup_item_remap:
                        spine.attrib["toc"] = dup_item_remap[t_id]
                    for ir in list(spine):
                        if _xml_localname(ir) == "itemref":
                            idr = (ir.attrib.get("idref") or "").strip()
                            if idr in dup_item_remap:
                                ir.attrib["idref"] = dup_item_remap[idr]

        for item in list(manifest):
            if _xml_localname(item) != "item":
                continue
            item_id = (item.attrib.get("id") or "").strip()
            href = item.attrib.get("href") or ""
            arc_path, _ = _resolve_archive_href(opf_rel, href)
            props = (item.attrib.get("properties") or "").split()
            mtype = (item.attrib.get("media-type") or "").strip().lower()
            if item_id and arc_path:
                manifest_arc[item_id] = arc_path
                manifest_mtype[item_id] = mtype
            if "nav" in props and arc_path:
                nav_rels.add(arc_path)
            if mtype == "application/x-dtbncx+xml" and arc_path:
                ncx_rels.add(arc_path)

    if metadata is not None:
        removed_dc = 0
        has_lang = False
        for child in list(metadata):
            if not isinstance(child.tag, str) or not child.tag.startswith(f"{{{DC_NS}}}"):
                continue
            lname = _xml_localname(child)
            is_primary_id = (lname == "identifier" and unique_id_attr and child.attrib.get("id") == unique_id_attr)
            if lname == "language" and (child.text or "").strip():
                has_lang = True
            if is_primary_id or lname in ("title", "language"):
                continue
            if (child.text or "").strip() == "" and len(child) == 0:
                metadata.remove(child)
                removed_dc += 1
        if removed_dc:
            changes.append(f"Removed {removed_dc} empty <dc:*> metadata tag(s)")
        if not has_lang:
            lang_el = LET.SubElement(metadata, f"{{{DC_NS}}}language")
            lang_el.text = "en"
            changes.append("Added missing <dc:language>en</dc:language>")

        # Prune orphaned <meta refines="#id"> and <link refines="#id"> whose target id does not exist anywhere in OPF
        orphan_refines_removed = 0
        while True:
            valid_opf_ids = {
                (el.attrib.get("id") or "").strip()
                for el in opf_root.iter()
                if isinstance(el.tag, str) and (el.attrib.get("id") or "").strip()
            }
            removed_pass = 0
            for m in list(metadata):
                if _xml_localname(m) not in ("meta", "link"):
                    continue
                ref = (m.attrib.get("refines") or "").strip()
                if ref.startswith("#") and ref[1:] not in valid_opf_ids:
                    metadata.remove(m)
                    removed_pass += 1
                    orphan_refines_removed += 1
            if not removed_pass:
                break
        if orphan_refines_removed:
            changes.append(f"Pruned {orphan_refines_removed} orphaned refines='#...' element(s)")

        # Ensure unique-identifier resolves to a real <dc:identifier id="..."> element (OPF-030)
        dc_id_els = [
            el for el in list(metadata)
            if isinstance(el.tag, str) and el.tag == f"{{{DC_NS}}}identifier"
        ]
        if dc_id_els:
            id_set = {(el.attrib.get("id") or "").strip() for el in dc_id_els if (el.attrib.get("id") or "").strip()}
            if not unique_id_attr or unique_id_attr not in id_set:
                target_el = next((el for el in dc_id_els if (el.attrib.get("id") or "").strip()), dc_id_els[0])
                resolved_id = (target_el.attrib.get("id") or "").strip() or (unique_id_attr or "BookId")
                if not target_el.attrib.get("id"):
                    target_el.attrib["id"] = resolved_id
                opf_root.attrib["unique-identifier"] = resolved_id
                unique_id_attr = resolved_id
                changes.append(f"Aligned OPF unique-identifier -> '{resolved_id}'")

        if is_epub3:
            # EPUB 3 allows at most one <dc:date> inside <metadata> (RSC-005)
            date_els = [
                el for el in list(metadata)
                if isinstance(el.tag, str) and el.tag == f"{{{DC_NS}}}date"
            ]
            if len(date_els) > 1:
                keep_date = next(
                    (el for el in date_els if (el.text or "").strip() and f"{{{OPF_NS}}}event" not in el.attrib),
                    date_els[0],
                )
                pruned_dates = 0
                for d_el in date_els:
                    if d_el is not keep_date:
                        metadata.remove(d_el)
                        pruned_dates += 1
                if pruned_dates:
                    changes.append(f"Pruned {pruned_dates} extra <dc:date> element(s) for EPUB 3 compliance")

            now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            mod_nodes = [
                m for m in list(metadata)
                if _xml_localname(m) == "meta" and (m.attrib.get("property") or "").strip() == "dcterms:modified"
            ]
            valid_ts = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
            if len(mod_nodes) == 1 and valid_ts.match((mod_nodes[0].text or "").strip()) and not mod_nodes[0].attrib.get("refines"):
                pass
            else:
                for m in mod_nodes:
                    metadata.remove(m)
                mod_el = LET.SubElement(metadata, f"{{{OPF_NS}}}meta")
                mod_el.attrib["property"] = "dcterms:modified"
                mod_el.text = now_utc
                changes.append(f"Set EPUB 3 dcterms:modified -> {now_utc}")

    for child in list(opf_root):
        if _xml_localname(child) == "tours":
            opf_root.remove(child)
            changes.append("Removed obsolete EPUB 2 <tours> element")

    spine_arcs: set = set()
    spine_order: List[str] = []
    if spine is not None:
        if "page-map" in spine.attrib:
            spine.attrib.pop("page-map", None)
            changes.append("Stripped non-standard spine page-map attribute")
        toc_id = (spine.attrib.get("toc") or "").strip()
        if toc_id and toc_id in manifest_arc:
            ncx_rels.add(manifest_arc[toc_id])
        all_itemrefs = [ir for ir in list(spine) if _xml_localname(ir) == "itemref"]
        dead_itemrefs = [
            ir for ir in all_itemrefs
            if (ir.attrib.get("idref") or "").strip() not in manifest_arc
            or manifest_arc[(ir.attrib.get("idref") or "").strip()] not in valid_archive
        ]
        if dead_itemrefs and len(dead_itemrefs) < len(all_itemrefs):
            for ir in dead_itemrefs:
                spine.remove(ir)
            changes.append(f"Pruned {len(dead_itemrefs)} orphaned <itemref> spine entry(ies)")
        for ir in list(spine):
            if _xml_localname(ir) != "itemref":
                continue
            idr = (ir.attrib.get("idref") or "").strip()
            arc = manifest_arc.get(idr)
            if arc and arc in valid_archive:
                spine_arcs.add(arc)
                spine_order.append(arc)

    guide = opf_root.find(f"{{{OPF_NS}}}guide")
    if guide is None:
        guide = opf_root.find("{*}guide")
    if guide is not None:
        removed_refs = 0
        opf_dir = posixpath.dirname(opf_rel)
        manifest_arc_set = set(manifest_arc.values())
        nav_html = sorted(nav_rels)[0] if nav_rels else None
        cover_html = next(
            (p for p in spine_order if "cover" in posixpath.basename(p).lower()),
            spine_order[0] if spine_order else None,
        )
        for ref in list(guide):
            if _xml_localname(ref) != "reference":
                continue
            ref_arc, _ = _resolve_archive_href(opf_rel, ref.attrib.get("href") or "")
            ref_type = (ref.attrib.get("type") or "").strip().lower()
            if not ref_arc or ref_arc not in valid_archive or ref_arc not in manifest_arc_set:
                if ref_type == "cover" and cover_html and cover_html in manifest_arc_set:
                    new_href = posixpath.relpath(cover_html, opf_dir) if opf_dir else cover_html
                    ref.attrib["href"] = new_href
                    changes.append(f"Fixed unmanifested <guide> cover reference -> {new_href}")
                else:
                    guide.remove(ref)
                    removed_refs += 1
            elif ref_arc.lower().endswith((".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ncx", ".xml")):
                if ref_type == "cover" and cover_html and cover_html in manifest_arc_set:
                    new_href = posixpath.relpath(cover_html, opf_dir) if opf_dir else cover_html
                    ref.attrib["href"] = new_href
                    changes.append(f"Fixed <guide> non-HTML cover reference -> {new_href}")
                elif ref_type == "toc" and ref_arc.lower().endswith(".ncx") and nav_html and nav_html in manifest_arc_set:
                    new_href = posixpath.relpath(nav_html, opf_dir) if opf_dir else nav_html
                    ref.attrib["href"] = new_href
                    changes.append(f"Updated <guide> toc reference from NCX -> {new_href}")
                else:
                    guide.remove(ref)
                    removed_refs += 1
        if removed_refs:
            changes.append(f"Pruned {removed_refs} dead/non-HTML <guide> reference(s)")
        if len(guide) == 0:
            opf_root.remove(guide)
            changes.append("Removed empty <guide> element")

    return {
        "opf_root": opf_root,
        "changes": changes,
        "is_epub3": is_epub3,
        "nav_rels": nav_rels,
        "ncx_rels": ncx_rels,
        "primary_uid": primary_uid,
        "spine_arcs": spine_arcs,
        "spine_order": spine_order,
    }


def ensure_epub3_nav_part21(
    opf_root: LET._Element,
    file_map: Dict[str, bytes],
    opf_rel: str,
    nav_rels: set,
    ncx_rels: set,
    spine_order: List[str],
    spine_arcs: set,
) -> Optional[str]:
    """
    When OPF is EPUB 3.0 but lacks a `properties="nav"` manifest item, synthesizes a
    minimal valid EPUB 3 Navigation Document (`nav.xhtml`) from `toc.ncx` or spine titles.
    """
    if not (opf_root.attrib.get("version") or "").strip().startswith("3") or nav_rels:
        return None
    manifest = opf_root.find(f"{{{OPF_NS}}}manifest")
    if manifest is None:
        manifest = opf_root.find("{*}manifest")
    if manifest is None:
        return None

    opf_dir = posixpath.dirname(opf_rel)
    nav_base = "nav.xhtml"
    nav_rel = posixpath.join(opf_dir, nav_base) if opf_dir else nav_base
    if nav_rel in file_map:
        nav_base = "nav_epub3.xhtml"
        nav_rel = posixpath.join(opf_dir, nav_base) if opf_dir else nav_base
    nav_dir = posixpath.dirname(nav_rel)

    items_list: List[Tuple[str, str]] = []
    # Prefer NCX entries pointing to valid spine documents
    for ncx_arc in sorted(ncx_rels):
        if ncx_arc not in file_map:
            continue
        try:
            ncx_root = parse_xml_bytes(file_map[ncx_arc], recover=True)
            for np in ncx_root.iter():
                if _xml_localname(np) != "navPoint":
                    continue
                lbl = ""
                for ch in np:
                    if _xml_localname(ch) == "navLabel":
                        txt_el = next((c for c in ch if _xml_localname(c) == "text"), None)
                        if txt_el is not None:
                            lbl = "".join(txt_el.itertext()).strip()
                        break
                c_el = next((c for c in np if _xml_localname(c) == "content"), None)
                src = (c_el.attrib.get("src") or "").strip() if c_el is not None else ""
                t_arc, frag = _resolve_archive_href(ncx_arc, src)
                if t_arc and t_arc in spine_arcs:
                    rel_href = posixpath.relpath(t_arc, nav_dir) if nav_dir else t_arc
                    if frag:
                        rel_href = f"{rel_href}#{frag}"
                    items_list.append((rel_href, lbl or posixpath.basename(t_arc)))
        except Exception:
            pass
        if items_list:
            break

    if not items_list:
        for arc in spine_order:
            rel_href = posixpath.relpath(arc, nav_dir) if nav_dir else arc
            items_list.append((rel_href, posixpath.splitext(posixpath.basename(arc))[0]))

    if not items_list:
        return None

    import html as _html
    li_rows = "\n".join(
        f'      <li><a href="{_html.escape(href, quote=True)}">{_html.escape(label)}</a></li>'
        for href, label in items_list
    )
    nav_html = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">\n'
        '  <head>\n'
        '    <title>Table of Contents</title>\n'
        '  </head>\n'
        '  <body>\n'
        '    <nav epub:type="toc" id="toc">\n'
        '      <h1>Table of Contents</h1>\n'
        '      <ol>\n'
        f'{li_rows}\n'
        '      </ol>\n'
        '    </nav>\n'
        '  </body>\n'
        '</html>\n'
    )
    file_map[nav_rel] = nav_html.encode("utf-8")
    nav_rels.add(nav_rel)

    used_mids = {(el.attrib.get("id") or "").strip() for el in manifest}
    nav_id = "epub3_nav"
    while nav_id in used_mids:
        nav_id += "_1"
    m_item = LET.SubElement(manifest, f"{{{OPF_NS}}}item")
    m_item.attrib["id"] = nav_id
    m_item.attrib["href"] = posixpath.relpath(nav_rel, opf_dir) if opf_dir else nav_rel
    m_item.attrib["media-type"] = "application/xhtml+xml"
    m_item.attrib["properties"] = "nav"
    return nav_rel


def sync_opf_svg_properties_part21(
    opf_root: LET._Element,
    file_map: Dict[str, bytes],
    opf_rel: str,
) -> List[str]:
    """
    Part 21 Stage 2: Exhaustively scans all OPF manifest XHTML items for inline `<svg` elements
    and sets `properties="svg"` (preserving existing properties such as `nav`). Removes invalid
    `properties="svg"` from non-XHTML `image/svg+xml` items per W3C EPUBCheck OPF-012/OPF-015.
    """
    if not (opf_root.attrib.get("version") or "").strip().startswith("3"):
        return []
    manifest = opf_root.find(f"{{{OPF_NS}}}manifest")
    if manifest is None:
        manifest = opf_root.find("{*}manifest")
    if manifest is None:
        return []

    changes: List[str] = []
    for item in list(manifest):
        if _xml_localname(item) != "item":
            continue
        mtype = (item.attrib.get("media-type") or "").strip().lower()
        arc_path, _ = _resolve_archive_href(opf_rel, item.attrib.get("href") or "")
        props = [p for p in (item.attrib.get("properties") or "").split() if p]

        if mtype == "image/svg+xml":
            if "svg" in props:
                props = [p for p in props if p != "svg"]
                if props:
                    item.attrib["properties"] = " ".join(props)
                else:
                    item.attrib.pop("properties", None)
                changes.append(f"Removed invalid OPF properties='svg' from SVG asset {arc_path}")
            continue

        if mtype in ("application/xhtml+xml", "text/html") and arc_path in file_map:
            has_svg = False
            try:
                doc = parse_xml_bytes(file_map[arc_path], recover=True)
                has_svg = any(_xml_localname(el).lower() == "svg" for el in doc.iter())
            except Exception:
                has_svg = bool(re.search(rb"<(?:[a-zA-Z0-9_]+:)?svg\b", file_map[arc_path]))
            if has_svg and "svg" not in props:
                props.append("svg")
                item.attrib["properties"] = " ".join(props)
                changes.append(f"Tagged OPF manifest item properties='svg': {arc_path}")

    return changes


_XHTML_BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "canvas", "dd", "del", "div", "dl", "dt",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
    "header", "hgroup", "hr", "ins", "main", "nav", "noscript", "ol", "output", "p", "pre",
    "script", "section", "svg", "table", "ul",
})


def _make_tag(root: LET._Element, local: str) -> str:
    return f"{{{XHTML_NS}}}{local}" if root.tag.startswith(f"{{{XHTML_NS}}}") else local


def polish_xhtml_part21(
    raw_bytes: bytes,
    rel_path: str,
    is_epub3: bool,
    valid_archive: set,
    is_nav: bool = False,
    spine_arcs: Optional[set] = None,
) -> Tuple[bytes, List[str]]:
    """
    Part 21 XHTML5 / XHTML 1.1 & KindleGen hygiene:
    - Normalizes curly quotes inside tag attributes.
    - Strips illegal `style` attributes from root `<html>`, removes empty/dead `<link>`, converts `<meta value=...>`.
    - Upgrades legacy `<meta http-equiv="content-type">` to `<meta charset="utf-8"/>` on EPUB 3.
    - Fills empty `<title>` tags, adds `alt=""` to images missing `alt`, converts remote `<img src="http...">` on EPUB 3.
    - Deduplicates & sanitizes invalid XML NCName `id`s per document.
    - On EPUB 3: `<strike>` -> `<del>`, deprecated `align=` -> CSS `text-align`.
    - On EPUB 2: strips `epub:*` & `role`, promotes block-containing `<span>` -> `<div>`, wraps bare inline/text
      children of `<body>`/`<blockquote>` in `<p>`, removes empty `<tr>`, emits valid XHTML 1.1 prologue.
    - Removes phantom `<img>` nodes lacking `src`, unwraps `kindle:`, non-spine, and dead local `<a>` links.
    """
    changes: List[str] = []
    text = raw_bytes.decode("utf-8", errors="replace").lstrip("\ufeff")
    text, curly_n = sanitize_curly_xml_attr_quotes(text)
    if curly_n:
        changes.append(f"Fixed {curly_n} curly attr quote(s) in {rel_path}")

    if is_epub3:
        needs_prologue = not re.match(
            r"^\s*(?:<\?xml\s+version=[\"']1\.0[\"'][^>]*\?>\s*)?<!DOCTYPE\s+html\s*>",
            text,
            re.IGNORECASE,
        )
    else:
        needs_prologue = not re.search(
            r"<!DOCTYPE\s+html\s+PUBLIC\s+[\"']-//W3C//DTD\s+XHTML\s+1\.1//EN[\"']",
            text,
            re.IGNORECASE,
        )

    try:
        root = parse_xml_bytes(text.encode("utf-8"), recover=True)
    except Exception:
        return (text.encode("utf-8") if curly_n else raw_bytes), changes

    dom_changed = False
    if "style" in root.attrib:
        root.attrib.pop("style", None)
        changes.append(f"Stripped root <html style> in {rel_path}")
        dom_changed = True

    head = next((c for c in root if _xml_localname(c).lower() == "head"), None)
    body = next((c for c in root if _xml_localname(c).lower() == "body"), None)

    if body is not None or head is not None:
        pass
    if head is not None:
        if is_epub3:
            has_charset_meta = False
            replaced_http_equiv = False
            for m in [c for c in list(head) if _xml_localname(c).lower() == "meta"]:
                he = (m.attrib.get("http-equiv") or "").strip().lower()
                if he == "content-type":
                    head.remove(m)
                    replaced_http_equiv = True
                    dom_changed = True
                elif "charset" in m.attrib:
                    has_charset_meta = True
            if replaced_http_equiv and not has_charset_meta:
                cm = LET.Element(_make_tag(root, "meta"))
                cm.attrib["charset"] = "utf-8"
                head.insert(0, cm)
                changes.append(f"Converted http-equiv content-type -> <meta charset='utf-8'/> in {rel_path}")

        # Fix <meta value="..."> -> content="..." (e.g. Adept.resource)
        for m in [c for c in list(head) if _xml_localname(c).lower() == "meta"]:
            if "value" in m.attrib and "content" not in m.attrib:
                m.attrib["content"] = m.attrib.pop("value")
                dom_changed = True
                changes.append(f"Normalized <meta value> -> content in {rel_path}")

        # Remove dead local <link href="..."> (e.g. missing page-template.xpgt)
        for lnk in [c for c in list(head) if _xml_localname(c).lower() == "link"]:
            lhref = (lnk.attrib.get("href") or "").strip()
            if lhref and not lhref.lower().startswith(_EXTERNAL_SCHEMES) and not lhref.startswith("#"):
                t_arc, _ = _resolve_archive_href(rel_path, lhref)
                if not t_arc or t_arc not in valid_archive:
                    head.remove(lnk)
                    dom_changed = True
                    changes.append(f"Removed dead <link href='{lhref}'> in {rel_path}")

        # Fill empty <title>
        title_el = next((c for c in list(head) if _xml_localname(c).lower() == "title"), None)
        if title_el is not None and not "".join(title_el.itertext()).strip():
            fallback_title = ""
            if body is not None:
                for htag in ("h1", "h2", "h3"):
                    h_el = next((el for el in body.iter() if _xml_localname(el).lower() == htag), None)
                    if h_el is not None:
                        fallback_title = re.sub(r"\s+", " ", "".join(h_el.itertext())).strip()[:80]
                        if fallback_title:
                            break
            title_el.text = fallback_title or "Document"
            dom_changed = True
            changes.append(f"Populated empty <title> in {rel_path}")

    # Sanitize invalid NCName ids & deduplicate duplicate ids in this document
    seen_ids: set = set()
    id_remap: Dict[str, str] = {}
    dup_fixed = 0
    invalid_id_fixed = 0
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        eid = el.attrib.get("id")
        if eid is None:
            continue
        stripped = eid.strip()
        if not stripped:
            el.attrib.pop("id", None)
            dom_changed = True
            continue
        if not _NCNAME_RE.match(stripped):
            new_id = _to_valid_ncname(stripped, seen_ids)
            el.attrib["id"] = new_id
            id_remap.setdefault(stripped, new_id)
            invalid_id_fixed += 1
            dom_changed = True
        elif stripped in seen_ids:
            new_id = _to_valid_ncname(f"{stripped}_dup", seen_ids)
            el.attrib["id"] = new_id
            dup_fixed += 1
            dom_changed = True
        else:
            seen_ids.add(stripped)
            if stripped != eid:
                el.attrib["id"] = stripped
                dom_changed = True

    if id_remap:
        for el in root.iter():
            if _xml_localname(el).lower() == "a":
                href = (el.attrib.get("href") or "").strip()
                if href.startswith("#") and href[1:] in id_remap:
                    el.attrib["href"] = f"#{id_remap[href[1:]]}"
    if invalid_id_fixed:
        changes.append(f"Fixed {invalid_id_fixed} invalid XML NCName id(s) in {rel_path}")
    if dup_fixed:
        changes.append(f"Deduplicated {dup_fixed} duplicate id(s) in {rel_path}")

    # Handle images (phantom no-src, remote http in EPUB 3, missing alt)
    phantom_imgs = 0
    remote_imgs = 0
    added_alts = 0
    for img in list(root.iter()):
        if _xml_localname(img).lower() != "img":
            continue
        src = (img.attrib.get("src") or "").strip()
        if not src:
            _remove_xml_element_preserve_tail(img)
            phantom_imgs += 1
            dom_changed = True
            continue
        if is_epub3 and src.lower().startswith(("http://", "https://")):
            parent = img.getparent()
            in_anchor = False
            cur = parent
            while cur is not None:
                if _xml_localname(cur).lower() == "a":
                    in_anchor = True
                    break
                cur = cur.getparent()
            label = (img.attrib.get("alt") or "").strip() or "[External Image]"
            if in_anchor:
                img.tail = label + (img.tail or "")
                _remove_xml_element_preserve_tail(img)
            else:
                img.tag = _make_tag(root, "a")
                img.attrib.clear()
                img.attrib["href"] = src
                img.text = label
            remote_imgs += 1
            dom_changed = True
            continue
        if "alt" not in img.attrib:
            img.attrib["alt"] = ""
            added_alts += 1
            dom_changed = True
    if phantom_imgs:
        changes.append(f"Removed {phantom_imgs} phantom <img> without src in {rel_path}")
    if remote_imgs:
        changes.append(f"Converted {remote_imgs} remote <img> to <a> link(s) in {rel_path}")
    if added_alts:
        changes.append(f"Added empty alt='' to {added_alts} <img> tag(s) in {rel_path}")

    # Fix invalid direct children inside <ul>/<ol> (<br/> or bookmark <a> tags between <li> items)
    fixed_list_children = 0
    for lst in list(root.iter()):
        if not isinstance(lst.tag, str) or _xml_localname(lst).lower() not in ("ul", "ol"):
            continue
        is_ol = _xml_localname(lst).lower() == "ol"
        for ch in list(lst):
            if not isinstance(ch.tag, str):
                continue
            cname = _xml_localname(ch).lower()
            if cname in ("li", "script", "template"):
                if cname == "li" and "value" in ch.attrib and (not is_epub3 or not is_ol):
                    ch.attrib.pop("value", None)
                    fixed_list_children += 1
                    dom_changed = True
                continue
            if cname == "br":
                _remove_xml_element_preserve_tail(ch)
                fixed_list_children += 1
                dom_changed = True
            elif cname == "a":
                next_li = ch.getnext()
                while next_li is not None and (not isinstance(next_li.tag, str) or _xml_localname(next_li).lower() != "li"):
                    next_li = next_li.getnext()
                prev_li = ch.getprevious()
                while prev_li is not None and (not isinstance(prev_li.tag, str) or _xml_localname(prev_li).lower() != "li"):
                    prev_li = prev_li.getprevious()
                target_li = next_li if next_li is not None else prev_li
                if target_li is not None:
                    lst.remove(ch)
                    if ch.tail:
                        ch.tail = ch.tail
                    if target_li is next_li:
                        target_li.insert(0, ch)
                    else:
                        target_li.append(ch)
                else:
                    _unwrap_xml_element(ch)
                fixed_list_children += 1
                dom_changed = True
    if fixed_list_children:
        changes.append(f"Repaired {fixed_list_children} invalid child node(s) inside <ul>/<ol> in {rel_path}")

    if is_epub3:
        strike_n = 0
        align_n = 0
        for el in root.iter():
            if not isinstance(el.tag, str):
                continue
            lname = _xml_localname(el).lower()
            if lname == "strike":
                el.tag = _make_tag(root, "del")
                strike_n += 1
                dom_changed = True
            if "align" in el.attrib:
                aval = el.attrib.pop("align").strip().lower()
                if lname in ("p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th", "tr") and aval in ("left", "right", "center", "justify"):
                    cur_s = (el.attrib.get("style") or "").strip()
                    if "text-align" not in cur_s.lower():
                        el.attrib["style"] = f"{cur_s}; text-align: {aval}".lstrip("; ")
                align_n += 1
                dom_changed = True
        if strike_n:
            changes.append(f"Upgraded {strike_n} <strike> -> <del> in {rel_path}")
        if align_n:
            changes.append(f"Migrated {align_n} deprecated align attr(s) in {rel_path}")
    else:
        # EPUB 2.0 XHTML 1.1 strict hygiene
        stripped_epub_attrs = 0
        for el in root.iter():
            if not isinstance(el.tag, str):
                continue
            for k in list(el.attrib.keys()):
                if k.startswith(f"{{{EPUB_NS}}}") or k == "epub:type" or k == "role":
                    el.attrib.pop(k, None)
                    stripped_epub_attrs += 1
                    dom_changed = True
        if stripped_epub_attrs:
            LET.cleanup_namespaces(root)
            changes.append(f"Stripped {stripped_epub_attrs} EPUB3/ARIA attr(s) for XHTML 1.1 in {rel_path}")

        # Remove empty <tr></tr>
        empty_tr = 0
        for tr in [el for el in root.iter() if _xml_localname(el).lower() == "tr"]:
            if not any(_xml_localname(ch).lower() in ("td", "th") for ch in tr):
                if tr.getparent() is not None:
                    tr.getparent().remove(tr)
                    empty_tr += 1
                    dom_changed = True
        if empty_tr:
            changes.append(f"Removed {empty_tr} empty <tr> row(s) in {rel_path}")

        # Promote <span> containing block elements to <div> (and outer <p> if needed)
        promoted_spans = 0
        for sp in [el for el in root.iter() if _xml_localname(el).lower() == "span"]:
            if any(isinstance(ch.tag, str) and _xml_localname(ch).lower() in _XHTML_BLOCK_TAGS for ch in sp.iter() if ch is not sp):
                sp.tag = _make_tag(root, "div")
                promoted_spans += 1
                dom_changed = True
                p_cur = sp.getparent()
                while p_cur is not None:
                    if _xml_localname(p_cur).lower() == "p":
                        p_cur.tag = _make_tag(root, "div")
                    elif _xml_localname(p_cur).lower() in _XHTML_BLOCK_TAGS or _xml_localname(p_cur).lower() in ("body", "blockquote"):
                        break
                    p_cur = p_cur.getparent()
        if promoted_spans:
            changes.append(f"Promoted {promoted_spans} block-wrapping <span> -> <div> in {rel_path}")

        # Wrap bare direct text / inline children of <body> or <blockquote> in <p>
        wrapped_runs = 0
        p_tag = _make_tag(root, "p")
        for box in [el for el in root.iter() if _xml_localname(el).lower() in ("body", "blockquote")]:
            has_bare_text = bool((box.text or "").strip())
            has_inline_child = any(
                isinstance(ch.tag, str) and _xml_localname(ch).lower() not in _XHTML_BLOCK_TAGS
                for ch in list(box)
            )
            has_bare_tail = any(bool((ch.tail or "").strip()) for ch in list(box))
            if not (has_bare_text or has_inline_child or has_bare_tail):
                continue

            new_children = []
            cur_p = None

            def _ensure_p() -> LET._Element:
                nonlocal cur_p, wrapped_runs
                if cur_p is None:
                    cur_p = LET.Element(p_tag)
                    new_children.append(cur_p)
                    wrapped_runs += 1
                return cur_p

            if (box.text or "").strip():
                p = _ensure_p()
                p.text = box.text
                box.text = None
            else:
                preserved_lead = box.text

            for ch in list(box):
                box.remove(ch)
                is_block = isinstance(ch.tag, str) and _xml_localname(ch).lower() in _XHTML_BLOCK_TAGS
                if not isinstance(ch.tag, str):
                    # Comment/PI
                    if cur_p is not None:
                        cur_p.append(ch)
                    else:
                        new_children.append(ch)
                    continue
                if is_block:
                    tail_txt = ch.tail
                    ch.tail = None
                    cur_p = None
                    new_children.append(ch)
                    if tail_txt and tail_txt.strip():
                        p = _ensure_p()
                        p.text = tail_txt
                else:
                    p = _ensure_p()
                    p.append(ch)

            box.text = None if has_bare_text else box.text
            for ch in new_children:
                box.append(ch)
            dom_changed = True
        if wrapped_runs:
            changes.append(f"Wrapped {wrapped_runs} bare inline/text run(s) inside <body>/<blockquote> in {rel_path}")

    # Strip dead local <script src="..."> references (e.g., broken Kobo '../js/kobo.js' embeds causing RSC-007/OPF-014)
    if valid_archive is not None:
        removed_scripts = 0
        for sc in [el for el in root.iter() if _xml_localname(el).lower() == "script"]:
            src = (sc.attrib.get("src") or "").strip()
            if src and not src.lower().startswith(_EXTERNAL_SCHEMES):
                t_sc, _ = _resolve_archive_href(rel_path, src)
                if not t_sc or t_sc not in valid_archive:
                    parent = sc.getparent()
                    if parent is not None:
                        parent.remove(sc)
                        removed_scripts += 1
                        dom_changed = True
        if removed_scripts:
            changes.append(f"Removed {removed_scripts} broken external <script> reference(s) in {rel_path}")

        # Repair case-mismatched local resource references (e.g., ../Images/Art_tit.jpg -> ../Images/art_tit.jpg)
        lower_counts: Dict[str, int] = {}
        lower_to_exact: Dict[str, str] = {}
        for _ap in valid_archive:
            _kl = _ap.lower()
            lower_counts[_kl] = lower_counts.get(_kl, 0) + 1
            if lower_counts[_kl] == 1:
                lower_to_exact[_kl] = _ap
            else:
                lower_to_exact.pop(_kl, None)

        base_dir = posixpath.dirname(rel_path.replace("\\", "/").lstrip("./"))
        case_repaired = 0
        xlink_href = "{http://www.w3.org/1999/xlink}href"
        for _el in root.iter():
            _ln = _xml_localname(_el).lower()
            if _ln in ("img", "source", "audio", "video"):
                _attrs = ("src", "poster") if _ln == "video" else ("src",)
            elif _ln == "image":
                _attrs = (xlink_href, "href")
            elif _ln in ("link", "a"):
                _attrs = ("href",)
            elif _ln == "object":
                _attrs = ("data",)
            else:
                continue
            for _ak in _attrs:
                _raw = (_el.attrib.get(_ak) or "").strip()
                if not _raw or _raw.startswith("#") or _raw.lower().startswith(_EXTERNAL_SCHEMES) or _raw.lower().startswith("kindle:"):
                    continue
                _path_part, _hash, _frag = _raw.partition("#")
                if not _path_part:
                    continue
                _arc, _ = _resolve_archive_href(rel_path, _raw)
                if _arc and _arc not in valid_archive:
                    _exact = lower_to_exact.get(_arc.lower())
                    if _exact:
                        _new_rel = posixpath.relpath(_exact, base_dir) if base_dir else _exact
                        _new_rel = urllib.parse.quote(_new_rel, safe="/-_.~(),'!$&*+;=@:")
                        _el.attrib[_ak] = f"{_new_rel}{_hash}{_frag}"
                        case_repaired += 1
                        dom_changed = True
        if case_repaired:
            changes.append(f"Repaired {case_repaired} case-mismatched local resource ref(s) in {rel_path}")

    if not is_nav:
        unwrapped_a = 0
        for anchor in list(root.iter()):
            if _xml_localname(anchor).lower() != "a":
                continue
            href = (anchor.attrib.get("href") or "").strip()
            if not href:
                continue
            low_href = href.lower()
            is_dead = low_href.startswith("kindle:")
            if not is_dead and not low_href.startswith(_EXTERNAL_SCHEMES) and not href.startswith("#"):
                target_arc, _ = _resolve_archive_href(rel_path, href)
                if not target_arc or target_arc not in valid_archive:
                    is_dead = True
                elif spine_arcs and target_arc.lower().endswith((".xhtml", ".html", ".htm")) and target_arc not in spine_arcs:
                    is_dead = True
            if is_dead:
                _unwrap_xml_element(anchor)
                unwrapped_a += 1
                dom_changed = True
        if unwrapped_a:
            changes.append(f"Unwrapped {unwrapped_a} dead/kindle/non-spine <a> link(s) in {rel_path}")

    if not (curly_n or dom_changed or needs_prologue):
        return raw_bytes, []

    if needs_prologue:
        changes.append(f"Normalized EPUB {'3 HTML5' if is_epub3 else '2 XHTML 1.1'} prologue in {rel_path}")
    body_xml = LET.tostring(root, xml_declaration=False, encoding="unicode")
    if is_epub3:
        out_bytes = f'<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n{body_xml}'.encode("utf-8")
    else:
        dtd = '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">'
        out_bytes = f'<?xml version="1.0" encoding="utf-8"?>\n{dtd}\n{body_xml}'.encode("utf-8")
    return out_bytes, changes


def polish_xhtml_fragments_part21(
    file_map: Dict[str, bytes],
    nav_rels: set,
    file_ids: Dict[str, set],
    is_epub3: bool,
) -> List[str]:
    """
    Post-pass resolving broken `#fragment` links across XHTML content files (`RSC-012`).
    If a target document exists in `file_ids` without the requested fragment ID:
    - For cross-file links (`chapter.xhtml#missing`), strips the invalid `#fragment` preserving chapter link.
    - For same-file links (`#missing`), unwraps `<a>` preserving inner text.
    """
    changes: List[str] = []
    for rel_name in list(file_map.keys()):
        if not rel_name.lower().endswith((".xhtml", ".html", ".htm")):
            continue
        if rel_name.replace("\\", "/").lstrip("./") in nav_rels:
            continue
        raw = file_map[rel_name]
        try:
            root = parse_xml_bytes(raw, recover=True)
        except Exception:
            continue
        fixed_cross = 0
        fixed_local = 0
        norm_rel = rel_name.replace("\\", "/").lstrip("./")
        for anchor in list(root.iter()):
            if _xml_localname(anchor).lower() != "a":
                continue
            href = (anchor.attrib.get("href") or "").strip()
            if not href or "#" not in href or href.lower().startswith(_EXTERNAL_SCHEMES):
                continue
            if href.startswith("#"):
                frag = href[1:]
                if norm_rel in file_ids and frag and frag not in file_ids[norm_rel]:
                    _unwrap_xml_element(anchor)
                    fixed_local += 1
            else:
                t_arc, frag = _resolve_archive_href(rel_name, href)
                if t_arc and frag and t_arc in file_ids and frag not in file_ids[t_arc]:
                    anchor.attrib["href"] = href.split("#", 1)[0]
                    fixed_cross += 1
        if fixed_cross or fixed_local:
            body_xml = LET.tostring(root, xml_declaration=False, encoding="unicode")
            if is_epub3:
                out_bytes = f'<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n{body_xml}'.encode("utf-8")
            else:
                dtd = '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">'
                out_bytes = f'<?xml version="1.0" encoding="utf-8"?>\n{dtd}\n{body_xml}'.encode("utf-8")
            file_map[rel_name] = out_bytes
            if fixed_cross:
                changes.append(f"Stripped {fixed_cross} missing cross-file #fragment(s) in {rel_name}")
            if fixed_local:
                changes.append(f"Unwrapped {fixed_local} missing local #fragment link(s) in {rel_name}")
    return changes


def polish_nav_part21(
    raw_bytes: bytes,
    nav_rel: str,
    valid_archive: set,
    file_ids: Optional[Dict[str, set]] = None,
    spine_arcs: Optional[set] = None,
) -> Tuple[bytes, List[str]]:
    """
    Part 21 EPUB 3 Navigation Document (`nav.xhtml`) polish:
    - Fixes curly attribute quotes, root `style`, `<meta http-equiv="content-type">`.
    - Deduplicates redundant cover `<li>` entries per `<nav>` section.
    - Prunes dead or non-spine `<a href>` nav items (or converts parent dead `<a href>` to `<span>` if children exist).
    - Wraps bare direct text inside `<nav>` `<li>` elements in `<span>...</span>`.
    """
    base_bytes, changes = polish_xhtml_part21(raw_bytes, nav_rel, is_epub3=True, valid_archive=valid_archive, is_nav=True)
    try:
        root = parse_xml_bytes(base_bytes, recover=True)
    except Exception:
        return base_bytes, changes

    span_tag = f"{{{XHTML_NS}}}span" if root.tag.startswith(f"{{{XHTML_NS}}}") else "span"
    epub_type_attr = f"{{{EPUB_NS}}}type"
    dom_changed = False

    def _is_dead_target(href: str) -> bool:
        raw_h = (href or "").strip()
        if not raw_h:
            return True
        if raw_h.lower().startswith(_EXTERNAL_SCHEMES):
            return False
        if raw_h.lower().startswith("kindle:"):
            return True
        target_arc, frag = _resolve_archive_href(nav_rel, raw_h)
        if not target_arc or target_arc not in valid_archive:
            return True
        if spine_arcs and target_arc.lower().endswith((".xhtml", ".html", ".htm")) and target_arc not in spine_arcs:
            return True
        if frag and file_ids is not None and target_arc in file_ids:
            if frag not in file_ids[target_arc]:
                return True
        return False

    for nav in list(root.iter()):
        if _xml_localname(nav).lower() != "nav":
            continue
        if "aria-labelledby" in nav.attrib:
            nav.attrib.pop("aria-labelledby", None)
            changes.append(f"Removed disallowed aria-labelledby from <nav> in {nav_rel}")
            dom_changed = True
        seen_cover_keys: set = set()
        for li in list(nav.iter()):
            if _xml_localname(li).lower() != "li" or li.getparent() is None:
                continue
            cur = li.getparent()
            still_in_nav = False
            while cur is not None:
                if cur is nav:
                    still_in_nav = True
                    break
                cur = cur.getparent()
            if not still_in_nav:
                continue
            child_ol = next((c for c in list(li) if _xml_localname(c).lower() == "ol"), None)
            child_a = next((c for c in list(li) if _xml_localname(c).lower() == "a"), None)
            child_span = next((c for c in list(li) if _xml_localname(c).lower() == "span"), None)

            if child_a is not None:
                href = (child_a.attrib.get("href") or "").strip()
                etype = (child_a.attrib.get(epub_type_attr) or child_a.attrib.get("epub:type") or "").lower().split()
                target_arc, frag = _resolve_archive_href(nav_rel, href)
                cover_key = ""
                if "cover" in etype:
                    cover_key = "epub:cover"
                elif target_arc and not frag and posixpath.basename(target_arc).lower() in ("cover.xhtml", "cover.html", "cover.htm"):
                    cover_key = "cover-doc"
                if cover_key:
                    if cover_key in seen_cover_keys and child_ol is None:
                        li.getparent().remove(li)
                        changes.append(f"Removed duplicate cover link in {nav_rel}")
                        dom_changed = True
                        continue
                    seen_cover_keys.add(cover_key)

                if _is_dead_target(href):
                    if child_ol is not None:
                        child_a.tag = span_tag
                        child_a.attrib.pop("href", None)
                        child_a.attrib.pop(epub_type_attr, None)
                        child_a.attrib.pop("epub:type", None)
                        changes.append(f"Converted dead parent nav link to <span> in {nav_rel}")
                    else:
                        li.getparent().remove(li)
                        changes.append(f"Pruned dead nav link '{href}' in {nav_rel}")
                    dom_changed = True
                    continue

            if child_a is None and child_span is None:
                inline_nodes = [c for c in list(li) if _xml_localname(c).lower() != "ol"]
                has_bare_text = bool((li.text or "").strip()) or bool(inline_nodes)
                if has_bare_text:
                    sp = LET.Element(span_tag)
                    sp.text = (li.text or "").strip() if not inline_nodes else li.text
                    li.text = None
                    for node in inline_nodes:
                        li.remove(node)
                        sp.append(node)
                    li.insert(0, sp)
                    changes.append(f"Wrapped bare <nav> <li> text in <span> in {nav_rel}")
                    dom_changed = True

        for ol in reversed([el for el in nav.iter() if _xml_localname(el).lower() == "ol"]):
            if not any(_xml_localname(c).lower() == "li" for c in ol):
                if ol.getparent() is not None and ol.getparent() is not nav:
                    ol.getparent().remove(ol)
                    dom_changed = True

    if not dom_changed:
        return base_bytes, changes

    body_xml = LET.tostring(root, xml_declaration=False, encoding="unicode")
    out_bytes = f'<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n{body_xml}'.encode("utf-8")
    return out_bytes, changes


def polish_ncx_part21(
    raw_bytes: bytes,
    ncx_rel: str,
    primary_uid: str,
    valid_archive: set,
    file_ids: Optional[Dict[str, set]] = None,
    spine_arcs: Optional[set] = None,
    spine_order: Optional[List[str]] = None,
) -> Tuple[bytes, List[str]]:
    """
    Part 21 EPUB NCX (`toc.ncx`) harmonization:
    - Ensures default `xmlns="http://www.daisy.org/z3986/2005/ncx/"`.
    - Syncs `<meta name="dtb:uid">` verbatim to OPF's primary identifier.
    - Sanitizes invalid XML NCName `id` attributes on `<navPoint>` elements.
    - Prunes dead or non-spine `<navPoint>` entries targeting missing archive files/fragments.
    - Recalculates `dtb:depth` and sequentially renumbers `playOrder="1..N"`.
    """
    changes: List[str] = []
    try:
        root = parse_xml_bytes(raw_bytes, recover=True)
    except Exception:
        return raw_bytes, []

    modified = False
    if root.tag != f"{{{NCX_NS}}}ncx" or root.nsmap.get(None) != NCX_NS:
        def _clone_ncx(src: LET._Element, target_parent: Optional[LET._Element] = None) -> LET._Element:
            ltag = _xml_localname(src)
            if target_parent is None:
                el = LET.Element(f"{{{NCX_NS}}}{ltag}", attrib=dict(src.attrib), nsmap={None: NCX_NS})
            else:
                el = LET.SubElement(target_parent, f"{{{NCX_NS}}}{ltag}", attrib=dict(src.attrib))
            el.text = src.text
            el.tail = src.tail
            for ch in src:
                _clone_ncx(ch, el)
            return el

        root = _clone_ncx(root)
        changes.append(f"Normalized NCX xmlns in {ncx_rel}")
        modified = True

    head = next((c for c in root if _xml_localname(c) == "head"), None)
    if head is None:
        head = LET.Element(f"{{{NCX_NS}}}head")
        root.insert(0, head)
        modified = True

    if primary_uid:
        uid_meta = next(
            (m for m in head if _xml_localname(m) == "meta" and m.attrib.get("name") == "dtb:uid"),
            None,
        )
        if uid_meta is None:
            uid_meta = LET.SubElement(head, f"{{{NCX_NS}}}meta", name="dtb:uid", content=primary_uid)
            changes.append(f"Added NCX dtb:uid -> {primary_uid}")
            modified = True
        elif (uid_meta.attrib.get("content") or "").strip() != primary_uid.strip():
            uid_meta.attrib["content"] = primary_uid
            changes.append(f"Synced NCX dtb:uid -> {primary_uid}")
            modified = True

    nav_map = next((c for c in root if _xml_localname(c) == "navMap"), None)
    if nav_map is not None:
        nav_map_backup = copy.deepcopy(nav_map)

        def _first_content_src(np_el: LET._Element) -> str:
            c_el = next((c for c in np_el if _xml_localname(c) == "content"), None)
            return (c_el.attrib.get("src") or "").strip() if c_el is not None else ""

        def _is_src_valid(src: str) -> bool:
            if not src:
                return False
            if src.lower().startswith(_EXTERNAL_SCHEMES):
                return True
            target_arc, frag = _resolve_archive_href(ncx_rel, src)
            if not target_arc or target_arc not in valid_archive:
                return False
            if spine_arcs and target_arc.lower().endswith((".xhtml", ".html", ".htm")) and target_arc not in spine_arcs:
                return False
            if frag and file_ids is not None and target_arc in file_ids:
                if frag not in file_ids[target_arc]:
                    return False
            return True

        pruned_nps = 0

        def _prune_container(parent_el: LET._Element) -> None:
            nonlocal pruned_nps, modified
            for child in list(parent_el):
                if _xml_localname(child) != "navPoint":
                    continue
                _prune_container(child)
                src = _first_content_src(child)
                if not _is_src_valid(src):
                    surviving_sub = [c for c in child if _xml_localname(c) == "navPoint"]
                    if surviving_sub:
                        fallback_src = _first_content_src(surviving_sub[0])
                        c_el = next((c for c in child if _xml_localname(c) == "content"), None)
                        if c_el is None:
                            c_el = LET.SubElement(child, f"{{{NCX_NS}}}content")
                        c_el.attrib["src"] = fallback_src
                        changes.append(f"Repointed parent navPoint missing '{src}' -> '{fallback_src}'")
                        modified = True
                    else:
                        parent_el.remove(child)
                        pruned_nps += 1

        _prune_container(nav_map)
        remaining_top = [c for c in nav_map if _xml_localname(c) == "navPoint"]
        if not remaining_top and any(_xml_localname(c) == "navPoint" for c in nav_map_backup):
            valid_spine_first = next((p for p in (spine_order or []) if p in valid_archive), None)
            if valid_spine_first:
                ncx_dir = posixpath.dirname(ncx_rel)
                fallback_src = posixpath.relpath(valid_spine_first, ncx_dir) if ncx_dir else valid_spine_first
                np_el = LET.SubElement(nav_map, f"{{{NCX_NS}}}navPoint", id="navPoint-1", playOrder="1")
                nl_el = LET.SubElement(np_el, f"{{{NCX_NS}}}navLabel")
                t_el = LET.SubElement(nl_el, f"{{{NCX_NS}}}text")
                t_el.text = "Start"
                LET.SubElement(np_el, f"{{{NCX_NS}}}content", src=fallback_src)
                changes.append(f"Rebuilt empty NCX navMap in {ncx_rel} -> {fallback_src}")
                modified = True
            else:
                parent_of_map = nav_map.getparent()
                idx_map = list(parent_of_map).index(nav_map)
                parent_of_map.remove(nav_map)
                parent_of_map.insert(idx_map, nav_map_backup)
                nav_map = nav_map_backup
                changes.append(f"Skipped NCX pruning in {ncx_rel}: all navPoints appeared invalid")
        elif pruned_nps:
            changes.append(f"Pruned {pruned_nps} dead <navPoint>(s) in {ncx_rel}")
            modified = True

        # Prune dead/non-spine <pageList> / <navList> items as well before sequential playOrder numbering
        for extra_tag, item_tag in (("pageList", "pageTarget"), ("navList", "navTarget")):
            for container in [c for c in list(root) if _xml_localname(c) == extra_tag]:
                pruned_extra = 0
                for item in [it for it in list(container) if _xml_localname(it) == item_tag]:
                    src = _first_content_src(item)
                    if not _is_src_valid(src):
                        container.remove(item)
                        pruned_extra += 1
                if pruned_extra:
                    changes.append(f"Pruned {pruned_extra} dead <{item_tag}>(s) in {ncx_rel}")
                    modified = True
                if not any(_xml_localname(it) == item_tag for it in container):
                    root.remove(container)
                    modified = True
                elif not (container.attrib.get("class") or "").strip():
                    container.attrib["class"] = "pages" if extra_tag == "pageList" else "list"
                    changes.append(f"Added missing required class attr on <{extra_tag}> in {ncx_rel}")
                    modified = True

        counter = 0
        max_depth = 0
        renumbered = 0
        fixed_ncx_ids = 0
        used_ncx_ids: set = set()
        target_play_order: Dict[Tuple[str, str], str] = {}

        def _assign_play_order(node: LET._Element) -> None:
            nonlocal counter, renumbered
            src_val = _first_content_src(node)
            t_key = _resolve_archive_href(ncx_rel, src_val) if src_val else ("", "")
            if t_key[0] and t_key in target_play_order:
                expected = target_play_order[t_key]
            else:
                counter += 1
                expected = str(counter)
                if t_key[0]:
                    target_play_order[t_key] = expected
            if node.attrib.get("playOrder") != expected:
                node.attrib["playOrder"] = expected
                renumbered += 1

        def _renumber_ncx(parent_el: LET._Element, depth: int) -> None:
            nonlocal max_depth, fixed_ncx_ids
            for child in parent_el:
                if _xml_localname(child) != "navPoint":
                    continue
                max_depth = max(max_depth, depth)
                np_id = (child.attrib.get("id") or "").strip()
                if not np_id or not _NCNAME_RE.match(np_id) or np_id in used_ncx_ids:
                    child.attrib["id"] = _to_valid_ncname(np_id or f"navPoint-{len(used_ncx_ids) + 1}", used_ncx_ids)
                    fixed_ncx_ids += 1
                else:
                    used_ncx_ids.add(np_id)
                _assign_play_order(child)
                _renumber_ncx(child, depth + 1)

        _renumber_ncx(nav_map, 1)
        for extra_tag, item_tag in (("pageList", "pageTarget"), ("navList", "navTarget")):
            for container in [c for c in root if _xml_localname(c) == extra_tag]:
                for item in container:
                    if _xml_localname(item) != item_tag:
                        continue
                    it_id = (item.attrib.get("id") or "").strip()
                    if it_id and (not _NCNAME_RE.match(it_id) or it_id in used_ncx_ids):
                        item.attrib["id"] = _to_valid_ncname(it_id, used_ncx_ids)
                        fixed_ncx_ids += 1
                    elif it_id:
                        used_ncx_ids.add(it_id)
                    _assign_play_order(item)
                if extra_tag == "pageList" and not (container.attrib.get("id") or "").strip():
                    container.attrib["id"] = _to_valid_ncname("pagelist", used_ncx_ids)
                    changes.append(f"Added missing required id attr on <pageList> in {ncx_rel}")
                    modified = True
        if fixed_ncx_ids:
            changes.append(f"Sanitized {fixed_ncx_ids} NCX navPoint id(s) in {ncx_rel}")
            modified = True
        if renumbered:
            changes.append(f"Renumbered {renumbered} NCX playOrder value(s) sequentially (1..{counter})")
            modified = True

        if max_depth > 0:
            depth_meta = next(
                (m for m in head if _xml_localname(m) == "meta" and m.attrib.get("name") == "dtb:depth"),
                None,
            )
            if depth_meta is not None and depth_meta.attrib.get("content") != str(max_depth):
                depth_meta.attrib["content"] = str(max_depth)
                modified = True

    if not modified:
        return raw_bytes, []
    return serialize_xml_bytes(root), changes


# ---------------------------------------------------------------------------
# 4. POLICY MAT-1: RETAIL FRONT & BACK MATTER (TXT-01, STR-03)
# ---------------------------------------------------------------------------

MAT1_KEEP_KEYWORDS: Tuple[str, ...] = (
    "copyright", "all rights reserved", "isbn", "colophon",
    "title page", "titlepage", "half-title", "halftitle", "dedication", "epigraph",
    "table of contents", "contents", "map", "maps", "dramatis personae", "cast of characters",
    "foreword", "preface", "introduction", "prologue", "epilogue",
    "glossary", "appendix", "appendices", "notes", "endnotes", "footnotes",
    "acknowledgment", "acknowledgements", "afterword", "postscript",
    "about the author", "about the translator", "author bio", "biography",
    "also by", "books by", "other titles by", "bibliography", "works by",
    "author's note", "authors note", "translator's note", "translators note",
)

MAT1_REMOVE_FILENAME_PREFIXES: Tuple[str, ...] = (
    "adcard", "ad-card", "globalbackad", "newsletter", "orbitnewsletter",
    "newslettersignup", "promo", "teaser", "aboutpublisher", "aboutthepublisher",
)

MAT1_REMOVE_TEXT_PATTERNS: Tuple[re.Pattern, ...] = (
    re.compile(r"\b(?:downloaded\s+from|scanned\s+by|uploaded\s+by|ripped\s+by)\b", re.I),
    re.compile(r"\b(?:oceanofpdf|mobilism|z-?library|libgen|flibusta|sanet\.st|avxhm|b-ok\.org)\b", re.I),
    re.compile(r"\b(?:free\s+ebooks?\s+at|download\s+more\s+books?\s+at)\b", re.I),
    re.compile(r"(?:patreon\.com/|ko-fi\.com/|paypal\.me/|buymeacoffee\.com/|discord\.gg/|t\.me/|vk\.com/)", re.I),
    re.compile(r"\b(?:sign\s+up\s+for\s+(?:our\s+|the\s+)?newsletter|subscribe\s+to\s+our\s+newsletter)\b", re.I),
    re.compile(r"\b(?:leave\s+a\s+review\s+on\s+(?:amazon|goodreads)|rate\s+(?:this|the)\s+book\s+on)\b", re.I),
    re.compile(r"\b(?:sneak\s+peek|read\s+an\s+excerpt\s+from|turn\s+the\s+page\s+for\s+an\s+excerpt)\b", re.I),
    re.compile(r"\b(?:scan\s+(?:this|the)\s+qr\s+code|follow\s+us\s+on\s+(?:instagram|tiktok|twitter|facebook))\b", re.I),
)

STORE_PROMO_DOMAINS: Tuple[str, ...] = (
    "amazon.", "amzn.to", "apple.co", "books.apple.com", "barnesandnoble.com",
    "kobo.com", "bookshop.org", "play.google.com", "bit.ly/", "tinyurl.com/", "linktr.ee/",
    "oceanofpdf", "mobilism", "z-library", "libgen", "t.me/", "vk.com/",
    "patreon.com", "ko-fi.com", "paypal.me", "discord.gg",
)


def is_copyright_document(text_or_title: str, rel_path: str = "") -> bool:
    low = (text_or_title + " " + rel_path).lower()
    return any(k in low for k in ("copyright", "all rights reserved", "imprint", "colophon"))


def count_copyright_documents(doc_texts: Dict[str, str]) -> int:
    return sum(1 for p, txt in doc_texts.items() if is_copyright_document(txt, p))


def strip_store_links_preserve_text(html_bytes: bytes) -> Tuple[bytes, int]:
    """
    MAT-1 helper: strips commercial store/tracking/promo `<a href=...>` hyperlinks inside
    'About the Author', 'Also by', or backmatter pages while preserving legible prose and XML namespaces.
    """
    try:
        root = parse_xml_bytes(html_bytes, recover=True)
        stripped = 0
        for a in list(root.iter()):
            if not isinstance(getattr(a, "tag", None), str) or _xml_localname(a) != "a":
                continue
            href = (a.attrib.get("href") or "").lower()
            if href and any(dom in href for dom in STORE_PROMO_DOMAINS):
                _unwrap_xml_element(a)
                stripped += 1
        if stripped > 0:
            raw = serialize_xml_bytes(root)
            return raw, stripped
    except Exception:
        pass

    try:
        tree = lxml.html.fromstring(html_bytes)
    except Exception:
        return html_bytes, 0

    stripped = 0
    for a in list(tree.xpath("//a[@href]")):
        href = (a.attrib.get("href") or "").lower()
        if any(dom in href for dom in STORE_PROMO_DOMAINS):
            a.drop_tag()
            stripped += 1

    if stripped == 0:
        return html_bytes, 0

    raw = lxml.html.tostring(tree, encoding="utf-8", method="xml", doctype="<!DOCTYPE html>")
    return raw, stripped


def classify_mat1_document(
    rel_path: str,
    title: str,
    body_text: str,
    copyright_count_total: int = 2,
    is_light_novel: bool = False,
) -> str:
    """
    Classifies a candidate XHTML section under POLICY MAT-1:
    Returns one of: 'KEEP', 'REMOVE', 'STRIP_STORE_LINKS', or 'REVIEW_NEEDED'.
    Never allows deleting the last remaining copyright page or LN frontmatter pinups.
    """
    if is_light_novel:
        return "KEEP"

    fn = os.path.basename(rel_path).lower()
    low_title = (title or "").lower()
    low_body = (body_text or "").lower()
    combined = f"{fn} {low_title} {low_body[:800]}"

    # Never delete last remaining copyright page
    if is_copyright_document(combined, rel_path) and copyright_count_total <= 1:
        return "KEEP"

    # Explicit MAT-1 Retail Keep List
    if any(k in low_title or k in fn for k in ("about the author", "also by", "books by", "works by", "bibliography")):
        return "STRIP_STORE_LINKS"

    if any(k in low_title or k in fn for k in MAT1_KEEP_KEYWORDS):
        # Double check if it's strictly a newsletter/ad file misnamed slightly
        if not any(fn.startswith(p) for p in MAT1_REMOVE_FILENAME_PREFIXES):
            return "KEEP"

    # Explicit commercial ad/teaser filenames
    if any(fn.startswith(p) for p in MAT1_REMOVE_FILENAME_PREFIXES):
        return "REMOVE"

    # Explicit piracy / tip jar / ad patterns in short (<4500 char) sections
    matches = sum(1 for pat in MAT1_REMOVE_TEXT_PATTERNS if pat.search(body_text or ""))
    word_count = len((body_text or "").split())

    if matches >= 2 or (matches >= 1 and word_count <= 250):
        return "REMOVE"

    if word_count <= 350 and ("excerpt" in low_title or "teaser" in low_title or "preview" in low_title or "newsletter" in low_title):
        if "chapter" not in low_title and "prologue" not in low_title:
            return "REMOVE"

    if matches >= 1 and word_count > 250:
        return "REVIEW_NEEDED"

    return "KEEP"


# ---------------------------------------------------------------------------
# 5. PARAGRAPH-LEVEL TYPOGRAPHY, UNICODE NFC & SCENE BREAKS (TXT-04)
# ---------------------------------------------------------------------------

LEADING_APOSTROPHE_WORDS: Tuple[str, ...] = (
    "em", "tis", "twas", "twere", "twill", "twould", "cause", "til", "till",
    "bout", "round", "mid", "neath", "n", "gainst", "mong", "mongst", "fraid",
)

_LEADING_APOS_RE = re.compile(
    r"(?i)(^|[\s(\u2014\u2013-])'(" + "|".join(LEADING_APOSTROPHE_WORDS) + r"|[0-9]{2}s?)\b"
)

_SCENE_BREAK_TEXT_RE = re.compile(r"^\s*(?:(?:\*\s*){3,}|(?:-\s*){3,}|(?:#\s*){3,}|(?:\~\s*){3,})\s*$")


def normalize_unicode_nfc_and_clean(text: str) -> str:
    """Applies Unicode NFC normalization and strips zero-width / soft-hyphen invisibles."""
    cleaned = text.replace("\u200b", "").replace("\u200c", "").replace("\u200d", "").replace("\ufeff", "").replace("\xad", "")
    return unicodedata.normalize("NFC", cleaned)


def _curl_segment_runs(runs: List[Tuple[Any, str, str]], curl_quotes: bool = True) -> bool:
    """
    Curls straight quotes across contiguous inline text runs sharing one paragraph/block
    (`[(node, attr_name, text), ...]`), preventing broken quote pairing across <i>/<em> tags (Fix 1.5).
    """
    joined = "".join(t for _, _, t in runs)
    if not joined:
        return False
    has_work = (
        ('"' in joined or "'" in joined) if curl_quotes else False
    ) or "--" in joined or "..." in joined or any(ch in joined for ch in ("\u200b", "\u200c", "\u200d", "\ufeff", "\xad"))
    if not has_work and unicodedata.is_normalized("NFC", joined):
        return False

    # Build character array to rewrite cleanly while tracking per-run boundaries
    boundaries: List[Tuple[int, int, Any, str]] = []
    pos = 0
    for node, attr, t in runs:
        boundaries.append((pos, pos + len(t), node, attr))
        pos += len(t)

    # Work carefully run-aware via indexed replacement:
    # 1. Double quotes (stateful across the whole paragraph!)
    has_existing_curly_double = ("\u201c" in joined or "\u201d" in joined)
    out_chars: List[str] = list(joined)

    if curl_quotes and '"' in joined and not has_existing_curly_double:
        quote_open = True
        for i, ch in enumerate(out_chars):
            if ch == '"':
                prev_ch = out_chars[i - 1] if i > 0 else " "
                next_ch = out_chars[i + 1] if i + 1 < len(out_chars) else " "
                # Decide using surrounding word characters first, fallback to toggle state
                if prev_ch in " \t\n\r([\u2014\u2013-\u2018":
                    out_chars[i] = "\u201c"
                    quote_open = False
                elif next_ch in " \t\n\r.,!?;:)]\u2014\u2013-\u2019":
                    out_chars[i] = "\u201d"
                    quote_open = True
                else:
                    out_chars[i] = "\u201c" if quote_open else "\u201d"
                    quote_open = not quote_open

    # 2. Apostrophes & single quotes (handle leading contractions & decades BEFORE opening singles)
    temp_str = "".join(out_chars)
    if curl_quotes and "'" in temp_str:
        # Mark leading apostrophes as right single quote (\u2019) directly
        temp_str = _LEADING_APOS_RE.sub(lambda m: f"{m.group(1)}\u2019{m.group(2)}", temp_str)
        s_chars = list(temp_str)
        single_open = True
        for i, ch in enumerate(s_chars):
            if ch == "'":
                prev_ch = s_chars[i - 1] if i > 0 else " "
                next_ch = s_chars[i + 1] if i + 1 < len(s_chars) else " "
                # Contractions/possessives inside words -> right apostrophe
                if prev_ch.isalnum() and next_ch.isalnum():
                    s_chars[i] = "\u2019"
                elif prev_ch.lower() == "s" and next_ch in " \t\n\r.,!?;:)\u201d":
                    s_chars[i] = "\u2019"
                elif prev_ch in " \t\n\r([\u201c\u2014\u2013-":
                    s_chars[i] = "\u2018" if next_ch.isalnum() else "\u2019"
                    single_open = False
                else:
                    s_chars[i] = "\u2019"
                    single_open = True
        out_chars = s_chars

    transformed = "".join(out_chars)
    # 3. Safe length-changing replacements done per run only (avoid breaking offsets across tags)
    changed = (transformed != joined)
    for start, end, node, attr in boundaries:
        slice_txt = transformed[start:end]
        final_txt = normalize_unicode_nfc_and_clean(slice_txt)
        final_txt = final_txt.replace("...", "\u2026")
        final_txt = re.sub(r"(?<!-)--(?!-)", "\u2014", final_txt)
        if final_txt != getattr(node, attr):
            setattr(node, attr, final_txt)
            changed = True
    return changed


def polish_xhtml_typography(
    html_bytes: bytes,
    skip_if_curly: bool = True,
    normalize_scene_breaks: bool = False,
) -> Tuple[bytes, bool]:
    """
    Applies paragraph-aware smart quotes, em-dashes, ellipses, and Unicode NFC normalization
    across inline tags (`<i>`, `<em>`, `<b>`, `<span>`), skipping code/pre/style/script and
    already-curly documents while preserving XHTML namespaces (Fix 1.5).
    """
    raw_text = html_bytes.decode("utf-8", errors="replace")
    curl_quotes = True
    if skip_if_curly:
        straight_d = raw_text.count('"') - raw_text.count('="')
        curly_d = raw_text.count("\u201c") + raw_text.count("\u201d")
        if curly_d >= 10 and curly_d > straight_d:
            curl_quotes = False

    parsed_as_xml = False
    try:
        tree = parse_xml_bytes(html_bytes, recover=False)
        parsed_as_xml = True
    except Exception:
        try:
            tree = lxml.html.fromstring(html_bytes)
        except Exception:
            return html_bytes, False

    def _local_tag(el: Any) -> str:
        if not isinstance(el.tag, str):
            return ""
        return LET.QName(el.tag).localname.lower() if "{" in el.tag else el.tag.lower()

    xhtml_ns = LET.QName(tree.tag).namespace if (isinstance(tree.tag, str) and "{" in tree.tag) else None

    modified = False
    skip_tags = {"pre", "code", "style", "script", "svg", "kbd", "samp", "var", "textarea"}
    block_tags = {"p", "li", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "dd", "dt", "figcaption"}

    if normalize_scene_breaks:
        for el in list(tree.iter()):
            if _local_tag(el) in ("p", "div") and len(el) == 0 and _SCENE_BREAK_TEXT_RE.match(el.text or ""):
                hr_tag = f"{{{xhtml_ns}}}hr" if xhtml_ns else "hr"
                hr = LET.Element(hr_tag, {"class": "scenebreak"}) if parsed_as_xml else lxml.html.Element("hr", {"class": "scenebreak"})
                parent = el.getparent()
                if parent is not None:
                    hr.tail = el.tail
                    parent.replace(el, hr)
                    modified = True

    def _collect_block_runs(el: Any, out: List[Tuple[Any, str, str]]) -> None:
        tag = _local_tag(el)
        if tag in skip_tags:
            return
        if el.text:
            out.append((el, "text", el.text))
        for child in el:
            c_tag = _local_tag(child)
            if c_tag not in block_tags and c_tag not in skip_tags:
                _collect_block_runs(child, out)
            if child.tail:
                out.append((child, "tail", child.tail))

    for el in tree.iter():
        tag = _local_tag(el)
        if tag in skip_tags:
            continue
        is_leaf_div = tag == "div" and not any(
            _local_tag(c) in (block_tags | {"div"}) for c in el
        )
        if tag in block_tags or is_leaf_div:
            runs: List[Tuple[Any, str, str]] = []
            _collect_block_runs(el, runs)
            if runs and _curl_segment_runs(runs, curl_quotes=curl_quotes):
                modified = True

    if not modified:
        return html_bytes, False

    if parsed_as_xml:
        out_bytes = serialize_xml_bytes(tree, xml_declaration=True, encoding="utf-8")
    else:
        if not tree.attrib.get("xmlns"):
            tree.attrib["xmlns"] = "http://www.w3.org/1999/xhtml"
        out_bytes = lxml.html.tostring(tree, encoding="utf-8", method="xml", doctype="<!DOCTYPE html>")
    return out_bytes, True


_RE_TRAILING_EMPTY_P = re.compile(
    r'<p\b[^>]*>[\s\xa0]*(?:&nbsp;[\s\xa0]*|<br\s*/?>[\s\xa0]*)*</p>\s*(?=(?:</(?:div|section)>\s*)*</body>)',
    re.IGNORECASE,
)
_RE_TRAILING_BR = re.compile(
    r'<br\s*/?>\s*(?=(?:</(?:div|section)>\s*)*</body>)',
    re.IGNORECASE,
)
_RE_APOS_CONTRACTIONS = re.compile(
    r'\u2018(em|cause|til|till|bout|round|tis|twas|twere|90s|80s|70s|60s|50s)\b',
    re.IGNORECASE,
)
_RE_PROSE_DOUBLE_HYPHEN = re.compile(
    r'(?<=[a-zA-Z.,!?;:\u2019\'\u201d\)])\s*--\s*(?=[a-zA-Z.,!?;:\u2018\'\u201c\(\[])'
)
_RE_SPACE_TRAILING = re.compile(r'<(i|em|b|strong)\b([^>]*)>([^<]+?)\s+</\1>', re.IGNORECASE)
_RE_SPACE_FIX_TRAILING = re.compile(r'</(i|em|b|strong)>\s+', re.IGNORECASE)
_RE_SPACE_FIX_PUNCT = re.compile(r'</(i|em|b|strong)>\s+([,.;:!?\)\u2019\u201d\]])', re.IGNORECASE)
_RE_SPACE_LEADING = re.compile(r'<(i|em|b|strong)\b([^>]*)>\s+([^<]+?)</\1>', re.IGNORECASE)
_RE_SPACE_FIX_LEADING = re.compile(r'\s+<(i|em|b|strong)\b', re.IGNORECASE)
_RE_SPACE_FIX_OPEN_PUNCT = re.compile(r'([\(\[\u2018\u201c])\s+<(i|em|b|strong)\b', re.IGNORECASE)
_SKIP_RAW_BLOCK_RE = re.compile(r'(<(?:pre|code|style|script)\b[^>]*>.*?</(?:pre|code|style|script)>)', re.IGNORECASE | re.DOTALL)


def clean_trailing_boundary_artifacts(html_text: str) -> str:
    """Purges trailing empty spacer paragraphs and <br/> tags before </body> (POLICY BLANK-1)."""
    while True:
        nxt = _RE_TRAILING_EMPTY_P.sub("", html_text)
        nxt = _RE_TRAILING_BR.sub("", nxt)
        if nxt == html_text:
            break
        html_text = nxt
    return html_text


def polish_subtle_typography(html_text: str) -> str:
    """Normalizes trapped inline tag spaces, inverted contraction apostrophes, and prose '--' (POLICY TXT-06)."""
    if not html_text:
        return html_text

    segments = _SKIP_RAW_BLOCK_RE.split(html_text)
    out_segments: List[str] = []
    for idx, seg in enumerate(segments):
        if idx % 2 == 1:
            # Inside <pre>/<code>/<style>/<script> — leave strictly untouched
            out_segments.append(seg)
            continue
        seg_cur = _RE_SPACE_TRAILING.sub(r'<\1\2>\3</\1> ', seg)
        seg_cur = _RE_SPACE_FIX_TRAILING.sub(r'</\1> ', seg_cur)
        seg_cur = _RE_SPACE_FIX_PUNCT.sub(r'</\1>\2', seg_cur)
        seg_cur = _RE_SPACE_LEADING.sub(r' <\1\2>\3</\1>', seg_cur)
        seg_cur = _RE_SPACE_FIX_LEADING.sub(r' <\1', seg_cur)
        seg_cur = _RE_SPACE_FIX_OPEN_PUNCT.sub(r'\1<\2', seg_cur)

        parts = re.split(r'(<[^>]+>)', seg_cur)
        for p_idx in range(0, len(parts), 2):
            txt = parts[p_idx]
            txt = _RE_APOS_CONTRACTIONS.sub("\u2019\\1", txt)
            txt = _RE_PROSE_DOUBLE_HYPHEN.sub("\u2014", txt)
            parts[p_idx] = txt
        out_segments.append("".join(parts))
    return "".join(out_segments)


# ---------------------------------------------------------------------------
# 6. IMAGE FORENSICS, COV-1 / COV-2 & ILL-1 ENGINE (VIS-01..04)
# ---------------------------------------------------------------------------

def compute_dhash(im: Image.Image, hash_size: int = 8) -> int:
    """Computes a 64-bit difference perceptual hash (dHash) using Pillow + NumPy."""
    gray = im.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    pixels = np.asarray(gray, dtype=np.int16)
    diff = pixels[:, 1:] > pixels[:, :-1]
    bit_val = 0
    for bit in diff.flatten():
        bit_val = (bit_val << 1) | int(bool(bit))
    return bit_val


def dhash_distance(h1: int, h2: int) -> int:
    return (h1 ^ h2).bit_count()


def compute_shannon_entropy(im: Image.Image) -> float:
    """Computes grayscale Shannon entropy (0.0 solid flat color .. 8.0 high texture)."""
    hist = im.convert("L").histogram()
    total = float(sum(hist))
    if total <= 0:
        return 0.0
    entropy = 0.0
    for count in hist:
        if count > 0:
            p = count / total
            entropy -= p * math.log2(p)
    return entropy


def compute_laplacian_variance(im: Image.Image) -> float:
    """Computes discrete Laplacian edge-sharpness variance using pure NumPy."""
    arr = np.asarray(im.convert("L"), dtype=np.float32)
    if arr.shape[0] < 3 or arr.shape[1] < 3:
        return 0.0
    lap = (
        arr[:-2, 1:-1] + arr[2:, 1:-1] + arr[1:-1, :-2] + arr[1:-1, 2:]
        - 4.0 * arr[1:-1, 1:-1]
    )
    return float(np.var(lap))


def compute_mean_rgb(im: Image.Image) -> Tuple[float, float, float]:
    rgb = np.asarray(im.convert("RGB"), dtype=np.float32)
    means = rgb.mean(axis=(0, 1))
    return (float(means[0]), float(means[1]), float(means[2]))


def mean_rgb_delta(c1: Tuple[float, float, float], c2: Tuple[float, float, float]) -> float:
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(c1, c2)) / 3.0)


def analyze_cover_quality(img_bytes: bytes) -> Dict[str, Any]:
    """Analyzes cover resolution, aspect ratio, color space, Shannon entropy, edge sharpness, and dHash."""
    with Image.open(io.BytesIO(img_bytes)) as im:
        w, h = im.size
        mode = im.mode
        fmt = im.format or "UNKNOWN"
        rgb = im.convert("RGB")
        arr = np.asarray(rgb, dtype=np.uint8)
        white_ratio = float(np.mean(np.all(arr >= 245, axis=2)))
        entropy = compute_shannon_entropy(im)
        sharpness = compute_laplacian_variance(im)
        dhash = compute_dhash(im)
        mean_rgb = compute_mean_rgb(im)
        est_quality = estimate_jpeg_quality(im) if fmt == "JPEG" else None

    ratio = w / h if h else 0.0
    is_portrait_2_3 = (0.58 <= ratio <= 0.78)
    is_hd = (w >= 1400 and h >= 2100) or (w >= 1200 and h >= 1800)
    is_clean_srgb = mode in ("RGB", "L")
    return {
        "width": w,
        "height": h,
        "aspect_ratio": round(ratio, 4),
        "mode": mode,
        "format": fmt,
        "bytes": len(img_bytes),
        "white_ratio": round(white_ratio, 4),
        "entropy": round(entropy, 4),
        "laplacian_var": round(sharpness, 2),
        "dhash": dhash,
        "mean_rgb": mean_rgb,
        "est_jpeg_quality": est_quality,
        "is_portrait_2_3": is_portrait_2_3,
        "meets_1400_2100": (w >= 1400 and h >= 2100),
        "is_hd": is_hd,
        "is_clean_srgb": is_clean_srgb,
    }


def evaluate_cover_replacement_cov2(
    current_bytes: Optional[bytes],
    candidate_bytes: bytes,
) -> Tuple[bool, str, Dict[str, Any]]:
    """
    POLICY COV-2 Comparative Placeholder Guard (Fix 1.7):
    Replaces naive '>80% white pixels' heuristics by comparing resolution, Shannon entropy,
    Laplacian sharpness, and perceptual dHash similarity so clean minimalist Penguin-style retail
    covers are preserved while blank/degraded placeholder images are rejected.
    """
    cand = analyze_cover_quality(candidate_bytes)
    if cand["width"] < 600 or cand["height"] < 900:
        return False, f"Candidate resolution too low ({cand['width']}x{cand['height']})", {"candidate": cand}
    if cand["entropy"] < 0.85 and cand["laplacian_var"] < 15.0:
        return False, f"Blank/near-solid placeholder rejected (entropy={cand['entropy']}, lap={cand['laplacian_var']})", {"candidate": cand}
    if not current_bytes:
        return True, "Accepted cleanly (no existing cover)", {"candidate": cand}

    curr = analyze_cover_quality(current_bytes)
    dist = dhash_distance(curr["dhash"], cand["dhash"])
    curr_pixels = curr["width"] * curr["height"]
    cand_pixels = cand["width"] * cand["height"]

    # Reject if candidate is lower resolution AND lower entropy unless upgrading a known near-flat stub
    if cand_pixels < curr_pixels * 0.90 and cand["entropy"] <= curr["entropy"]:
        return False, f"Candidate lower quality than current ({cand['width']}x{cand['height']} vs {curr['width']}x{curr['height']})", {"current": curr, "candidate": cand, "dhash_dist": dist}

    if cand["entropy"] < 1.8 and curr["entropy"] > 3.5:
        return False, f"Likely minimalist placeholder replacing richer artwork (entropy {cand['entropy']} < {curr['entropy']})", {"current": curr, "candidate": cand, "dhash_dist": dist}

    return True, f"Accepted comparative COV-2 upgrade ({curr['width']}x{curr['height']} -> {cand['width']}x{cand['height']}, dHash dist={dist})", {"current": curr, "candidate": cand, "dhash_dist": dist}


def estimate_jpeg_quality(im: Image.Image) -> Optional[int]:
    """Approximates JPEG quality (0-100) from luminance quantization table if embedded."""
    qtables = getattr(im, "quantization", None)
    if not qtables or 0 not in qtables:
        return None
    luma_avg = sum(qtables[0]) / max(1, len(qtables[0]))
    if luma_avg <= 1.5:
        return 98
    if luma_avg <= 3.0:
        return 95
    if luma_avg <= 6.0:
        return 90
    if luma_avg <= 12.0:
        return 82
    return 72


def optimize_png_lossless(png_bytes: bytes) -> Optional[bytes]:
    """Optimizes PNG bytes purely losslessly; returns new bytes only if strictly smaller."""
    with Image.open(io.BytesIO(png_bytes)) as im:
        buf = io.BytesIO()
        im.save(buf, format="PNG", optimize=True)
        opt = buf.getvalue()
    if len(opt) < len(png_bytes):
        return opt
    return None


def optimize_jpeg_if_safe(
    jpg_bytes: bytes,
    allow_lossy: bool = False,
    min_source_quality: int = 91,
    target_quality: int = 88,
) -> Optional[bytes]:
    """
    Fix 1.2: Never lossily re-encodes JPEGs by default.
    Uses `jpegtran -optimize` if present on PATH for strictly lossless Huffman optimization,
    or permits controlled down-compression only when `allow_lossy=True` AND source quality > 90.
    """
    jpegtran = shutil.which("jpegtran")
    if jpegtran:
        with tempfile.TemporaryDirectory(prefix="jtran_") as td:
            in_p = os.path.join(td, "in.jpg")
            out_p = os.path.join(td, "out.jpg")
            with open(in_p, "wb") as f:
                f.write(jpg_bytes)
            proc = subprocess.run([jpegtran, "-optimize", "-copy", "none", "-outfile", out_p, in_p], capture_output=True)
            if proc.returncode == 0 and os.path.isfile(out_p):
                with open(out_p, "rb") as f:
                    opt = f.read()
                if len(opt) < len(jpg_bytes):
                    return opt

    if not allow_lossy:
        return None

    with Image.open(io.BytesIO(jpg_bytes)) as im:
        est_q = estimate_jpeg_quality(im)
        if est_q is None or est_q < min_source_quality:
            return None
        rgb = im.convert("RGB") if im.mode != "RGB" else im
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=target_quality, optimize=True, progressive=True)
        new_bytes = buf.getvalue()
    return new_bytes if len(new_bytes) < len(jpg_bytes) * 0.85 else None


def run_realesrgan_ill1_upscale(
    img_bytes: bytes,
    model_name: str = "realesrgan-x4plus-anime",
    scale: int = 4,
    apply_unsharp: bool = True,
    output_format: str = "png",
    min_sharpness_gain: float = 1.5,
    max_color_delta: float = 18.0,
) -> Tuple[Optional[bytes], Dict[str, Any]]:
    """
    POLICY ILL-1 denoised quality upscaling engine using bundled `realesrgan-ncnn-vulkan.exe`.
    Applies optional `0.3` strength UnsharpMask for line art and rejects any output that fails
    dimension, color-fidelity, or `>= 1.5x` Laplacian sharpness variance gates.
    """
    if not os.path.isfile(BUNDLED_REALESRGAN_EXE):
        return None, {"status": "ERROR", "reason": f"Missing binary: {BUNDLED_REALESRGAN_EXE}"}

    with Image.open(io.BytesIO(img_bytes)) as orig_im:
        orig_w, orig_h = orig_im.size
        orig_lap = compute_laplacian_variance(orig_im)
        orig_rgb = compute_mean_rgb(orig_im)

    with tempfile.TemporaryDirectory(prefix="ill1_") as td:
        in_p = os.path.join(td, "input.png")
        out_p = os.path.join(td, "output.png")
        with Image.open(io.BytesIO(img_bytes)) as im:
            im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB").save(in_p, "PNG")

        cmd = [
            BUNDLED_REALESRGAN_EXE,
            "-i", in_p,
            "-o", out_p,
            "-n", model_name,
            "-s", str(scale),
            "-m", BUNDLED_REALESRGAN_MODELS,
            "-f", "png",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if proc.returncode != 0 or not os.path.isfile(out_p):
            return None, {"status": "FAILED", "reason": proc.stderr.strip() or f"Exit {proc.returncode}"}

        with Image.open(out_p) as up_im:
            if apply_unsharp:
                up_im = up_im.filter(ImageFilter.UnsharpMask(radius=1.0, percent=30, threshold=2))
            up_w, up_h = up_im.size
            up_lap = compute_laplacian_variance(up_im)
            up_rgb = compute_mean_rgb(up_im)

            buf = io.BytesIO()
            fmt_upper = output_format.upper()
            if fmt_upper in ("JPG", "JPEG"):
                up_im.convert("RGB").save(buf, format="JPEG", quality=92, optimize=True)
            else:
                up_im.save(buf, format="PNG", optimize=True)
            out_bytes = buf.getvalue()

        with Image.open(io.BytesIO(img_bytes)) as orig_im2:
            lanczos_ref = orig_im2.convert("RGB").resize((up_w, up_h), Image.Resampling.LANCZOS)
            baseline_lap = compute_laplacian_variance(lanczos_ref)

    color_delta = mean_rgb_delta(orig_rgb, up_rgb)
    sharp_ratio = (up_lap / baseline_lap) if baseline_lap > 0.01 else (up_lap if up_lap > 0 else 1.5)

    metrics = {
        "orig_dims": f"{orig_w}x{orig_h}",
        "new_dims": f"{up_w}x{up_h}",
        "orig_laplacian": round(orig_lap, 2),
        "baseline_lanczos_laplacian": round(baseline_lap, 2),
        "new_laplacian": round(up_lap, 2),
        "sharpness_gain": round(sharp_ratio, 3),
        "color_delta": round(color_delta, 2),
        "model": model_name,
    }

    if up_w <= orig_w or up_h <= orig_h:
        return None, {"status": "REJECTED_DIMS", **metrics}
    if color_delta > max_color_delta:
        return None, {"status": "REJECTED_COLOR_DRIFT", **metrics}
    if orig_lap > 5.0 and sharp_ratio < min_sharpness_gain:
        return None, {"status": "REJECTED_LOW_SHARPNESS_GAIN", **metrics}

    return out_bytes, {"status": "ACCEPTED", **metrics}


# ---------------------------------------------------------------------------
# 7. SELECTIVE READEST PROCESS CONTROL & ATOMIC DUAL-COMMIT SYNC (SYNC-01..03)
# ---------------------------------------------------------------------------

def is_readest_process(name: str, cmdline: Sequence[str]) -> bool:
    """
    Returns True ONLY for Readest.exe and WebView2 workers owned by Readest's EBWebView profile.
    Strictly preserves Teams, Outlook, Windows Widgets, and Beetroot (Fix 1.4).
    """
    low_name = (name or "").lower()
    low_cmd = " ".join(cmdline or []).lower()
    if "beetroot" in low_name or "beetroot" in low_cmd:
        return False
    if "readest" in low_name:
        return True
    if "msedgewebview2" in low_name:
        return ("com.bilingify.readest" in low_cmd) or ("ebwebview" in low_cmd and "readest" in low_cmd)
    return False


def safe_kill_readest_only(wait_sec: float = 0.8) -> List[int]:
    """Terminates ONLY Readest and Readest's own WebView2 child processes via psutil cmdline filter."""
    killed_pids: List[int] = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            name = proc.info.get("name") or ""
            cmdline = proc.info.get("cmdline") or []
            if is_readest_process(name, cmdline):
                proc.kill()
                killed_pids.append(proc.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    if killed_pids:
        time.sleep(wait_sec)
    return killed_pids


def load_library_json(path: Optional[str] = None) -> List[Dict[str, Any]]:
    target = path or READEST_PRIMARY_LIB_JSON
    if not os.path.isfile(target):
        return []
    with open(target, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError(f"Expected JSON list in {target}, found {type(data).__name__}")
    return data


def atomic_dual_commit_library(
    lib_data: List[Dict[str, Any]],
    primary_path: Optional[str] = None,
    mirror_path: Optional[str] = None,
) -> List[str]:
    """
    Atomically commits Readest's library database to BOTH live paths with `.bak` backups (SYNC-02):
    - `%APPDATA%/com.bilingify.readest/Readest/Books/library.json`
    - `%APPDATA%/com.bilingify.readest/Readest/library.json`
    """
    targets = [primary_path or READEST_PRIMARY_LIB_JSON, mirror_path or READEST_MIRROR_LIB_JSON]
    written: List[str] = []
    for tgt in targets:
        atomic_write_json(tgt, lib_data, make_bak=True)
        written.append(tgt)
    return written


def purge_readest_caches(ebwebview_dir: Optional[str] = None) -> List[str]:
    base = ebwebview_dir or READEST_LOCAL_EBWEBVIEW
    default_dir = os.path.join(base, "Default")
    removed: List[str] = []
    for folder in ("Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache"):
        p = os.path.join(default_dir, folder)
        if os.path.exists(p):
            shutil.rmtree(p, ignore_errors=True)
            removed.append(p)
    lockf = os.path.join(base, "lockfile")
    if os.path.exists(lockf):
        try:
            os.remove(lockf)
            removed.append(lockf)
        except OSError:
            pass
    return removed


def relaunch_readest_detached() -> str:
    """Relaunches Readest synchronously (<1s) via Task Scheduler without background daemons."""
    res = subprocess.run(["schtasks", "/run", "/tn", "Readest_Runner"], capture_output=True, text=True)
    if res.returncode == 0:
        return "Task Scheduler Readest_Runner"
    if os.path.isfile(READEST_EXE_PATH):
        DETACHED = 0x00000008
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        subprocess.Popen(
            [READEST_EXE_PATH],
            cwd=os.path.dirname(READEST_EXE_PATH),
            creationflags=DETACHED | CREATE_NEW_PROCESS_GROUP,
            close_fds=True,
        )
        return "Detached Popen Readest.exe"
    return "Skipped (Readest executable not found)"


_XML_BUILTIN_ENTITIES = {"amp", "lt", "gt", "quot", "apos"}
_NAMED_ENTITY_RE = re.compile(r"&([A-Za-z][A-Za-z0-9]+);")
_BARE_AMP_RE = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9A-Fa-f]+);)")
_TAG_ATTR_RE = re.compile(r"""(\s+)([A-Za-z_][\w:.-]*)\s*=\s*("[^"]*"|'[^']*')""")


def _replace_html_entities_numeric(text: str) -> Tuple[str, int]:
    """Replaces non-XML HTML named entities (e.g. &nbsp;, &mdash;) with numeric char refs."""
    import html.entities

    count = 0

    def _sub(m: re.Match) -> str:
        nonlocal count
        name = m.group(1)
        if name in _XML_BUILTIN_ENTITIES:
            return m.group(0)
        cp = html.entities.name2codepoint.get(name)
        if cp is None:
            return m.group(0)
        count += 1
        return f"&#{cp};"

    return _NAMED_ENTITY_RE.sub(_sub, text), count


def _dedup_start_tag_attrs(text: str) -> Tuple[str, int]:
    """Deduplicates repeated attributes on XML/XHTML start tags (preserving first occurrence)."""
    removed = 0

    def _fix_tag(m: re.Match) -> str:
        nonlocal removed
        full = m.group(0)
        seen: set = set()
        parts: List[str] = []
        last = 0
        for am in _TAG_ATTR_RE.finditer(full):
            parts.append(full[last:am.start()])
            attr_name = am.group(2)
            if attr_name in seen:
                removed += 1
            else:
                seen.add(attr_name)
                parts.append(am.group(0))
            last = am.end()
        parts.append(full[last:])
        return "".join(parts)

    fixed = re.sub(r"<[A-Za-z_][\w:.-]*(?:\s+[^<>]*)?>", _fix_tag, text)
    return fixed, removed


def _clean_nav_tree(root: LET._Element) -> int:
    """Repairs invalid nav/toc <ol>/<li> nesting (empty <ol>, <li><span> without <ol>)."""
    fixes = 0
    XHTML = "http://www.w3.org/1999/xhtml"

    def _tag_local(el: LET._Element) -> str:
        return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""

    # Clean empty/invalid nav structures iteratively until stable
    while True:
        pass_fixes = 0
        for li in list(root.xpath(".//*[local-name()='nav']//*[local-name()='li']")):
            if li.getparent() is None:
                continue
            children = [c for c in li if isinstance(c.tag, str)]
            has_a = any(_tag_local(c) == "a" for c in children)
            has_span = any(_tag_local(c) == "span" for c in children)
            has_ol = any(_tag_local(c) == "ol" for c in children)
            if not has_a and not has_ol:
                li.getparent().remove(li)
                pass_fixes += 1
            elif has_ol and not has_a and not has_span:
                span = LET.Element(f"{{{XHTML}}}span")
                label = (li.text or "").strip() or "Section"
                li.text = None
                span.text = label
                li.insert(0, span)
                pass_fixes += 1

        for ol in list(root.xpath(".//*[local-name()='nav']//*[local-name()='ol']")):
            if ol.getparent() is None:
                continue
            has_li = any(_tag_local(c) == "li" for c in ol if isinstance(c.tag, str))
            if not has_li:
                ol.getparent().remove(ol)
                pass_fixes += 1

        if not pass_fixes:
            break
        fixes += pass_fixes

    for nav in list(root.xpath(".//*[local-name()='nav']")):
        if nav.getparent() is None:
            continue
        if not nav.xpath(".//*[local-name()='ol']//*[local-name()='li']"):
            if (nav.attrib.get(f"{{{EPUB_NS}}}type") or nav.attrib.get("type") or "").strip().lower() != "toc":
                nav.getparent().remove(nav)
                fixes += 1
    return fixes


def repair_xhtml_and_nav_bytes(raw_bytes: bytes, is_nav: bool = False) -> Tuple[bytes, List[str]]:
    """Repairs malformed XHTML/XML entities, truncated footnote tags, broken end-tags, and EPUB3 nav <ol>/<li>."""
    notes: List[str] = []
    text = raw_bytes.decode("utf-8", errors="ignore")
    orig_text = text

    if "< id=\"footnote-" in text or "< id='footnote-" in text:
        text, n_fn = re.subn(r"<(\s+id=[\"']footnote-[^>]*>)", r"<aside\1", text)
        if n_fn:
            notes.append(f"Restored {n_fn} truncated <aside id='footnote-...'> tag(s)")

    if re.search(r"<body[^>]*>.*<html>\s*<head>\s*</head>\s*<body>", text, re.S | re.I):
        text = re.sub(r"(?is)<html>\s*<head>\s*</head>\s*<body>", "", text)
        notes.append("Removed stray nested <html><head></head><body> wrapper inside body")

    if "mbp:pagebreak" in text:
        text = re.sub(r"</mbp:pagebreak\s*>", "", text, flags=re.I)
        text, n_mbp = re.subn(r"<mbp:pagebreak\b[^>]*/?>", '<div class="mbp-pagebreak" style="page-break-before: always;"/>', text, flags=re.I)
        if n_mbp:
            notes.append(f"Converted {n_mbp} <mbp:pagebreak> tag(s) to standard XHTML")

    text, n_ent = _replace_html_entities_numeric(text)
    if n_ent:
        notes.append(f"Converted {n_ent} HTML named entity(ies) to numeric XML char refs")

    if _BARE_AMP_RE.search(text):
        text, n_amp = _BARE_AMP_RE.subn("&amp;", text)
        if n_amp:
            notes.append(f"Escaped {n_amp} bare '&' character(s)")

    text, n_dup_attr = _dedup_start_tag_attrs(text)
    if n_dup_attr:
        notes.append(f"Removed {n_dup_attr} duplicate XML attribute(s)")

    data = text.encode("utf-8")
    root = None
    try:
        root = LET.fromstring(data, parser=LET.XMLParser(resolve_entities=False))
    except LET.XMLSyntaxError:
        rec = LET.fromstring(data, parser=LET.XMLParser(recover=True, resolve_entities=False))
        # Relocate or drop stray trailing siblings accidentally placed after </body> during recovery
        body = rec.find(".//{http://www.w3.org/1999/xhtml}body")
        if body is None:
            body = rec.find(".//body")
        if body is not None and body.getparent() is rec:
            for sib in list(rec):
                if sib is body:
                    continue
                lname = sib.tag.rsplit("}", 1)[-1] if isinstance(sib.tag, str) else ""
                if lname in ("head",):
                    continue
                rec.remove(sib)
                if "".join(sib.itertext()).strip():
                    body.append(sib)
        root = rec
        data = serialize_xml_bytes(root)
        # Ensure recovered bytes strictly parse cleanly; strip unresolved foreign prefix if needed
        try:
            root = LET.fromstring(data, parser=LET.XMLParser(resolve_entities=False))
        except LET.XMLSyntaxError:
            fixed_str = re.sub(r"<(/?)[A-Za-z_][\w-]*:([A-Za-z_][\w-]*)", lambda m: f"<{m.group(1)}{m.group(2)}" if m.group(0).split(":", 1)[0].lstrip("</") not in ("epub", "svg", "xlink", "math", "m", "xml") else m.group(0), data.decode("utf-8", "ignore"))
            data = fixed_str.encode("utf-8")
            root = LET.fromstring(data, parser=LET.XMLParser(recover=True, resolve_entities=False))
            data = serialize_xml_bytes(root)
        notes.append("Recovered malformed XHTML structure via balanced XML repair")

    if is_nav and root is not None:
        nav_fixes = _clean_nav_tree(root)
        if nav_fixes:
            data = serialize_xml_bytes(root)
            notes.append(f"Cleaned {nav_fixes} invalid nav <ol>/<li> node(s)")
    elif notes and text != orig_text and "Recovered malformed XHTML structure" not in " ".join(notes):
        data = text.encode("utf-8")

    return data, notes

