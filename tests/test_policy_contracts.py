#!/usr/bin/env python3
"""
test_policy_contracts.py — Automated Policy Contract & Drift Prevention Suite.

Prevents future script edits from silently introducing policy conflicts, dead profile keys,
ElementTree ns0: regressions, or doc/rule drift.
"""

import ast
import json
import os
import pathlib
import re
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(TESTS_DIR)
COLLECTION_ROOT = os.path.dirname(SCRIPTS_DIR)
PROFILES_DIR = os.path.join(SCRIPTS_DIR, "profiles")

if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import epub_core


class PolicyContractTests(unittest.TestCase):
    """Automated guardrails ensuring scripts, profiles, overrides, and docs stay in sync."""

    def test_all_checked_profile_override_keys_exist_in_profile_schemas(self) -> None:
        known_keys = set()
        for p in pathlib.Path(PROFILES_DIR).glob("PRO-*.json"):
            data = json.loads(p.read_text(encoding="utf-8"))
            known_keys.update((data.get("overrides") or {}).keys())
        # Legacy fallback key explicitly retained in 08 for backward compatibility
        known_keys.add("TXT-04_typography_polish")

        override_get_re = re.compile(r'overrides\.get\(\s*["\']((?:GOV|STR|TXT|VIS|LIB|SYNC|PRO|OPS)-\d+_[a-zA-Z0-9_]+)["\']')
        missing = []
        for py_file in pathlib.Path(SCRIPTS_DIR).glob("*.py"):
            src = py_file.read_text(encoding="utf-8")
            for key in override_get_re.findall(src):
                if key not in known_keys:
                    missing.append((py_file.name, key))
        self.assertEqual(missing, [], f"Code references undefined profile override key(s): {missing}")

    def test_profile_invariants_and_book_overrides(self) -> None:
        p_ln = epub_core.load_profile("PRO-LN")
        p_fan = epub_core.load_profile("PRO-FANFIC")
        p_lotm = epub_core.load_profile("PRO-LOTM")
        p_wn = epub_core.load_profile("PRO-WEBNOVEL")

        self.assertTrue(p_ln["overrides"]["GOV-04_illustration_immune"])
        self.assertTrue(p_fan["overrides"]["GOV-04_illustration_immune"])
        self.assertTrue(p_lotm["overrides"]["GOV-04_illustration_immune"])
        self.assertFalse(p_fan["overrides"]["VIS-01_auto_cover_download"])
        self.assertTrue(p_fan["overrides"]["TXT-04_smart_quotes"])
        self.assertTrue(p_wn["overrides"]["TXT-04_smart_quotes"])
        self.assertNotIn("webnovel", [x.lower() for x in p_lotm["detect_hints"].get("publishers", [])])

        # Declarative book_overrides.json honored without touching core scripts
        hol_path = os.path.join(COLLECTION_ROOT, "Mark Z. Danielewski", "House of Leaves.epub")
        imm, _ = epub_core.is_illustration_immune(file_path=hol_path)
        self.assertTrue(imm)
        self.assertTrue(epub_core.should_skip_policy(hol_path, "TXT-04"))

    def test_no_stdlib_elementtree_or_unused_top_level_functions(self) -> None:
        scripts_path = pathlib.Path(SCRIPTS_DIR)
        all_texts = {
            p.name: p.read_text(encoding="utf-8", errors="ignore")
            for p in scripts_path.rglob("*.py")
            if "__pycache__" not in str(p)
        }
        et_violations = []
        unused_funcs = []
        for p in sorted(scripts_path.glob("*.py")):
            if p.name.startswith("test"):
                continue
            src = p.read_text(encoding="utf-8")
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import) and any(a.name == "xml.etree.ElementTree" for a in node.names):
                    et_violations.append(p.name)
                    break
                if isinstance(node, ast.ImportFrom) and node.module in ("xml.etree", "xml.etree.ElementTree"):
                    et_violations.append(p.name)
                    break
            defs = [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]
            other_txt = "\n".join(txt for fn, txt in all_texts.items() if fn != p.name)
            for fn in defs:
                if fn == "main":
                    continue
                in_other = bool(re.search(r"\b" + re.escape(fn) + r"\b", other_txt))
                own_cnt = len(re.findall(r"\b" + re.escape(fn) + r"\b", src))
                if not in_other and own_cnt <= 1:
                    unused_funcs.append((p.name, fn))

        self.assertEqual(et_violations, [], f"Scripts must use lxml.etree instead of xml.etree.ElementTree: {et_violations}")
        self.assertEqual(unused_funcs, [], f"Unused top-level functions detected: {unused_funcs}")

    def test_critical_pipeline_and_doc_sync_contracts(self) -> None:
        pm_src = pathlib.Path(SCRIPTS_DIR, "pipeline_master.py").read_text(encoding="utf-8")
        self.assertIn('run_stage("12_generate_catalog.py", [epub_core.COLLECTION_ROOT]', pm_src)

        s09_src = pathlib.Path(SCRIPTS_DIR, "09_readest_sync_and_metadata.py").read_text(encoding="utf-8")
        self.assertIn("cfg_obj.update", s09_src)
        self.assertIn("hashlib.md5(group_name.encode", s09_src)

        global_g = pathlib.Path(os.path.expanduser(r"~\.gemini\GEMINI.md"))
        notes_g = pathlib.Path(COLLECTION_ROOT, "__Notes__", "GEMINI.md")
        if global_g.is_file() and notes_g.is_file():
            self.assertEqual(
                global_g.read_text(encoding="utf-8"),
                notes_g.read_text(encoding="utf-8"),
                "Global GEMINI.md and __Notes__/GEMINI.md have drifted out of sync.",
            )

        retired_markers = ("update_collection_backup.py", "16_set_extra_large_view.py", "TXT-04_typography_polish", "__EPUB_Cleaner__")
        doc_paths = [
            pathlib.Path(SCRIPTS_DIR, "README.md"),
            pathlib.Path(COLLECTION_ROOT, "__AI_Playground__", "README.md"),
            pathlib.Path(COLLECTION_ROOT, "__AI_Playground__", "AGENT_INTAKE_DIRECTIVE.md"),
        ]
        for dp in doc_paths:
            if not dp.is_file():
                continue
            txt = dp.read_text(encoding="utf-8")
            for marker in retired_markers:
                self.assertNotIn(marker, txt, f"Retired reference '{marker}' found in {dp}")


if __name__ == "__main__":
    unittest.main()
