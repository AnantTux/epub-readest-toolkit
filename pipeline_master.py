#!/usr/bin/env python3
"""
pipeline_master.py — Layer 0 -> 5 Profile-Aware EPUB Refinement Pipeline Orchestrator.

Execution Layers:
- Layer 0/1/2 (`MAT-1` + `GOV-04` shield): `11_physical_scrub_and_ad_purge.py`
- Layer 1/2/3 (`STR` + `TXT-02/03` + `VIS-02`): `10_batch_library_enhancer.py`, `18_standardize_all_covers.py`
- Layer 1 (`STR-02` + `TXT-01`): `03_toc_and_navigation.py`, `05_epub3_popup_footnotes.py`
- Layer 2 (`TXT-04` profile-gated): `08_typographical_polish.py --profile-gated` (or `--force-typo`)
- Layer 3 (`VIS-04` + `ILL-1`): `06_lossless_asset_diet.py` (GOV-04 protected), `22_illustration_hd_standardizer.py --audit-only`
- Layer 1 Verification: `19_standards_polish_refiner.py --book`, `20_master_forensic_auditor.py --book`
- Layer 4 (`LIB-03`): `12_generate_catalog.py`
- Layer 5 (`SYNC`): Targeted book sync via `09_readest_sync_and_metadata.py` ONLY (full `--all --thumbs` rebuild banned unless `--full-sync` is explicitly passed!).
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys
from typing import Any, List

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import epub_core


def _load_mod(name: str, filename: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPT_DIR, filename))
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def run_stage(script_name: str, extra_args: List[str] | None = None, dry_run: bool = False) -> bool:
    script_path = os.path.join(SCRIPT_DIR, script_name)
    if not os.path.isfile(script_path):
        print(f"[SKIP] Missing stage script: {script_name}")
        return True
    cmd = [sys.executable, script_path]
    if extra_args:
        cmd.extend(extra_args)
    if dry_run and "--dry-run" not in cmd and script_name not in ("20_master_forensic_auditor.py", "22_illustration_hd_standardizer.py"):
        cmd.append("--dry-run")
    print(f"\n>>> [{script_name}] {' '.join(cmd[2:])}")
    proc = subprocess.run(cmd)
    if proc.returncode != 0:
        print(f"[ERROR] Stage {script_name} exited with code {proc.returncode}")
    return proc.returncode == 0


def run_book_pipeline(
    target_path: str,
    dry_run: bool = False,
    force_typo: bool = False,
    skip_catalog: bool = False,
    skip_sync: bool = False,
    full_sync: bool = False,
) -> int:
    abs_target = os.path.abspath(target_path)
    if not os.path.exists(abs_target):
        print(f"Target not found: {abs_target}")
        return 1

    epubs: List[str] = []
    if os.path.isfile(abs_target):
        epubs = [abs_target]
    else:
        for root, dirs, files in os.walk(abs_target):
            dirs[:] = [d for d in dirs if not d.startswith("__") and not d.endswith("_originals")]
            for fn in sorted(files):
                if fn.lower().endswith(".epub"):
                    epubs.append(os.path.join(root, fn))

    print(f"Starting Layered Pipeline across {len(epubs)} EPUB(s) [dry_run={dry_run}]...")

    stages_ok = True
    stages_ok &= run_stage("11_physical_scrub_and_ad_purge.py", [abs_target], dry_run=dry_run)
    stages_ok &= run_stage("10_batch_library_enhancer.py", [abs_target], dry_run=dry_run)
    stages_ok &= run_stage("18_standardize_all_covers.py", [abs_target], dry_run=dry_run)
    stages_ok &= run_stage("03_toc_and_navigation.py", [abs_target], dry_run=dry_run)
    stages_ok &= run_stage("05_epub3_popup_footnotes.py", [abs_target], dry_run=dry_run)

    typo_args = [abs_target] + (["--force"] if force_typo else ["--profile-gated"])
    stages_ok &= run_stage("08_typographical_polish.py", typo_args, dry_run=dry_run)

    stages_ok &= run_stage("06_lossless_asset_diet.py", [abs_target], dry_run=dry_run)
    stages_ok &= run_stage("22_illustration_hd_standardizer.py", [abs_target, "--audit-only"], dry_run=False)

    mod20 = _load_mod("audit20_pm", "20_master_forensic_auditor.py")
    passed_epubs: List[str] = []
    failed_epubs: List[str] = []
    for ep in epubs:
        stages_ok &= run_stage("19_standards_polish_refiner.py", ["--book", ep], dry_run=dry_run)
        aud = mod20.audit_book(ep, run_epubcheck=not dry_run)
        epc = aud.get("epubcheck", {})
        epc_ok = True if dry_run else bool(epc.get("passed"))
        has_struct_errors = bool(aud.get("findings", {}).get("errors"))
        print(
            f"  [AUDIT] {os.path.basename(ep)}: "
            f"EPUBCheck={'SKIPPED(dry-run)' if dry_run else ('PASS' if epc_ok else 'FAIL')} | "
            f"Lint={aud.get('internal_lint_score')}/100"
        )
        if epc_ok and not has_struct_errors:
            passed_epubs.append(ep)
        else:
            failed_epubs.append(ep)

    if not skip_catalog:
        # Always scan full COLLECTION_ROOT so scoped runs never truncate global library_catalog.json
        stages_ok &= run_stage("12_generate_catalog.py", [epub_core.COLLECTION_ROOT], dry_run=dry_run)

    if not skip_sync and not dry_run and passed_epubs:
        if full_sync:
            stages_ok &= run_stage("sync_readest.py", ["--all", "--thumbs"])
        else:
            stages_ok &= run_stage("09_readest_sync_and_metadata.py", passed_epubs)
    elif failed_epubs and not skip_sync and not dry_run:
        print(f"[GATE] Skipped Readest sync for {len(failed_epubs)} book(s) failing EPUBCheck/structural audit.")

    print(f"\nPipeline complete (stages_ok={stages_ok}, passed={len(passed_epubs)}/{len(epubs)}).")
    return 0 if (stages_ok and not failed_epubs) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Layered Policy-Aware E-Book Collection Pipeline")
    parser.add_argument("target", nargs="?", default=epub_core.COLLECTION_ROOT, help="Single EPUB or directory")
    parser.add_argument("--dry-run", action="store_true", help="Inspect and simulate all edits cleanly")
    parser.add_argument("--force-typo", action="store_true", help="Force typography curling even on retail profiles")
    parser.add_argument("--skip-catalog", action="store_true")
    parser.add_argument("--skip-sync", action="store_true")
    parser.add_argument("--full-sync", action="store_true", help="Explicit opt-in only: full library Readest rebuild")
    args = parser.parse_args()

    return run_book_pipeline(
        args.target,
        dry_run=args.dry_run,
        force_typo=args.force_typo,
        skip_catalog=args.skip_catalog,
        skip_sync=args.skip_sync,
        full_sync=args.full_sync,
    )


if __name__ == "__main__":
    raise SystemExit(main())
