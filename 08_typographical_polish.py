#!/usr/bin/env python3
"""
08_typographical_polish.py — Layer 2 (TXT-04):
Paragraph-Aware Typographical Polish, Unicode NFC & Scene Breaks.

Fixes applied:
- Fix 1.5: Delegates to `epub_core.polish_xhtml_typography`, which tracks quote state across
  inline `<i>`/`<em>`/`<span>` tags inside each block element, protects leading apostrophes
  (`'em`, `'tis`, `'90s`), skips `<pre>`/`<code>`/`<style>`/`<script>`, skips documents that
  already use curly quotes, applies Unicode NFC + invisible zero-width/soft-hyphen cleanup,
  and optionally normalizes plain-text `* * *` dividers to `<hr class="scenebreak"/>`.
- Profile-aware: When `--profile-gated` is enabled, automatically targets `PRO-FANFIC`,
  `PRO-WEBNOVEL`, and `PRO-LOTM` while leaving pre-typeset retail books untouched unless `--force`.
"""

from __future__ import annotations

import argparse
import os
import posixpath
import sys
import zipfile
from typing import Any, Dict, List, Optional

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core


def process_book(
    epub_path: str,
    scene_breaks: bool = False,
    force: bool = False,
    profile_gated: bool = False,
    dry_run: bool = False,
    backup_root: Optional[str] = None,
    changelog_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Applies paragraph-aware smart quotes, em-dashes, ellipses, and Unicode NFC to one EPUB."""
    abs_epub = os.path.abspath(epub_path)
    if not os.path.isfile(abs_epub):
        return {"status": "ERROR", "reason": f"Not found: {abs_epub}", "files_changed": 0}

    with zipfile.ZipFile(abs_epub, "r") as zf:
        opf_rel = epub_core.find_opf_in_zip(zf)
        if not opf_rel:
            return {"status": "ERROR", "reason": "No OPF found", "files_changed": 0}
        file_map = {info.filename: zf.read(info.filename) for info in zf.infolist()}

    opf_root = epub_core.parse_xml_bytes(file_map[opf_rel], recover=True)
    pub_el = opf_root.find(".//{http://purl.org/dc/elements/1.1/}publisher")
    subj_els = opf_root.findall(".//{http://purl.org/dc/elements/1.1/}subject")
    publisher = (pub_el.text or "").strip() if pub_el is not None else ""
    tags = [(s.text or "").strip() for s in subj_els if (s.text or "").strip()]

    profile = epub_core.resolve_book_profile(file_path=abs_epub, publisher=publisher, tags=tags)
    overrides = profile.get("overrides", {})
    if profile_gated and not force:
        typo_enabled = bool(overrides.get("TXT-04_smart_quotes", overrides.get("TXT-04_typography_polish", False)))
        if not typo_enabled:
            return {
                "status": "PROFILE_SKIPPED",
                "profile": profile.get("profile_id"),
                "files_changed": 0,
            }

    stamps = epub_core.get_cleaner_policies_stamp(opf_root)
    if "TXT-04" in stamps and not force:
        return {"status": "ALREADY_STAMPED", "profile": profile.get("profile_id"), "files_changed": 0}

    changed_files: List[str] = []
    for rel_name, raw in list(file_map.items()):
        low = rel_name.lower()
        if not low.endswith((".xhtml", ".html", ".htm")):
            continue
        base = posixpath.basename(low)
        if base in ("cover.xhtml", "cover.html", "nav.xhtml", "toc.xhtml"):
            continue
        new_bytes, ch = epub_core.polish_xhtml_typography(
            raw,
            skip_if_curly=not force,
            normalize_scene_breaks=scene_breaks,
        )
        if ch:
            file_map[rel_name] = new_bytes
            changed_files.append(rel_name)

    res: Dict[str, Any] = {
        "status": "DRY_RUN" if dry_run else "PROCESSED",
        "profile": profile.get("profile_id"),
        "files_changed": len(changed_files),
        "changed": changed_files,
    }
    if dry_run:
        return res

    if changed_files or "TXT-04" not in stamps:
        orig_uid = epub_core.get_primary_identifier(opf_root)
        epub_core.ensure_opf_namespaces(opf_root)
        epub_core.upgrade_opf_legacy_attributes_to_epub3(opf_root)
        epub_core.preserve_primary_identifier(opf_root, orig_uid)
        epub_core.stamp_cleaner_policy(opf_root, "TXT-04")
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
            "TXT-04_TYPOGRAPHY_POLISH",
            changed_files or ["Verified smart typography & Unicode NFC"],
            before_sha256=before_sha,
            after_sha256=after_sha,
            backup_path=bak_path,
            extra={"scene_breaks": scene_breaks, "profile": profile.get("profile_id")},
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
    parser = argparse.ArgumentParser(description="TXT-04 Paragraph-Aware Typographical Polish")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--scene-breaks", action="store_true", help="Convert plain '* * *' blocks to <hr class='scenebreak'/>")
    parser.add_argument("--profile-gated", action="store_true", help="Only process profiles that enable TXT-04 (Fanfic/WebNovel/LOTM)")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    epubs = iter_target_epubs(args.target)
    print(f"Polishing typography across {len(epubs)} EPUB(s) [dry_run={args.dry_run}, profile_gated={args.profile_gated}]...")
    updated = 0
    for ep in epubs:
        res = process_book(
            ep,
            scene_breaks=args.scene_breaks,
            force=args.force,
            profile_gated=args.profile_gated,
            dry_run=args.dry_run,
        )
        if res.get("files_changed", 0) > 0:
            updated += 1
            print(f"  [{res['status']}] {os.path.basename(ep)}: {res['files_changed']} chapter(s)")
    print(f"Typographical polish complete across {updated}/{len(epubs)} book(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
