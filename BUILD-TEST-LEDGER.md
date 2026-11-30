# Build / Test ledger

Testing is deliberately deferred: nothing below has had its tests run since
2026-11-22. Run the full suite only when Plan 3 is complete.

Last green suite: 206 tests, at 6101836 (end of Plan 1).

## Built AND tested (suite green at the time)

| Area | Where | Evidence |
|---|---|---|
| Plan 1 — whole core engine (13 tasks) | `photosorter/core/`, `config.py`, `models.py`, `platform.py`, `picker.py`, `__main__.py` | 206 tests green at 6101836 |
| P2 T1 — app factory, origin+Host guard, `/api/state` | `api/app.py`, `api/schemas.py`, `api/routes_state.py` | tests ran in-task, merged dee2a34 |
| P2 T5 — file routes, range requests, conversion | `api/routes_files.py` | tests ran in-task, merged 665790f |
| P2 T6 — serve command, frontend mount | `api/serve.py`, `api/static.py` | tests ran in-task, merged 4c4c2b9 |

## Built, tests WRITTEN but NOT RUN on main

| Area | Where | Tests to run |
|---|---|---|
| P2 T2 — job runner, SSE stream | `photosorter/jobs.py`, `api/routes_events.py` | `tests/test_jobs.py`, `tests/api/test_events.py` |
| P2 T4 — peek/pick/open/categories/move routes | `api/routes_folders.py`, `core/categories.py`, `core/apply.py` | `tests/api/test_folders_routes.py`, `tests/test_apply.py` |
| P2 T3 — `/api/sort`, `/api/run`, `/api/cancel`, `/api/labels` | `api/routes_jobs.py` | `tests/api/test_jobs_routes.py` |
| P3 T1 — scaffold, design tokens, theme | `web/` (Vite, React, TypeScript), `styles/tokens.css`, `hooks/useTheme.ts` | `web/src/hooks/useTheme.test.ts` |
| P3 T2 — typed API client, reducer, the two hooks | `api/client.ts`, `state/reducer.ts`, `hooks/useAppState.ts`, `hooks/useJobEvents.ts` | `web/src/api/client.test.ts`, `state/reducer.test.ts`, `hooks/useJobEvents.test.ts` |
| P3 T3 — chrome: top bar, KPI row, folder cards, board | `components/Topbar.tsx`, `KpiRow.tsx`, `FolderCard.tsx`, `Board.tsx`, `TitleRow.tsx` | `web/src/components/{Topbar,KpiRow,FolderCard,Board,TitleRow}.test.tsx`, `web/src/format.test.ts` |
| P3 T4 — setup card, Advanced panel, estimates | `components/SetupCard.tsx`, `AdvancedPanel.tsx`, `estimates.ts` | `web/src/components/SetupCard.test.tsx`, `estimates.test.ts` |
| P3 T5 — animation layer: sphere, fly, loop, confetti, player | `anim/`, `components/Stage.tsx`, `state/board.ts` | `web/src/anim/{sphere,fly,player}.test.ts`, `components/Stage.test.tsx`, `state/board.test.ts` |
| P3 T6 — running panel and done panel | `components/RunCard.tsx`, `DonePanel.tsx`, `progress.ts` | `web/src/components/{RunCard,DonePanel}.test.tsx`, `progress.test.ts` |
| P3 T7 — dialogs: folders, browse, lightbox | `components/Dialog.tsx`, `FoldersDialog.tsx`, `BrowseDialog.tsx`, `Lightbox.tsx` | `web/src/components/{Dialog,FoldersDialog,BrowseDialog,Lightbox}.test.tsx` |
| P3 T8 — assembly, demo mode, URL parameters, built `web/dist` (the 20-row parity sweep is deferred by ruling P3-4) | `App.tsx`, `demo.ts`, `state/library.ts`, `styles/components.css`, `web/dist/` | `web/src/App.test.tsx` (including the live-sort tests), `demo.test.ts`, `state/library.test.ts`, `styles/components.test.ts` |
| P3 T8 final-review fixes (state refresh, inventory cache, sphere anchor, demo lightbox, dev proxy, reduced motion) | `App.tsx`, `anim/sphere.ts`, `components/{Stage,Lightbox,BrowseDialog}.tsx`, `vite.config.ts`, `photosorter/api/app.py` | the files above, plus `tests/api/test_origin_guard.py` (security-sensitive: the Origin guard's dev-only allowance) |
| P3 T9 — platform support document (no automated test: a manual pass on real hardware, not yet performed; every row in `docs/platform-support.md` is marked written, not yet verified) | `docs/platform-support.md` | no automated suite; a manual pass on real hardware is outstanding (see To test at the end) |

## Local labellers (Laya and Ollama), branch `feat/local-labellers`

Real hardware: Windows 11 Home, CPU only, 2026-11-30.

| Area | What ran | Result |
|---|---|---|
| Laya install | `pip install -e ".[laya]"` | Pulled laya 0.5.7, vegaml 0.20.2, torch 2.15.0 (CPU), torchvision 0.29.2. About 1 GB on disk. |
| Laya first run | One-photo checks | Model build about 3 minutes the first time (download included). First photo about 7 s while the reader loads, then about 0.7 s a photo. A screenshot went to the right folder with high confidence; an unsure picture was left out and so goes to the catch-all folder. "torch threads" note and Hugging Face symlink warning are harmless. |
| Laya, full 50-photo sort | `photo-sorter sort ... --labeler laya --limit 50` | Ran 2026-11-30 (Windows 11, CPU, laya 0.5.7, default reader, model already downloaded) on 50 synthetic images (13 fake screenshots, 13 food plates, 12 skies, 12 plain colours) with the 10 standard folders. Pipeline works: finished in 101 s total (scan, duplicates, labelling, copying), 50 of 50 files got a folder, `laya_0000.json` and `laya_0001.json` written, `sorted.csv` and `duplicates.csv` written, originals untouched. Quality was poor: Laya abstained on every photo (odds nearly equal, about 0.3 for "people"), so all 50 went to the catch-all "screenshots" folder. Earlier, with 3 folders, it picked the right one for a screenshot. Real photos and the bigger reader (`LAYA_MODEL=4b`) are untested; this needs checking before Laya is recommended as a replacement for Claude. |
| Ollama, full 50-photo sort | not run | Ollama is installed but has no vision model. Needs the owner's yes to pull one. Run: `ollama pull qwen2.5vl:3b`, then `photo-sorter sort "<folder>" --dest "<out>" --labeler ollama --limit 50`. |

Known gaps:

- The dashboard's Laya and Ollama options have never been looked at in a real browser.
- Ollama behind a corporate proxy is bypassed on purpose (photos go only to 127.0.0.1). Not tried.
- `/api/state` took about 0.5 s longer on Windows when Ollama is not installed. Fixed in code (0.15 s probe, reused for 5 s); not yet re-measured.
- `SEC_PER_FILE` in `web/src/estimates.ts` is not yet checked against the real timings above.
- First download of Laya's reader behind a proxy: not tried.
- macOS and Linux: nothing run.
- `COLOUR_MAX_DIFF = 24` in `core/dupes.py` (the look-alike colour check) is unverified on real bursts: tested only on synthetic images.
- Laya's default reader with 10 folders sent all 50 synthetic test images to the catch-all folder (see the 50-photo row).
- If rekey.json cannot be rewritten right after a moves file was re-keyed (disk full, file held by antivirus), the next scan re-applies the map to that file once. Rare; not fixed.

## Still to build

| Item | Plan |
|---|---|
| Jev (TypeSafe) labeller — spec 7.2, backlog item B1 | unplanned |

## To test at the end

1. `pytest` for the engine and server, and `npm test` in `web/` for the dashboard: the whole suite, after Plan 3. Plan 3 is built; nothing in its nine rows above has been run.
2. The merged-but-unrun P2 T2 / T3 / T4 suites above (including `tests/api/test_jobs_routes.py`), and `tests/api/test_origin_guard.py` (the Origin guard's dev-only allowance, the project's one security-sensitive change: run it first), are the first suspects on failure.
3. End-to-end: `photosorter serve`, a real sort over HTTP, a browser reload mid-sort.
4. Platform pass, by hand on real hardware (Windows first): the eleven seams in `docs/platform-support.md`, including a real camera roll sorted end to end without `PYTHONUTF8=1`, the folder picker, Show in File Explorer, Open sorted folder, a destination on another drive, and Devanagari and emoji filenames. Playwright cannot cover these, because they are OS dialogs outside the browser: this pass is hands-on or it does not happen.
