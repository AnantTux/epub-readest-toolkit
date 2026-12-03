#!/usr/bin/env python3
"""
git_commit_and_log.py — Standardized Git staging, commit, and recent-log helper
for ~/E-Book Collection\\.

Designed for local AI agents and automated runs at the end of a workflow:
  1. Checks `git status --short` inside epub_core.COLLECTION_ROOT.
  2. Exits cleanly with status NO_CHANGES if nothing needs committing.
  3. Stages all non-ignored changes (`git add -A`), commits with `--message`,
     and prints the new commit hash + recent `git log --oneline`.
  4. Optionally chains `manage_backups.py --update` and `--verify` when `--backup`
     is passed.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import epub_core


def _run_git(args: list[str], repo_root: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", repo_root, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def commit_and_log(
    message: str,
    repo_root: str = epub_core.COLLECTION_ROOT,
    dry_run: bool = False,
    with_backup: bool = False,
) -> int:
    """Stage, commit, and print recent git log; optionally update & verify 3-file backup."""
    st = _run_git(["status", "--short"], repo_root)
    if st.returncode != 0:
        print(f"[ERR] git status failed: {st.stderr.strip()}", file=sys.stderr)
        return st.returncode

    changes = [line for line in st.stdout.splitlines() if line.strip()]
    if not changes:
        print("[OK] NO_CHANGES — working tree clean; nothing to commit.")
        log_res = _run_git(["log", "-n", "5", "--oneline"], repo_root)
        if log_res.returncode == 0 and log_res.stdout.strip():
            print("Recent commits:\n" + log_res.stdout.strip())
        return 0

    print(f"Pending changes ({len(changes)}):")
    for line in changes[:40]:
        print(f"  {line}")
    if len(changes) > 40:
        print(f"  ... ({len(changes) - 40} more)")

    if dry_run:
        print(f"[DRY-RUN] Would run: git add -A && git commit -m {message!r}")
        if with_backup:
            print(f"[DRY-RUN] Would run: manage_backups.py --update --reason {message!r} && --verify")
        return 0

    add_res = _run_git(["add", "-A"], repo_root)
    if add_res.returncode != 0:
        print(f"[ERR] git add -A failed: {add_res.stderr.strip()}", file=sys.stderr)
        return add_res.returncode

    commit_res = _run_git(["commit", "-m", message], repo_root)
    if commit_res.returncode != 0:
        print(f"[ERR] git commit failed: {commit_res.stderr.strip()}", file=sys.stderr)
        return commit_res.returncode

    print(commit_res.stdout.strip())
    log_res = _run_git(["log", "-n", "5", "--oneline"], repo_root)
    if log_res.returncode == 0 and log_res.stdout.strip():
        print("\nRecent commits:\n" + log_res.stdout.strip())

    if with_backup:
        mb_script = os.path.join(SCRIPTS_DIR, "manage_backups.py")
        upd = subprocess.run(
            [sys.executable, mb_script, "--update", "--reason", message],
            check=False,
        )
        if upd.returncode != 0:
            return upd.returncode
        ver = subprocess.run([sys.executable, mb_script, "--verify"], check=False)
        return ver.returncode

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Stage, commit, and display recent Git log for E-Book Collection."
    )
    parser.add_argument(
        "-m",
        "--message",
        default="Automated collection pipeline update",
        help="Commit message (also used as --reason when --backup is passed).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview pending changes without staging or committing.",
    )
    parser.add_argument(
        "--backup",
        action="store_true",
        help="Also run manage_backups.py --update and --verify after committing.",
    )
    args = parser.parse_args()
    return commit_and_log(
        message=args.message,
        dry_run=args.dry_run,
        with_backup=args.backup,
    )


if __name__ == "__main__":
    raise SystemExit(main())
