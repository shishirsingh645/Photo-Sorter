# Audit Fixes 1-6 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the six findings from the 2026-11-30 repo audit: hand moves follow their photo across a rescan, folder edits are refused during a run, the dashboard stops offering a Jev that never runs, a re-sort keeps edited copies, plain photos stop counting as duplicates, and the scan decodes JPEGs at reduced size.

**Architecture:** Each fix is local to the module that owns the behaviour: `core/scan.py` (tasks 1 and 6), `api/routes_folders.py` (task 2), the labeller choice plus the dashboard (task 3), `core/apply.py` (task 4) and `core/dupes.py` (task 5). Nothing new is shared between tasks.

**Tech Stack:** Python 3.11, Pillow, FastAPI, React + TS (task 3 only).

**Spec:** No separate spec. The binding source is the audit report given in the session (findings 1-6), summarised in each task's "Why". The base spec is `docs/superpowers/specs/2026-11-21-photo-sorter-modernized-replica-design.md`.

## Global Constraints

- Never move, rename, write to or delete anything under the source (photos) folder. The tool only reads originals.
- User-facing messages use plain words and say what to do next.
- No new dependencies.
- Files under `work/` and `data/` are written with the atomic `write_json` (photosorter/config.py).
- After any change under `web/src/`: `npm run gen:api` if the server schema changed (never hand-edit `web/src/api/types.ts`), `npm test`, `npx tsc --noEmit`, `npm run build`, and commit `web/dist/` with it.
- Commit messages carry no Co-Authored-By or other AI attribution line (user rule). Never commit `data/ demo/ peek/ work/ .env .superpowers/`.
- Tests: `.venv/Scripts/python.exe -m pytest -q` and `npm test` in `web/` stay green.

## Review Focus

1. A scan stopped half-way, then a second scan: hand moves still follow their photos (Task 1 test `test_moves_survive_a_cancelled_scan`).
2. Two identical copies of one photo in the new library: a move on it applies to both new ids (Task 1 test `test_move_on_identical_copies_applies_to_each`).
3. A re-sort into the same folder after the user edited one copy: the edit stays, a fresh copy is written beside it (Task 4 test `test_edited_copy_survives_a_resort`).
4. A burst of near-identical real photos is still grouped after the colour guard (Task 5 test `test_burst_still_grouped`).
5. A rotated (EXIF orientation 6) large JPEG still records full-size, turned width and height after the reduced decode (Task 6 test `test_rotated_jpeg_keeps_full_turned_size`).

---

### Task 1: Hand moves and Jev answers follow their photo across a rescan

**Why:** `work/overrides.json` (the dashboard's "Move to") and `work/jev.json` are keyed by file id, which is only the file's position in the scan list. A rescan keeps both files, so photo #12's move lands on whatever the new #12 is.

**Files:**
- Modify: `photosorter/core/scan.py` (`scan_folder`)
- Modify: `photosorter/config.py` (`Paths.rekey_file -> self.work / "rekey.json"`)
- Test: `tests/test_scan.py`

**Interfaces:**
- Produces: `Paths.rekey_file`; `rekey_by_sha(paths: Paths, new_records: list[FileRecord]) -> None` in `core/scan.py`; `remember_ids(paths: Paths) -> None` in `core/scan.py`.

**Design:**
- `remember_ids(paths)`: called first thing in `scan_folder`. If `rekey.json` already exists, do nothing (an earlier scan was stopped before it could re-key; that map is still the right one). Else, if `overrides.json` or `jev.json` exists and `inventory.json` is readable, write `rekey.json` = `{str(id): sha256}` for every old record with a non-empty sha256.
- `rekey_by_sha(paths, new_records)`: called after the new inventory is written (not on the cancel path). If `rekey.json` is missing, do nothing. Build `sha -> [new ids]` from `new_records` (skip empty sha). For each of `overrides.json` and `jev.json` that exists and reads as a dict (read with `strict=True`; on ValueError/OSError leave that file untouched): new dict = for each old key, look up its sha in `rekey.json`, then set the value on every new id with that sha; keys with no sha or no match are dropped. Write it with `write_json`. Finally unlink `rekey.json`.
- On the cancel path `rekey.json` is left in place so the next scan uses it.

- [ ] **Step 1:** Write failing tests in `tests/test_scan.py`: `test_moves_follow_their_photo_after_rescan` (scan A with 3 photos, write overrides `{"0": "pets"}` for photo X; rescan a folder where X is now id 2 → overrides == `{"2": "pets"}`); `test_moves_for_vanished_photos_are_dropped`; `test_move_on_identical_copies_applies_to_each`; `test_jev_answers_are_rekeyed_too` (values are dicts, kept as is); `test_moves_survive_a_cancelled_scan` (cancel the second scan, then a third full scan re-keys from the first map); `test_damaged_overrides_left_alone` (non-JSON overrides file is byte-identical after the scan); `test_no_moves_no_rekey_file` (no overrides/jev → `rekey.json` never created).
- [ ] **Step 2:** Run them; expect FAIL.
- [ ] **Step 3:** Implement as designed.
- [ ] **Step 4:** Run `tests/test_scan.py`, then the full suite; expect PASS.
- [ ] **Step 5:** Commit `fix: hand moves and Jev answers follow their photo across a rescan`.

### Task 2: Refuse folder changes while a sort is running

**Why:** "Edit folders" works during a run. Saving clears the label cache and stamps it with the new folder list, while the running labeller keeps writing answers for the old folders into it; the next sort reuses them.

**Files:**
- Modify: `photosorter/api/routes_folders.py` (`set_categories`)
- Test: `tests/api/test_folders_routes.py`

**Design:** after validation and after `changed` is computed, if `changed` and `request.app.state.runner` is not None and `runner.state().running`, raise `HTTPException(409, FOLDERS_BUSY)` before touching any file. `FOLDERS_BUSY = "A sort is running. Stop it, or wait for it to finish, before changing the folders."` An identical re-save while running still returns ok (the page may re-POST the same list).

- [ ] **Step 1:** Failing tests: `test_folder_change_refused_while_running` (409 with that sentence; `categories.json` and `work/labels/` unchanged); `test_identical_resave_allowed_while_running`; `test_folder_change_allowed_when_idle` (existing behaviour).
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the file, then the full suite; expect PASS.
- [ ] **Step 5:** Commit `fix: refuse folder changes while a sort is running`.

### Task 3: Stop offering Jev in the dashboard

**Why:** `JevLabeler` only reads a `work/jev.json` that nothing in the repo creates, yet the dashboard shows Jev as a PAID option, demands a `JEV_KEY` that nothing uses, and asks the person to confirm a charge for a call that never happens.

**Files:**
- Modify: `photosorter/api/routes_jobs.py` (`LabelerName` drops `"jev"`; remove `NO_JEV_KEY` and the jev branch of `_check_labeler`)
- Modify: `photosorter/api/schemas.py` (`AppState` drops `jev_key`; `SettingsIn.labeler` drops `"jev"`)
- Modify: `photosorter/api/routes_state.py` (drop `jev_key=`)
- Modify: `photosorter/core/labelers/__init__.py` (delete `find_jev_key` and `_JEV_KEY_NAMES`); delete `tests/test_jev_key.py`
- Modify: `photosorter/core/labelers/choice.py`: keep `JevLabeler` and `"jev"` in `LABELER_NAMES` (the CLI's `--labeler jev` still reads a ready-made `work/jev.json`); `read_default_labeler` must not return `"jev"` to the server (if the saved default is `"jev"`, return `"claude"` to the dashboard state; the CLI may keep it). Simplest: `read_default_labeler` returns `"claude"` for `"jev"`, and the CLI help says jev must be passed explicitly.
- Modify (web): `AdvancedPanel.tsx` (remove the jev option and `TOKENS_PER_FILE` / PAID text), delete `PaidConfirm.tsx`, its `.module.css` and `.test.tsx`; `App.tsx` and `SetupCard.tsx` (remove the jev guards, the paid-confirm step and `Labeler` value `"jev"`); `demo.ts`, tests; regenerate `types.ts`; rebuild `web/dist/`.
- Modify: `README.md` labeller table and `CLAUDE.md` (Jev is command-line only, reading `work/jev.json`; remove "pick Jev under Advanced" hints; ground rule 2 stays, reworded to not mention the dashboard asking about Jev).
- Keep: `merge_labels`'s Jev step and `/api/labels`'s Jev merge (a `jev.json` from the CLI is still honoured).

- [ ] **Step 1:** Failing tests: API `test_sort_refuses_jev_labeler` (422), `test_state_has_no_jev_key`, `test_settings_rejects_jev` (422), choice `test_saved_jev_default_reads_as_claude`; web: Advanced panel shows exactly three options (Claude, Laya, Ollama) and no PAID badge.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement and remove the dead code; update existing tests that relied on Jev in the dashboard.
- [ ] **Step 4:** Full pytest, `npm run gen:api`, `npm test`, `npx tsc --noEmit`, `npm run build`; expect all green.
- [ ] **Step 5:** Commit `fix: stop offering Jev in the dashboard; it only reads work/jev.json` with `web/dist/`.

### Task 4: A re-sort keeps copies the person edited

**Why:** The rebuild deletes every file the previous `sorted.csv` lists, including copies the person has since edited in the sorted folder.

**Files:**
- Modify: `photosorter/core/apply.py` (`apply_labels`, `_remove_previous`, `ApplyResult`, `apply_summary`)
- Test: `tests/test_apply.py`

**Design:**
- `sorted.csv` header becomes `["file", "folder", "original_path", "bytes", "mtime_ns"]`. The row is still written before the copy; `bytes` and `mtime_ns` are the ORIGINAL's `stat()` size and `st_mtime_ns`, because `copy_file` preserves both (copy2 / `cp -p` / clone).
- `_remove_previous`: if a row has non-empty `bytes` and `mtime_ns`, stat the target; when its size differs, or its mtime differs from the recorded one by more than 2 seconds (FAT/exFAT keep 2 s), leave the file and count it. Rows without these columns (an older `sorted.csv`) behave exactly as today. Return the kept count.
- `ApplyResult.kept_edited: int = 0`; `apply_summary` adds `"{n} files you changed in the sorted folder were left as they are, with a fresh copy beside them."` when > 0.
- The existing collision loop already gives the fresh copy a new name beside a kept file; no change there.
- Update the existing header test (`test_apply.py` line ~241) to the new header.

- [ ] **Step 1:** Failing tests: `test_edited_copy_survives_a_resort` (sort, overwrite one copy with different bytes, re-sort → edited bytes still there, a fresh copy exists beside it, summary says 1); `test_untouched_copies_are_replaced_on_resort` (no duplicate files left behind); `test_old_sorted_csv_without_stats_still_cleans_up`; `test_mtime_within_two_seconds_counts_as_unchanged`.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `tests/test_apply.py`, then the full suite; expect PASS.
- [ ] **Step 5:** Commit `fix: a re-sort keeps copies the person edited in the sorted folder`.

### Task 5: Plain photos of different colours are not duplicates

**Why:** The perceptual hash ignores colour, so plain or nearly plain photos share one hash. In a real 50-photo run, 12 different solid-colour photos were grouped as duplicates.

**Files:**
- Modify: `photosorter/core/dupes.py` (`_is_duplicate`, new helper)
- Test: `tests/test_dupes.py`

**Design:** `COLOUR_MAX_DIFF = 24`. For a candidate pair that is not known byte-identical (same non-empty sha256), compare the mean RGB of the two 72 px previews in `paths.mini / f"{id}.jpg"` (`ImageStat.Stat(im.convert("RGB")).mean`); if any channel differs by more than `COLOUR_MAX_DIFF`, it is not a duplicate. A missing or unreadable mini means not a duplicate (the same "no evidence" rule as the PNG guard). Means are cached per id in a dict alongside the existing preview cache, bounded the same way (`_PREVIEW_CACHE_MAX`). The colour check runs before the PNG pixel guard; byte-identical pairs skip both.

- [ ] **Step 1:** Failing tests: `test_plain_photos_of_different_colours_are_not_duplicates` (two solid JPEGs, red and blue, same phash → no group); `test_burst_still_grouped` (two near-identical photos with a small shift → grouped); `test_identical_bytes_grouped_without_minis`; `test_missing_mini_is_not_a_duplicate`.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `tests/test_dupes.py`, then the full suite; expect PASS.
- [ ] **Step 5:** Commit `fix: plain photos of different colours are not called duplicates`.

### Task 6: Scan JPEGs at reduced size

**Why:** The scan decodes every JPEG at full size, 8 at a time (about 150 MB each for a 50 MP photo), only to make a 256 px preview.

**Files:**
- Modify: `photosorter/core/scan.py` (`_process`)
- Test: `tests/test_scan.py`

**Design:** in the photo branch, after `Image.open`: read `w, h = im.size` and the EXIF orientation (`im.getexif().get(0x0112)`); if the orientation is 5, 6, 7 or 8, swap `w, h`. Then `im.draft("RGB", (512, 512))` (a no-op for non-JPEG), then `ImageOps.exif_transpose` and `_save_previews` as today. `rec.w, rec.h` come from the header values, not the decoded size.

- [ ] **Step 1:** Failing tests: `test_large_jpeg_keeps_full_size` (a 4000x3000 JPEG → `rec.w, rec.h == (4000, 3000)` and the thumb is 256x256); `test_rotated_jpeg_keeps_full_turned_size` (orientation 6 → `(3000, 4000)`); `test_large_jpeg_is_decoded_reduced` (monkeypatch `Image.Image.draft` to record calls → called with `("RGB", (512, 512))`).
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `tests/test_scan.py`, then the full suite; expect PASS.
- [ ] **Step 5:** Commit `perf: decode JPEGs at reduced size during the scan`.

---

## Verification

1. `pytest -q` and `npm test`, `npx tsc --noEmit` in `web/`: all green.
2. `photo-sorter demo`, then `photo-sorter serve`: the Advanced panel shows Claude, Laya and Ollama only.
3. Task 1 by hand: scan a folder, move a photo, rescan with one file added at the front → the moved photo still lands in the chosen folder after the sort.
