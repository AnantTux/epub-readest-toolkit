# Layered Policy Architecture & Profiles (`__Scripts__/profiles/`)

All collection governance, structural, text, visual, library, sync, and operational rules are organized into **8 strictly ordered layers** (`0_GOV` → `7_OPS`), backed by JSON profiles and shared implementation in [`epub_core.py`](../epub_core.py).

A lower layer can **never** be bypassed silently by a higher layer (`0_GOV` > `1_STR` > `2_TXT` > `3_VIS` > `4_LIB` > `5_SYNC` > `6_PRO` > `7_OPS`).

## Layer Hierarchy ([`layers.json`](./layers.json))

| Layer | ID Prefix | Scope | Canonical Policy Files / Scripts |
|---|---|---|---|
| 0 | `GOV-` | Backups (`<book>_originals/` + SHA-256 changelog), `--dry-run`, Preservation Whitelist, **GOV-04 / Policy 27** illustration & Light Novel immunity, Intake Gate | [`epub_core.py`](../epub_core.py), [`layers.json`](./layers.json) |
| 1 | `STR-` | W3C EPUBCheck 5.4.0 external source of truth (`0` errors), ZIP/OCF `mimetype`, `lxml` zero-`ns0:` OPF, `<meta refines>`, `dc:identifier` lock, Landmarks & nested NCX/Nav | [`03_toc_and_navigation.py`](../03_toc_and_navigation.py), [`19_standards_polish_refiner.py`](../19_standards_polish_refiner.py), [`21_epubcheck_validator.py`](../21_epubcheck_validator.py) |
| 2 | `TXT-` | **POLICY MAT-1** backmatter/link cleanse, Dark Mode CSS hygiene (`#000000` cover/callout/code protected), `@font-face` & font override freedom, paragraph-aware typography + Unicode NFC, `noteref` + `role="doc-backlink"` | [`04_backmatter_ad_cleanse.py`](../04_backmatter_ad_cleanse.py), [`05_epub3_popup_footnotes.py`](../05_epub3_popup_footnotes.py), [`07_dark_mode_css_hygiene.py`](../07_dark_mode_css_hygiene.py), [`08_typographical_polish.py`](../08_typographical_polish.py) |
| 3 | `VIS-` | **POLICY COV-1** (Retail Tier A vs Opt-in Tier B), **COV-2** comparative placeholder guard, spine-0 `xMidYMid meet`, **VIS-04** lossless PNG + safe JPEG asset diet, **POLICY ILL-1** HD illustrations + Real-ESRGAN sharpness gate | [`02_cover_and_aspect_ratio.py`](../02_cover_and_aspect_ratio.py), [`06_lossless_asset_diet.py`](../06_lossless_asset_diet.py), [`18_standardize_all_covers.py`](../18_standardize_all_covers.py), [`22_illustration_hd_standardizer.py`](../22_illustration_hd_standardizer.py) |
| 4 | `LIB-` | Series grouping (`calibre:series` + EPUB 3 `belongs-to-collection`), Windows `MAX_PATH` checks, catalog `profile`/`identifier`/`cleaner_policies`, novella consistency | [`01_organize_and_audit.py`](../01_organize_and_audit.py), [`12_generate_catalog.py`](../12_generate_catalog.py) |
| 5 | `SYNC-` | Targeted `<2s` Fast Patch, `psutil` selective Readest termination, `fast_content_hash`, fallback `wc/215` pagination, atomic dual-commit (`Books/library.json` + `Readest/library.json`) + `.bak`, WebView2 cache purge, Task Scheduler relaunch | [`09_readest_sync_and_metadata.py`](../09_readest_sync_and_metadata.py), [`fast_patch_readest.py`](../fast_patch_readest.py), [`sync_readest.py`](../sync_readest.py) |
| 6 | `PRO-` | Per-book profiles resolved via `epub_core.resolve_book_profile()` (`PRO-DEFAULT`, `PRO-LN`, `PRO-FANFIC`, `PRO-LOTM`, `PRO-WEBNOVEL`) | [`PRO-DEFAULT.json`](./PRO-DEFAULT.json), [`PRO-LN.json`](./PRO-LN.json), [`PRO-FANFIC.json`](./PRO-FANFIC.json), [`PRO-LOTM.json`](./PRO-LOTM.json), [`PRO-WEBNOVEL.json`](./PRO-WEBNOVEL.json) |
| 7 | `OPS-` | Safe reading progress reset (`+300,000 ms` default + roaming `config.json` CFI clear), Kindle purge, Audiobooks | [`reset_group_progress.py`](../reset_group_progress.py), [`relaunch_clean.py`](../relaunch_clean.py) |

## Profiles Summary

- [`PRO-DEFAULT.json`](./PRO-DEFAULT.json): Retail master baseline. Tier A retail covers only (`>=1400x2100`, sRGB, 2:3). Paragraph typography (`08`) disabled automatically unless forced.
- [`PRO-LN.json`](./PRO-LN.json): Enforces **GOV-04** illustration & frontmatter immunity across Light Novel publishers (`Yen Press`, `J-Novel Club`, `Seven Seas`, etc.) and series (`Sword Art Online`, `Re:Zero`, etc.). Shields interior pin-ups from `06`, `22`, and opening spine pruners.
- [`PRO-FANFIC.json`](./PRO-FANFIC.json): Inherits default rules, enables AO3/Ko-fi watermark scrubbing, paragraph-aware typography polish (`08`), explicit Tier B custom cover opt-ins (e.g., Guardbro), and **excludes Fanfiction from automated cover downloading** (`VIS-01_auto_cover_download: false` — user supplies covers manually).
- [`PRO-LOTM.json`](./PRO-LOTM.json): Enforces **GOV-04** illustration immunity + parameterized Siam Inter Books digital trade-dress template for Tier B opted-in volumes + web-novel typography polish.
- [`PRO-WEBNOVEL.json`](./PRO-WEBNOVEL.json): Enables web-novel watermark stripping, paragraph typography polish, and Unicode NFC normalization.
- [`book_overrides.json`](./book_overrides.json): Declarative per-book policy overrides keyed by relative EPUB path (`force_profile`, `gov04_immune`, `skip_policies`, `preserve_custom_layout`, `reason`). Keeps individual book quirks out of pipeline scripts (`01`–`22`) and is schema-checked by [`tests/test_policy_contracts.py`](../tests/test_policy_contracts.py).
