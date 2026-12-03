#!/usr/bin/env python3
"""
manage_backups.py: Singular 3-File Backup Manager for the E-Book Collection.

Maintains strictly three backup artifacts inside __Backups__/:
  1. library_books_backup.zip         - All active EPUBs at collection-relative paths
  2. library_code_and_docs_backup.zip - All __Scripts__ source/tests/profiles/reports,
                                        __Notes__, __AI_Playground__ docs, .gitignore,
                                        and a fresh git_repository.bundle
  3. backup_manifest.json             - Unified tracking database (per-book SHA-256,
                                        Readest library.json snapshot, catalog metadata,
                                        archive hashes, and append-only update history)

Reuses epub_core helpers for SHA-256 hashing, atomic JSON writes, profiles, and Readest state.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core  # noqa: E402

BOOKS_ZIP_NAME = "library_books_backup.zip"
CODE_ZIP_NAME = "library_code_and_docs_backup.zip"
MANIFEST_NAME = "backup_manifest.json"
SANCTIONED_BACKUP_FILES = {BOOKS_ZIP_NAME, CODE_ZIP_NAME, MANIFEST_NAME}

CODE_EXCLUDED_DIRS = {"__pycache__", "tools", "epubcheck-5.4.0", ".git", "node_modules"}
CODE_EXCLUDED_EXTS = {".pyc", ".pyo", ".tmp", ".bak"}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_skipped_scan_dir(dirname: str) -> bool:
    return (
        dirname.startswith("__")
        or dirname.startswith("_DELETION")
        or dirname in {".git", "Covers", "backups"}
    )


def discover_collection_epubs(collection_root: str) -> List[str]:
    """Finds all active .epub files in the collection, skipping internal __*__ and staging dirs."""
    epubs: List[str] = []
    abs_root = os.path.abspath(collection_root)
    for root, dirs, files in os.walk(abs_root):
        dirs[:] = sorted(
            d for d in dirs
            if not _is_skipped_scan_dir(d) and not d.endswith("_originals")
        )
        for fn in sorted(files):
            if fn.lower().endswith(".epub"):
                epubs.append(os.path.join(root, fn))
    return epubs


def discover_originals_dirs(collection_root: str) -> List[str]:
    """Finds all sibling <book>_originals backup folders in the collection."""
    found: List[str] = []
    abs_root = os.path.abspath(collection_root)
    for root, dirs, _ in os.walk(abs_root):
        kept: List[str] = []
        for d in sorted(dirs):
            if _is_skipped_scan_dir(d):
                continue
            if d.endswith("_originals"):
                found.append(os.path.join(root, d))
            else:
                kept.append(d)
        dirs[:] = kept
    return found


def _rel_posix(path: str, base_root: str) -> str:
    return os.path.relpath(os.path.abspath(path), os.path.abspath(base_root)).replace("\\", "/")


def _inspect_epub_quick(abs_ep: str, collection_root: str) -> Dict[str, Any]:
    """Collects deterministic metadata + SHA-256 for manifest tracking."""
    st = os.stat(abs_ep)
    sha256 = epub_core.compute_sha256_file(abs_ep) or ""
    profile_id = "PRO-DEFAULT"
    immune = False
    immune_reason = ""
    title = os.path.splitext(os.path.basename(abs_ep))[0]
    try:
        with zipfile.ZipFile(abs_ep, "r") as zf:
            opf_rel = epub_core.find_opf_in_zip(zf)
            if opf_rel:
                opf_root = epub_core.parse_xml_bytes(zf.read(opf_rel), recover=True)
                dc_ns = f"{{{epub_core.DC_NS}}}"
                t_el = opf_root.find(f".//{dc_ns}title")
                p_el = opf_root.find(f".//{dc_ns}publisher")
                if t_el is not None and (t_el.text or "").strip():
                    title = (t_el.text or "").strip()
                publisher = (p_el.text or "").strip() if p_el is not None and p_el.text else ""
                tags = [(s.text or "").strip() for s in opf_root.findall(f".//{dc_ns}subject") if (s.text or "").strip()]
                prof = epub_core.resolve_book_profile(file_path=abs_ep, publisher=publisher, tags=tags)
                profile_id = prof.get("profile_id", "PRO-DEFAULT")
                immune, immune_reason = epub_core.is_illustration_immune(
                    file_path=abs_ep,
                    publisher=publisher,
                    title=title,
                    profile=prof,
                )
    except Exception:
        pass
    return {
        "rel_path": _rel_posix(abs_ep, collection_root),
        "title": title,
        "size_bytes": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "sha256": sha256,
        "profile": profile_id,
        "gov04_immune": bool(immune),
        "gov04_reason": immune_reason,
    }


def _stream_copy_zip_entry(src_zf: zipfile.ZipFile, src_name: str, dst_zf: zipfile.ZipFile) -> None:
    """Copies an uncompressed entry cleanly without recompression overhead."""
    info = src_zf.getinfo(src_name)
    new_info = zipfile.ZipInfo(filename=info.filename, date_time=info.date_time)
    new_info.compress_type = zipfile.ZIP_STORED
    new_info.external_attr = info.external_attr
    with src_zf.open(info, "r") as src_f:
        with dst_zf.open(new_info, "w", force_zip64=True) as dst_f:
            shutil.copyfileobj(src_f, dst_f, length=4 * 1024 * 1024)


def _write_disk_file_to_zip(dst_zf: zipfile.ZipFile, abs_path: str, arcname: str) -> None:
    """Streams an EPUB from disk into ZIP_STORED using ZIP64 support when needed."""
    st = os.stat(abs_path)
    mtime = datetime.fromtimestamp(st.st_mtime)
    info = zipfile.ZipInfo(
        filename=arcname,
        date_time=(mtime.year, mtime.month, mtime.day, mtime.hour, mtime.minute, mtime.second),
    )
    info.compress_type = zipfile.ZIP_STORED
    with open(abs_path, "rb") as src_f:
        with dst_zf.open(info, "w", force_zip64=True) as dst_f:
            shutil.copyfileobj(src_f, dst_f, length=4 * 1024 * 1024)


def _verify_zip(zip_path: str) -> Tuple[bool, Optional[str]]:
    with zipfile.ZipFile(zip_path, "r") as zf:
        bad = zf.testzip()
        return (bad is None, bad)


def build_books_zip(
    collection_root: str,
    books_zip_path: str,
    prev_books_meta: Optional[Dict[str, Dict[str, Any]]] = None,
    force_full: bool = False,
    target_rel_paths: Optional[Sequence[str]] = None,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, List[str]]]:
    """Builds or incrementally updates library_books_backup.zip atomically."""
    abs_root = os.path.abspath(collection_root)
    epubs = discover_collection_epubs(abs_root)
    target_set = set(target_rel_paths) if target_rel_paths else None
    prev_meta = prev_books_meta or {}

    can_incremental = (
        not force_full
        and os.path.isfile(books_zip_path)
        and bool(prev_meta)
    )
    existing_zip_names: set = set()
    if can_incremental:
        try:
            with zipfile.ZipFile(books_zip_path, "r") as zchk:
                existing_zip_names = set(zchk.namelist())
        except Exception:
            can_incremental = False

    current_meta: Dict[str, Dict[str, Any]] = {}
    added: List[str] = []
    updated: List[str] = []
    unchanged: List[str] = []

    for abs_ep in epubs:
        rel = _rel_posix(abs_ep, abs_root)
        st = os.stat(abs_ep)
        old = prev_meta.get(rel)
        reusable = (
            can_incremental
            and old is not None
            and rel in existing_zip_names
            and old.get("size_bytes") == st.st_size
            and old.get("mtime_ns") == st.st_mtime_ns
            and (target_set is None or rel not in target_set)
        )
        if reusable:
            current_meta[rel] = dict(old)
            unchanged.append(rel)
            continue

        info = _inspect_epub_quick(abs_ep, abs_root)
        current_meta[rel] = info
        if old is None or rel not in existing_zip_names:
            added.append(rel)
        elif old.get("sha256") != info["sha256"] or target_set is not None:
            updated.append(rel)
        else:
            # Same bytes, updated timestamp: still track updated mtime, keep zip copy
            unchanged.append(rel)

    removed = sorted(set(prev_meta.keys()) - set(current_meta.keys()))
    needs_rewrite = force_full or not os.path.isfile(books_zip_path) or bool(added or updated or removed)

    os.makedirs(os.path.dirname(os.path.abspath(books_zip_path)), exist_ok=True)
    if needs_rewrite:
        tmp_zip = f"{books_zip_path}.tmp_{os.getpid()}"
        try:
            src_zf = zipfile.ZipFile(books_zip_path, "r") if (can_incremental and unchanged) else None
            try:
                with zipfile.ZipFile(tmp_zip, "w", allowZip64=True) as dst_zf:
                    for rel in sorted(current_meta.keys()):
                        if src_zf is not None and rel in unchanged and rel not in added and rel not in updated:
                            _stream_copy_zip_entry(src_zf, rel, dst_zf)
                        else:
                            abs_ep = os.path.join(abs_root, rel.replace("/", os.sep))
                            _write_disk_file_to_zip(dst_zf, abs_ep, rel)
            finally:
                if src_zf is not None:
                    src_zf.close()

            ok, bad = _verify_zip(tmp_zip)
            if not ok:
                raise RuntimeError(f"Books backup ZIP integrity check failed on member: {bad}")
            os.replace(tmp_zip, books_zip_path)
        finally:
            if os.path.exists(tmp_zip):
                os.remove(tmp_zip)

    return current_meta, {
        "added": sorted(added),
        "updated": sorted(updated),
        "removed": removed,
        "unchanged_count": len(unchanged),
    }


def _collect_code_and_doc_files(collection_root: str) -> List[Tuple[str, str]]:
    """Collects (abs_path, archive_rel_path) for scripts, notes, AI playground docs, and .gitignore."""
    abs_root = os.path.abspath(collection_root)
    collected: List[Tuple[str, str]] = []

    top_gitignore = os.path.join(abs_root, ".gitignore")
    if os.path.isfile(top_gitignore):
        collected.append((top_gitignore, ".gitignore"))

    for folder in ("__Scripts__", "__Notes__", "__AI_Playground__"):
        base = os.path.join(abs_root, folder)
        if not os.path.isdir(base):
            continue
        for root, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in CODE_EXCLUDED_DIRS and not d.startswith("."))
            for fn in sorted(files):
                ext = os.path.splitext(fn)[1].lower()
                if ext in CODE_EXCLUDED_EXTS:
                    continue
                if folder == "__AI_Playground__" and ext not in {".md", ".txt", ".json"}:
                    continue
                abs_p = os.path.join(root, fn)
                rel_p = _rel_posix(abs_p, abs_root)
                collected.append((abs_p, rel_p))
    return collected


def build_code_and_docs_zip(collection_root: str, code_zip_path: str) -> Dict[str, Any]:
    """Creates library_code_and_docs_backup.zip atomically, including git_repository.bundle."""
    abs_root = os.path.abspath(collection_root)
    files = _collect_code_and_doc_files(abs_root)
    git_head = None
    has_git_bundle = False

    os.makedirs(os.path.dirname(os.path.abspath(code_zip_path)), exist_ok=True)
    tmp_zip = f"{code_zip_path}.tmp_{os.getpid()}"
    try:
        with tempfile.TemporaryDirectory() as td:
            bundle_path = os.path.join(td, "git_repository.bundle")
            if os.path.isdir(os.path.join(abs_root, ".git")):
                head_res = subprocess.run(
                    ["git", "-C", abs_root, "rev-parse", "HEAD"],
                    capture_output=True,
                    text=True,
                )
                if head_res.returncode == 0:
                    git_head = head_res.stdout.strip()
                bundle_res = subprocess.run(
                    ["git", "-C", abs_root, "bundle", "create", bundle_path, "--all"],
                    capture_output=True,
                    text=True,
                )
                if bundle_res.returncode == 0 and os.path.isfile(bundle_path):
                    has_git_bundle = True

            with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
                for abs_p, rel_p in files:
                    zf.write(abs_p, arcname=rel_p)
                if has_git_bundle:
                    zf.write(bundle_path, arcname="git_repository.bundle")

        ok, bad = _verify_zip(tmp_zip)
        if not ok:
            raise RuntimeError(f"Code/docs backup ZIP integrity check failed on member: {bad}")
        os.replace(tmp_zip, code_zip_path)
    finally:
        if os.path.exists(tmp_zip):
            os.remove(tmp_zip)

    return {
        "filename": os.path.basename(code_zip_path),
        "size_bytes": os.path.getsize(code_zip_path),
        "sha256": epub_core.compute_sha256_file(code_zip_path),
        "entry_count": len(files) + (1 if has_git_bundle else 0),
        "has_git_bundle": has_git_bundle,
        "git_head": git_head,
    }


def _load_existing_manifest(manifest_path: str) -> Dict[str, Any]:
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _load_readest_snapshot(readest_lib_json: Optional[str]) -> Dict[str, Any]:
    path = readest_lib_json or epub_core.READEST_PRIMARY_LIB_JSON
    if not path or not os.path.isfile(path):
        return {"source_path": path, "entry_count": 0, "entries": []}
    entries = epub_core.load_library_json(path)
    return {
        "source_path": path,
        "captured_at": _utc_now_iso(),
        "entry_count": len(entries),
        "entries": entries,
    }


def run_backup(
    action: str,
    reason: str,
    collection_root: str = epub_core.COLLECTION_ROOT,
    backups_dir: Optional[str] = None,
    readest_lib_json: Optional[str] = None,
    target_books: Optional[Sequence[str]] = None,
    prune_legacy: bool = False,
) -> Dict[str, Any]:
    """Executes --full or --update singular 3-file backup and verifies both archives."""
    abs_root = os.path.abspath(collection_root)
    bdir = os.path.abspath(backups_dir or os.path.join(abs_root, "__Backups__"))
    os.makedirs(bdir, exist_ok=True)

    books_zip_path = os.path.join(bdir, BOOKS_ZIP_NAME)
    code_zip_path = os.path.join(bdir, CODE_ZIP_NAME)
    manifest_path = os.path.join(bdir, MANIFEST_NAME)

    prev_manifest = _load_existing_manifest(manifest_path)
    prev_books = prev_manifest.get("books", {}) if isinstance(prev_manifest.get("books"), dict) else {}
    target_rels = [_rel_posix(p, abs_root) for p in target_books] if target_books else None

    books_meta, delta = build_books_zip(
        collection_root=abs_root,
        books_zip_path=books_zip_path,
        prev_books_meta=prev_books,
        force_full=(action == "full"),
        target_rel_paths=target_rels,
    )
    code_info = build_code_and_docs_zip(abs_root, code_zip_path)
    readest_snap = _load_readest_snapshot(readest_lib_json)

    books_zip_sha = epub_core.compute_sha256_file(books_zip_path)
    now_iso = _utc_now_iso()
    history = list(prev_manifest.get("history", []))
    history.append(
        {
            "timestamp": now_iso,
            "action": action,
            "reason": reason,
            "book_count": len(books_meta),
            "added": delta["added"],
            "updated": delta["updated"],
            "removed": delta["removed"],
            "code_entry_count": code_info["entry_count"],
        }
    )

    catalog_path = os.path.join(abs_root, "__Scripts__", "library_catalog.json")
    catalog_summary: Dict[str, Any] = {"present": os.path.isfile(catalog_path), "entry_count": 0}
    if os.path.isfile(catalog_path):
        try:
            with open(catalog_path, "r", encoding="utf-8") as cf:
                cat_data = json.load(cf)
            if isinstance(cat_data, list):
                catalog_summary["entry_count"] = len(cat_data)
        except Exception:
            pass

    manifest_obj = {
        "schema_version": 1,
        "updated_at": now_iso,
        "last_action": action,
        "last_reason": reason,
        "collection_root": abs_root,
        "archives": {
            "books_zip": {
                "filename": BOOKS_ZIP_NAME,
                "size_bytes": os.path.getsize(books_zip_path),
                "sha256": books_zip_sha,
                "book_count": len(books_meta),
            },
            "code_and_docs_zip": code_info,
        },
        "catalog_summary": catalog_summary,
        "readest_library_snapshot": readest_snap,
        "books": books_meta,
        "history": history,
    }
    epub_core.atomic_write_json(manifest_path, manifest_obj, make_bak=False)

    # First verify the newly built 3 artifacts (allowing legacy items until prune runs)
    verify_res = verify_backup(collection_root=abs_root, backups_dir=bdir, allow_legacy=True)
    if not verify_res["ok"]:
        raise RuntimeError(f"Post-backup verification failed: {verify_res}")

    pruned: List[str] = []
    if prune_legacy:
        pruned = prune_legacy_backups(bdir)
        post_prune = verify_backup(collection_root=abs_root, backups_dir=bdir, allow_legacy=False)
        if not post_prune["ok"]:
            raise RuntimeError(f"Post-prune verification failed: {post_prune}")

    return {
        "status": "OK",
        "action": action,
        "book_count": len(books_meta),
        "delta": delta,
        "books_zip_mb": round(os.path.getsize(books_zip_path) / (1024 * 1024), 2),
        "code_zip_mb": round(os.path.getsize(code_zip_path) / (1024 * 1024), 2),
        "pruned_legacy": pruned,
        "backups_dir_files": sorted(os.listdir(bdir)),
    }


def prune_legacy_backups(backups_dir: str) -> List[str]:
    """Removes redundant legacy backup files/folders ONLY when the 3 canonical files exist & verify."""
    bdir = os.path.abspath(backups_dir)
    for req in SANCTIONED_BACKUP_FILES:
        if not os.path.isfile(os.path.join(bdir, req)):
            raise RuntimeError(f"Refusing to prune legacy backups: missing {req}")
    removed: List[str] = []
    for name in sorted(os.listdir(bdir)):
        if name in SANCTIONED_BACKUP_FILES:
            continue
        full = os.path.join(bdir, name)
        if os.path.isdir(full):
            shutil.rmtree(full)
        else:
            os.remove(full)
        removed.append(name)
    return removed


def verify_backup(
    collection_root: str = epub_core.COLLECTION_ROOT,
    backups_dir: Optional[str] = None,
    allow_legacy: bool = False,
) -> Dict[str, Any]:
    """Verifies integrity, completeness, and strict 3-file cleanliness of __Backups__/."""
    abs_root = os.path.abspath(collection_root)
    bdir = os.path.abspath(backups_dir or os.path.join(abs_root, "__Backups__"))
    errors: List[str] = []

    books_zip = os.path.join(bdir, BOOKS_ZIP_NAME)
    code_zip = os.path.join(bdir, CODE_ZIP_NAME)
    manifest_path = os.path.join(bdir, MANIFEST_NAME)

    for req in (books_zip, code_zip, manifest_path):
        if not os.path.isfile(req):
            errors.append(f"Missing required backup artifact: {req}")

    if not allow_legacy and os.path.isdir(bdir):
        extra = sorted(set(os.listdir(bdir)) - SANCTIONED_BACKUP_FILES)
        if extra:
            errors.append(f"Non-sanctioned files/dirs in __Backups__/: {extra}")

    manifest = _load_existing_manifest(manifest_path) if os.path.isfile(manifest_path) else {}
    live_epubs = {_rel_posix(p, abs_root): p for p in discover_collection_epubs(abs_root)}

    if os.path.isfile(books_zip):
        ok, bad = _verify_zip(books_zip)
        if not ok:
            errors.append(f"Corrupt member in {BOOKS_ZIP_NAME}: {bad}")
        with zipfile.ZipFile(books_zip, "r") as zf:
            zip_names = set(zf.namelist())
        missing_in_zip = sorted(set(live_epubs.keys()) - zip_names)
        extra_in_zip = sorted(zip_names - set(live_epubs.keys()))
        if missing_in_zip:
            errors.append(f"Missing {len(missing_in_zip)} live EPUB(s) in {BOOKS_ZIP_NAME}: {missing_in_zip[:5]}")
        if extra_in_zip:
            errors.append(f"Extra {len(extra_in_zip)} stale EPUB(s) in {BOOKS_ZIP_NAME}: {extra_in_zip[:5]}")

        rec_sha = manifest.get("archives", {}).get("books_zip", {}).get("sha256")
        if rec_sha and epub_core.compute_sha256_file(books_zip) != rec_sha:
            errors.append(f"SHA-256 mismatch for {BOOKS_ZIP_NAME}")

    if os.path.isfile(code_zip):
        ok, bad = _verify_zip(code_zip)
        if not ok:
            errors.append(f"Corrupt member in {CODE_ZIP_NAME}: {bad}")
        rec_csha = manifest.get("archives", {}).get("code_and_docs_zip", {}).get("sha256")
        if rec_csha and epub_core.compute_sha256_file(code_zip) != rec_csha:
            errors.append(f"SHA-256 mismatch for {CODE_ZIP_NAME}")

    return {
        "ok": len(errors) == 0,
        "live_epub_count": len(live_epubs),
        "manifest_book_count": len(manifest.get("books", {})),
        "errors": errors,
        "backups_dir_entries": sorted(os.listdir(bdir)) if os.path.isdir(bdir) else [],
    }


def prune_originals_dirs(
    collection_root: str = epub_core.COLLECTION_ROOT,
    backups_dir: Optional[str] = None,
    dry_run: bool = False,
    skip_verify: bool = False,
) -> Dict[str, Any]:
    """Removes <book>_originals/ folders once the central 3-file backup is verified and user is satisfied."""
    abs_root = os.path.abspath(collection_root)
    if not skip_verify:
        ver = verify_backup(collection_root=abs_root, backups_dir=backups_dir, allow_legacy=False)
        if not ver["ok"]:
            raise RuntimeError(f"Refusing to prune *_originals/ dirs: backup verification failed: {ver['errors']}")

    dirs = discover_originals_dirs(abs_root)
    freed_bytes = 0
    pruned_rel: List[str] = []
    for d in dirs:
        for dp, _, fns in os.walk(d):
            for fn in fns:
                freed_bytes += os.path.getsize(os.path.join(dp, fn))
        pruned_rel.append(_rel_posix(d, abs_root))
        if not dry_run:
            shutil.rmtree(d)

    return {
        "status": "DRY_RUN" if dry_run else "OK",
        "pruned_count": len(pruned_rel),
        "freed_bytes": freed_bytes,
        "freed_mb": round(freed_bytes / (1024 * 1024), 2),
        "pruned_dirs": pruned_rel,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Singular 3-File E-Book Backup Manager")
    group = parser.add_mutually_exclusive_group(required=False)
    group.add_argument("--full", action="store_true", help="Rebuild books ZIP, code/docs ZIP, and manifest")
    group.add_argument("--update", action="store_true", help="Incrementally update changed/added/removed EPUBs + code ZIP")
    group.add_argument("--verify", action="store_true", help="Verify archive CRCs, counts, hashes, and 3-file cleanliness")
    parser.add_argument("--reason", default="Approved backup update", help="Audit trail reason recorded in manifest history")
    parser.add_argument("--collection-root", default=epub_core.COLLECTION_ROOT)
    parser.add_argument("--backups-dir", default=None)
    parser.add_argument("--readest-lib-json", default=None)
    parser.add_argument("--books", nargs="*", default=None, help="Optional specific changed EPUB paths for --update")
    parser.add_argument("--prune-legacy", action="store_true", help="Remove old redundant backup folders AFTER verified build")
    parser.add_argument("--prune-originals", action="store_true", help="Remove sibling *_originals/ folders AFTER verified backup (use once satisfied)")
    parser.add_argument("--dry-run", action="store_true", help="Preview --prune-originals without deleting anything")
    parser.add_argument("--allow-legacy", action="store_true", help="With --verify, allow legacy items temporarily")
    args = parser.parse_args(argv)

    if not (args.full or args.update or args.verify or args.prune_originals):
        parser.error("one of --full, --update, --verify, or --prune-originals is required")

    if args.verify:
        res = verify_backup(
            collection_root=args.collection_root,
            backups_dir=args.backups_dir,
            allow_legacy=args.allow_legacy,
        )
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1

    if args.prune_originals and not (args.full or args.update):
        res = prune_originals_dirs(
            collection_root=args.collection_root,
            backups_dir=args.backups_dir,
            dry_run=args.dry_run,
        )
        print(json.dumps(res, indent=2))
        return 0

    res = run_backup(
        action="full" if args.full else "update",
        reason=args.reason,
        collection_root=args.collection_root,
        backups_dir=args.backups_dir,
        readest_lib_json=args.readest_lib_json,
        target_books=args.books,
        prune_legacy=args.prune_legacy,
    )
    if args.prune_originals:
        res["pruned_originals"] = prune_originals_dirs(
            collection_root=args.collection_root,
            backups_dir=args.backups_dir,
            dry_run=args.dry_run,
            skip_verify=True,
        )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
