#!/usr/bin/env python3
"""
09_readest_sync_and_metadata.py — Layer 4 & 5 (LIB-01..02, SYNC-01..03):
Targeted Readest Metadata Extraction, Dual-Commit Sync & Selective Cache Refresh.

Fixes applied:
- Fix 1.4: Uses `epub_core.safe_kill_readest_only()` (`psutil` cmdline filtering) instead of
  terminating unrelated `msedgewebview2.exe` processes (Teams, Outlook, Widgets, Beetroot).
- Fix 1.8: Uses `fast_content_hash()` rather than mtime/size-only comparison for roaming EPUB copies.
- Fix 1.9: Computes `max(1, round(wordCount / 215))` ONLY as an initial fallback page total when
  Readest has not yet recorded real pagination (`progress[1] <= 1`); strictly preserves recorded
  user reading progress and recorded pagination totals on already-opened books.
- Dual-Commit Protocol: Atomically commits BOTH `Readest/Books/library.json` and `Readest/library.json`
  with `.bak` backups.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import sys
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core

_TAG_STRIP_RE = re.compile(r"<[^>]+>")


def compute_book_hash(file_path: str) -> str:
    return hashlib.md5(os.path.normpath(file_path).lower().encode("utf-8")).hexdigest()


def extract_epub_metadata(epub_path: str) -> Dict[str, Any]:
    """Reads Dublin Core metadata, series grouping, word count, and cover artwork via lxml."""
    abs_epub = os.path.abspath(epub_path)
    fallback_title = os.path.splitext(os.path.basename(abs_epub))[0]
    info: Dict[str, Any] = {
        "title": fallback_title,
        "author": "Unknown Author",
        "language": "en",
        "description": "",
        "publisher": "",
        "published": "",
        "identifier": "",
        "subjects": [],
        "series": None,
        "seriesIndex": None,
        "wordCount": 0,
        "estTotalPages": 1,
        "coverBytes": None,
    }

    with zipfile.ZipFile(abs_epub, "r") as zf:
        opf_rel = epub_core.find_opf_in_zip(zf)
        if not opf_rel:
            return info
        opf_dir = posixpath.dirname(opf_rel)
        opf_root = epub_core.parse_xml_bytes(zf.read(opf_rel), recover=True)

        dc_ns = f"{{{epub_core.DC_NS}}}"
        t_el = opf_root.find(f".//{dc_ns}title")
        l_el = opf_root.find(f".//{dc_ns}language")
        d_el = opf_root.find(f".//{dc_ns}description")
        p_el = opf_root.find(f".//{dc_ns}publisher")
        dt_el = opf_root.find(f".//{dc_ns}date")
        id_el = epub_core.get_primary_identifier(opf_root)

        if t_el is not None and (t_el.text or "").strip():
            info["title"] = t_el.text.strip()
        info["author"] = epub_core.get_primary_author(opf_root)
        if l_el is not None and (l_el.text or "").strip():
            info["language"] = l_el.text.strip()
        if d_el is not None and (d_el.text or "").strip():
            info["description"] = re.sub(r"\s+", " ", _TAG_STRIP_RE.sub(" ", d_el.text)).strip()
        if p_el is not None and (p_el.text or "").strip():
            info["publisher"] = p_el.text.strip()
        if dt_el is not None and (dt_el.text or "").strip():
            info["published"] = dt_el.text.strip()[:10]
        if id_el:
            info["identifier"] = id_el

        subjects = [(s.text or "").strip() for s in opf_root.findall(f".//{dc_ns}subject") if (s.text or "").strip()]
        info["subjects"] = list(dict.fromkeys(subjects))

        for meta in opf_root.findall(".//{*}meta"):
            name = meta.attrib.get("name", "")
            prop = meta.attrib.get("property", "")
            if name == "calibre:series" and (meta.attrib.get("content") or "").strip():
                info["series"] = meta.attrib["content"].strip()
            elif name == "calibre:series_index" and (meta.attrib.get("content") or "").strip():
                try:
                    val = float(meta.attrib["content"])
                    info["seriesIndex"] = int(val) if val.is_integer() else val
                except ValueError:
                    pass
            elif prop == "belongs-to-collection" and (meta.text or "").strip() and not info["series"]:
                info["series"] = meta.text.strip()
            elif prop == "group-position" and (meta.text or "").strip() and info["seriesIndex"] is None:
                try:
                    val = float(meta.text.strip())
                    info["seriesIndex"] = int(val) if val.is_integer() else val
                except ValueError:
                    pass

        # Resolve cover image href
        cover_id = None
        for meta in opf_root.findall(".//{*}meta"):
            if meta.attrib.get("name") == "cover":
                cover_id = meta.attrib.get("content")
                break
        cover_href = None
        for item in opf_root.findall(".//{*}manifest/{*}item"):
            props = item.attrib.get("properties", "")
            if "cover-image" in props.split() or (cover_id and item.attrib.get("id") == cover_id):
                cover_href = item.attrib.get("href")
                if "cover-image" in props.split():
                    break
        if cover_href:
            cover_rel = posixpath.normpath(posixpath.join(opf_dir, cover_href)) if opf_dir else posixpath.normpath(cover_href)
            if cover_rel in zf.namelist():
                info["coverBytes"] = zf.read(cover_rel)

        # Fallback word count estimate (used ONLY when Readest lacks recorded pagination, Fix 1.9)
        wc = 0
        for name in zf.namelist():
            if name.lower().endswith((".xhtml", ".html", ".htm")):
                raw = zf.read(name).decode("utf-8", errors="ignore")
                plain = _TAG_STRIP_RE.sub(" ", raw)
                wc += len(plain.split())
        info["wordCount"] = wc
        info["estTotalPages"] = max(1, round(wc / 215))

    return info


def derive_group_name(epub_path: str, collection_root: str = epub_core.COLLECTION_ROOT) -> str:
    """Derives clean Author/Series or Author/Series/Novellas & Side Stories shelf group."""
    abs_ep = os.path.abspath(epub_path)
    abs_root = os.path.abspath(collection_root)
    try:
        rel_dir = os.path.dirname(os.path.relpath(abs_ep, abs_root))
    except ValueError:
        rel_dir = os.path.basename(os.path.dirname(abs_ep))
    norm = rel_dir.replace("\\", "/").strip("/")
    return norm or "Library"


def _save_512px_thumbnails(
    cover_bytes: bytes,
    out_dir: str,
    book_hash: str,
    cover_hash: Optional[str] = None,
) -> str:
    os.makedirs(out_dir, exist_ok=True)
    cov_h = cover_hash if (isinstance(cover_hash, str) and re.fullmatch(r"[0-9a-f]{32}", cover_hash)) else epub_core.compute_readest_partial_md5_bytes(cover_bytes)
    # Purge any stale hashed variants for this book_hash before writing fresh thumbnails
    prefix = f"{book_hash}-"
    for existing_fn in os.listdir(out_dir):
        if existing_fn.startswith(prefix) and existing_fn.lower().endswith(".jpg"):
            try:
                os.remove(os.path.join(out_dir, existing_fn))
            except OSError:
                pass
    with Image.open(io.BytesIO(cover_bytes)) as im:
        rgb = im.convert("RGB")
        rgb.thumbnail((512, 512), Image.Resampling.LANCZOS)
        for suffix in (f"{book_hash}.jpg", f"{book_hash}-legacy.jpg", f"{book_hash}-{cov_h}.jpg"):
            rgb.save(os.path.join(out_dir, suffix), format="JPEG", quality=95)
    return cov_h


def sync_books_to_readest(
    epub_paths: Sequence[str],
    primary_lib_path: Optional[str] = None,
    mirror_lib_path: Optional[str] = None,
    books_dir: Optional[str] = None,
    thumbs_dir: Optional[str] = None,
    ebwebview_dir: Optional[str] = None,
    collection_root: str = epub_core.COLLECTION_ROOT,
    skip_process_control: bool = False,
    dry_run: bool = False,
    force_epub_metadata: bool = False,
    refresh_thumbs: bool = True,
) -> Dict[str, Any]:
    """
    Executes the Atomic Targeted Sync Engine across specific EPUB files without triggering
    full-library rebuilds or killing non-Readest WebView2 apps.
    """
    p_lib = primary_lib_path or epub_core.READEST_PRIMARY_LIB_JSON
    m_lib = mirror_lib_path or epub_core.READEST_MIRROR_LIB_JSON
    r_books_dir = books_dir or os.path.dirname(p_lib)
    t_dir = thumbs_dir or epub_core.READEST_LOCAL_THUMBS

    lib_data = epub_core.load_library_json(p_lib)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    # Map normalized filePath -> existing active hash (prefer MD5 hash if multiple exist)
    existing_hash_by_fp: Dict[str, str] = {}
    for entry in lib_data:
        if not isinstance(entry, dict) or entry.get("deletedAt") or not entry.get("filePath") or not entry.get("hash"):
            continue
        nf = os.path.normpath(entry["filePath"]).lower()
        md5_h = compute_book_hash(entry["filePath"])
        if nf not in existing_hash_by_fp or entry["hash"] == md5_h:
            existing_hash_by_fp[nf] = entry["hash"]

    # Phase 1: Offline Pre-Staging in memory
    staged: List[Tuple[str, str, Dict[str, Any]]] = []
    for ep in epub_paths:
        abs_ep = os.path.abspath(ep)
        if not os.path.isfile(abs_ep):
            continue
        nf = os.path.normpath(abs_ep).lower()
        b_hash = existing_hash_by_fp.get(nf) or compute_book_hash(abs_ep)
        meta = extract_epub_metadata(abs_ep)
        staged.append((abs_ep, b_hash, meta))

    if not staged:
        return {"status": "NO_OP", "synced": 0}

    # Deduplicate existing entries by normalized filePath or hash, preserving furthest progress
    by_hash: Dict[str, Dict[str, Any]] = {}
    for entry in lib_data:
        if not isinstance(entry, dict):
            continue
        eh = entry.get("hash") or (compute_book_hash(entry["filePath"]) if entry.get("filePath") else None)
        if not eh:
            continue
        fp = entry.get("filePath") or ""
        # Merge furthest progress if duplicate hash encountered
        prev = by_hash.get(eh)
        if prev:
            p_curr = (prev.get("progress") or [1, 1])[0]
            e_curr = (entry.get("progress") or [1, 1])[0]
            if e_curr > p_curr:
                prev["progress"] = entry.get("progress")
            if fp and os.path.isfile(fp) and not (prev.get("filePath") and os.path.isfile(prev["filePath"])):
                prev["filePath"] = fp
        else:
            by_hash[eh] = entry

    # Build canonical groupId map per groupName (prefer existing 7-char MD5 hex id if present, else MD5[:7])
    _MD5_7_RE = re.compile(r"^[0-9a-f]{7}$")
    canonical_gid_by_group: Dict[str, str] = {}
    for entry in lib_data:
        if not isinstance(entry, dict) or entry.get("deletedAt"):
            continue
        gn = (entry.get("groupName") or "").strip()
        gid = (entry.get("groupId") or "").strip()
        if not gn or not gid:
            continue
        if gn not in canonical_gid_by_group or (_MD5_7_RE.match(gid) and not _MD5_7_RE.match(canonical_gid_by_group[gn])):
            canonical_gid_by_group[gn] = gid

    synced_titles: List[str] = []
    for abs_ep, b_hash, meta in staged:
        existing = by_hash.get(b_hash, {})
        existing_prog = existing.get("progress") if isinstance(existing.get("progress"), list) else [1, 1]
        cur_page = existing_prog[0] if len(existing_prog) >= 1 and isinstance(existing_prog[0], (int, float)) else 1
        rec_total = existing_prog[1] if len(existing_prog) >= 2 and isinstance(existing_prog[1], (int, float)) else 1
        # Fix 1.9: preserve Readest's real recorded pagination if > 1; else fallback to wc/215
        final_total = rec_total if rec_total > 1 else meta["estTotalPages"]
        final_cur = min(cur_page, final_total) if final_total > 0 else cur_page

        group_name = existing.get("groupName") or derive_group_name(abs_ep, collection_root=collection_root)
        group_id = canonical_gid_by_group.get(group_name) or hashlib.md5(group_name.encode("utf-8")).hexdigest()[:7]
        canonical_gid_by_group.setdefault(group_name, group_id)
        # Strict Tag Isolation: author, series (if present), book subjects, and publisher only
        tags: List[str] = [meta["author"]]
        if meta["series"]:
            tags.append(meta["series"])
        for subj in meta["subjects"]:
            if subj not in tags:
                tags.append(subj)
        if meta["publisher"] and meta["publisher"] not in tags:
            tags.append(meta["publisher"])
        existing_tags = [t for t in (existing.get("tags") or []) if isinstance(t, str) and t.strip() and t != "Old"]
        if force_epub_metadata:
            final_tags = tags
        elif len(existing_tags) >= len(tags):
            final_tags = existing_tags
        elif existing_tags:
            final_tags = list(dict.fromkeys(existing_tags + tags))
        else:
            final_tags = tags

        ex_meta = existing.get("metadata") if isinstance(existing.get("metadata"), dict) else {}
        if force_epub_metadata:
            final_author = (
                meta["author"]
                if meta["author"] and meta["author"] != "Unknown Author"
                else (existing.get("author") or ex_meta.get("author") or "Unknown Author")
            )
            final_desc = meta["description"] or existing.get("description") or ex_meta.get("description")
            final_pub = meta["publisher"] or existing.get("publisher") or ex_meta.get("publisher")
            final_date = meta["published"] or existing.get("published") or ex_meta.get("published")
            final_id = meta["identifier"] or ex_meta.get("identifier") or None
            final_isbn = (meta["identifier"] if meta["identifier"].replace("-", "").isdigit() else None) or ex_meta.get("isbn") or None
            final_series = meta["series"] if meta["series"] is not None else ex_meta.get("series")
            final_series_idx = meta["seriesIndex"] if meta["seriesIndex"] is not None else ex_meta.get("seriesIndex")
            final_subj = meta["subjects"] or ex_meta.get("subject")
        else:
            final_author = existing.get("author") or ex_meta.get("author") or meta["author"]
            final_desc = existing.get("description") or ex_meta.get("description") or meta["description"]
            final_pub = existing.get("publisher") or ex_meta.get("publisher") or meta["publisher"]
            final_date = existing.get("published") or ex_meta.get("published") or meta["published"]
            final_id = ex_meta.get("identifier") or (meta["identifier"] or None)
            final_isbn = ex_meta.get("isbn") or (meta["identifier"] if meta["identifier"].replace("-", "").isdigit() else None)
            final_series = ex_meta.get("series") if ex_meta.get("series") is not None else meta["series"]
            final_series_idx = ex_meta.get("seriesIndex") if ex_meta.get("seriesIndex") is not None else meta["seriesIndex"]
            final_subj = ex_meta.get("subject") or meta["subjects"]

        updated_entry: Dict[str, Any] = dict(existing)
        updated_entry.update({
            "hash": b_hash,
            "title": existing.get("title") or meta["title"],
            "author": final_author,
            "groupName": group_name,
            "groupId": group_id,
            "filePath": abs_ep,
            "format": "EPUB",
            "primaryLanguage": existing.get("primaryLanguage") or meta["language"] or "en",
            "progress": [final_cur, final_total],
            "tags": final_tags,
            "description": final_desc,
            "publisher": final_pub,
            "published": final_date,
            "updatedAt": now_ms,
            "metadata": {
                **ex_meta,
                "title": ex_meta.get("title") or meta["title"],
                "author": final_author if force_epub_metadata else (ex_meta.get("author") or final_author),
                "wordCount": meta["wordCount"],
                "language": ex_meta.get("language") or meta["language"] or "en",
                "description": final_desc,
                "publisher": final_pub,
                "published": final_date,
                "identifier": final_id,
                "isbn": final_isbn,
                "series": final_series,
                "seriesIndex": final_series_idx,
                "subject": final_subj,
            },
        })
        cover_png_bytes = None
        if meta["coverBytes"]:
            cover_png_bytes = epub_core.normalize_cover_png_bytes(meta["coverBytes"])
            meta["coverPngBytes"] = cover_png_bytes
            updated_entry["coverHash"] = epub_core.compute_readest_partial_md5_bytes(cover_png_bytes)
            updated_entry["coverUpdatedAt"] = now_ms
        by_hash[b_hash] = updated_entry
        synced_titles.append(meta["title"])

    # Drop ghost entries whose external filePath no longer exists on disk (preserve tombstones & internal-only entries)
    cleaned_lib: List[Dict[str, Any]] = []
    pruned_ghost_hashes: List[str] = []
    for eh, entry in by_hash.items():
        fp = entry.get("filePath")
        roam_dir = os.path.join(r_books_dir, eh)
        has_live_file = bool(fp and os.path.isfile(fp))
        has_internal_only = bool((not fp) and os.path.isdir(roam_dir))
        is_tombstone = entry.get("deletedAt") is not None
        if has_live_file or has_internal_only or is_tombstone:
            cleaned_lib.append(entry)
        else:
            pruned_ghost_hashes.append(eh)

    result: Dict[str, Any] = {
        "status": "DRY_RUN" if dry_run else "SYNCED",
        "synced": len(synced_titles),
        "titles": synced_titles,
        "pruned_ghosts": len(pruned_ghost_hashes),
        "total_entries": len(cleaned_lib),
    }
    if dry_run:
        return result

    # Phase 2: Atomic Single-Restart Deployment
    if not skip_process_control:
        result["killed_pids"] = epub_core.safe_kill_readest_only()

    for gh in pruned_ghost_hashes:
        g_dir = os.path.join(r_books_dir, gh)
        if os.path.isdir(g_dir):
            shutil.rmtree(g_dir, ignore_errors=True)
        if os.path.isdir(t_dir):
            for fn in os.listdir(t_dir):
                if fn.startswith(gh) and fn.lower().endswith(".jpg"):
                    try:
                        os.remove(os.path.join(t_dir, fn))
                    except OSError:
                        pass

    src_hashes: Dict[str, str] = {}
    for abs_ep, b_hash, meta in staged:
        src_hashes[b_hash] = epub_core.fast_content_hash(abs_ep)
        book_dir = os.path.join(r_books_dir, b_hash)
        os.makedirs(book_dir, exist_ok=True)
        epub_fn = os.path.basename(abs_ep)
        dest_epub = os.path.join(book_dir, epub_fn)

        # Clean stray alternate filenames and stale nav.json
        for existing_fn in os.listdir(book_dir):
            if existing_fn == "nav.json" or (existing_fn.lower().endswith(".epub") and existing_fn != epub_fn):
                try:
                    os.remove(os.path.join(book_dir, existing_fn))
                except OSError:
                    pass

        # Fix 1.8: copy if missing or fast_content_hash differs
        if not os.path.isfile(dest_epub) or epub_core.fast_content_hash(dest_epub) != src_hashes[b_hash]:
            shutil.copy2(abs_ep, dest_epub)

        group_name_cfg = by_hash[b_hash]["groupName"] if b_hash in by_hash else derive_group_name(abs_ep, collection_root=collection_root)
        cfg_entry = by_hash.get(b_hash, {})
        cfg_path = os.path.join(book_dir, "config.json")
        cfg_obj: Dict[str, Any] = {}
        if os.path.isfile(cfg_path):
            try:
                with open(cfg_path, "r", encoding="utf-8") as cf:
                    loaded_cfg = json.load(cf)
                if isinstance(loaded_cfg, dict):
                    cfg_obj = loaded_cfg
            except Exception:
                cfg_obj = {}
        cfg_obj.setdefault("schemaVersion", 3)
        cfg_obj.setdefault("updatedAt", 0)
        cfg_obj.update({
            "title": cfg_entry.get("title") or meta["title"],
            "author": cfg_entry.get("author") or meta["author"],
            "hash": b_hash,
            "group": cfg_entry.get("groupName") or group_name_cfg,
        })
        epub_core.atomic_write_json(cfg_path, cfg_obj, make_bak=False)

        if meta["coverBytes"] and refresh_thumbs:
            cover_png_path = os.path.join(book_dir, "cover.png")
            cover_png_bytes = meta.get("coverPngBytes") or epub_core.normalize_cover_png_bytes(meta["coverBytes"])
            epub_core.atomic_write_bytes(cover_png_path, cover_png_bytes)
            _save_512px_thumbnails(cover_png_bytes, t_dir, b_hash, cover_hash=cfg_entry.get("coverHash"))

    result["committed_paths"] = epub_core.atomic_dual_commit_library(
        cleaned_lib,
        primary_path=p_lib,
        mirror_path=m_lib,
    )

    if not skip_process_control:
        result["purged_caches"] = epub_core.purge_readest_caches(ebwebview_dir)
        result["launch_method"] = epub_core.relaunch_readest_detached()

    epub_core.ensure_windows_thumbnail_provider_registration()
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="SYNC-01..03 Targeted Readest Fast Sync")
    parser.add_argument("epubs", nargs="+", help="Specific modified .epub file path(s) to sync")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-restart", action="store_true", help="Skip killing/relaunching Readest")
    parser.add_argument("--force-epub-metadata", action="store_true", help="Overwrite existing metadata/tags in library.json with EPUB OPF metadata")
    args = parser.parse_args()

    res = sync_books_to_readest(
        args.epubs,
        skip_process_control=args.no_restart,
        dry_run=args.dry_run,
        force_epub_metadata=args.force_epub_metadata,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
