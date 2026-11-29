# Local Labellers (Laya + Ollama) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add two free, offline labellers: `laya` (Laya's vision reader running inside the Photo Sorter process) and `ollama` (any local vision model served by Ollama). Also add a saved setting that picks which labeller is the default.

**Architecture:** Both new labellers decide one file at a time. They share one engine, `PerFileLabeler`, which handles 30-file chunks cached as `work/labels/<name>_NNNN.json`, progress, cancelling and a failure breaker. Each labeller only provides `decide(record, choices, image) -> key | None`. Writing into `work/labels/` means resume, the live `/api/labels` animation and stale-label clearing (`drop_stale_labels`) all work with no changes. The image is the 256px preview the scan already made (`data/thumbs/<id>.jpg`), so videos are handled too. The default labeller is stored in `work/settings.json`, which both the CLI and the dashboard read.

**Tech Stack:** Python 3.11, FastAPI, `laya[vision]` (optional extra, pulls PyTorch), Ollama HTTP API through stdlib `urllib` (no new dependency), React + TS dashboard.

**Spec:** No separate spec. This plan carries the design. The base spec is `docs/superpowers/specs/2026-11-21-photo-sorter-modernized-replica-design.md` (labeller contract §7.2, merge §7.3, live labels §7.4, estimates §7.5).

**Context (why):** Today, sorting needs Claude Code (the user's paid plan) or Jev (billed per file). This adds a path that costs nothing and runs fully open source and offline, so anyone can sort a camera roll with no account.

**Plan file on execution:** the first step of Task 1 copies this file to `docs/superpowers/plans/2026-11-30-local-labellers.md` (the repo's plan location).

---

## How it works

```text
 Dashboard / CLI ──labeler: "laya" | "ollama" | (omitted → saved default)──▶ resolve_labeler(paths, name)
                                                                                      │
                                                                     make_labeler(name)
                         ┌───────────────────────────┬───────────────────────────┐
                    ClaudeLabeler              LayaLabeler                 OllamaLabeler
                    (unchanged)          PerFileLabeler.decide       PerFileLabeler.decide
                                         laya.Agent(vegaml=…)        POST 127.0.0.1:11434/api/chat
                                         .predict(image, choice)     images=[b64], format=enum schema
                                                   │                          │
                                                   └── work/labels/<name>_NNNN.json (every 30 files, atomic)
                                                                   │
                     /api/labels (live animation)  ◀── glob work/labels/*.json (already does this)
                     data/labels.json ──▶ merge_labels ──▶ apply (unchanged)
```

**Per file (PerFileLabeler):**
1. Choices = categories whose `kind` matches the record. Laya gets a `choice` question with `criteria = {key: rule}`. Ollama gets a JSON schema `enum` of those keys.
2. Image = `paths.thumbs / f"{id}.jpg"`. If the image is missing, `decide` is skipped and the file gets the catch-all folder.
3. `decide` returns a key, or `None` meaning "unsure". `None`, or a key that is not one of the choices, becomes `catch_all_for(cats, kind).key`. Unsure files are therefore still counted toward the 95% coverage gate, and a cautious model cannot fail a run.
4. `decide` raises `DecideFailed(kind, reason)` on a real failure. That file is left out, which counts against coverage. `BREAKER_STREAK_FILES = 10` failures in a row of the same kind raise `LabelerUnavailable(reason + " Finished work is kept.")`.

## Workflows

- **Laya setup:** run `pip install -e ".[laya]"`. On the first sort, Laya downloads its reader model (default Qwen3.5-0.8B, needs 2-4 GB RAM) to the Hugging Face cache, and after that it works offline. Under Advanced, pick **Laya (free, on this computer)**.
- **Ollama setup:** install Ollama from ollama.com, then `ollama pull qwen2.5vl:3b` (or set `OLLAMA_MODEL`). Under Advanced, pick **Ollama (free, on this computer)**. The dashboard says when Ollama is not running or the model is not pulled.
- **Choosing the default:** under Advanced, "Who looks at the photos" now has four options. The one the user picks is saved with `POST /api/settings` and becomes the default for the next dashboard load and for CLI runs without `--labeler`. If nothing is saved, the default stays `claude`.
- **Sorting:** same as today. No paid confirmation is shown for local labellers. Stopping and re-running resumes from the cached chunks.
- **Env settings:** `LAYA_MODEL` (default: Laya's default reader; for example `4b`), `OLLAMA_HOST` (default `http://127.0.0.1:11434`, loopback only), `OLLAMA_MODEL` (default `qwen2.5vl:3b`), `OLLAMA_WORKERS` (default `2`).

## Global Constraints

- Python `>=3.11`. No new base dependencies. Laya goes only in `[project.optional-dependencies] laya = ["laya[vision]>=0.5"]`.
- Never import `laya` at module import time. Import it only inside `LayaLabeler.label`, so the app runs without it.
- Ollama traffic goes only to loopback hosts (`127.0.0.1`, `localhost`, `::1`). Any other `OLLAMA_HOST` gives the refusal `OLLAMA_REMOTE` ("Photo Sorter only talks to Ollama on this computer, so your photos never leave it. Set OLLAMA_HOST to http://127.0.0.1:11434."). This follows CLAUDE.md ground rule 3.
- Originals are never opened by the new labellers. They read only `data/thumbs/`.
- Cache files are written atomically: `write_json(tmp)` then `os.replace`, the same as `ClaudeLabeler._run_batch`.
- User-facing messages use plain words and say what to do next, matching `NOT_INSTALLED` in `photosorter/core/labelers/claude.py`.
- `web/src/api/types.ts` is regenerated with `npm run gen:api`, never edited by hand. After the web changes, `npm run build` and commit `web/dist/`.
- Commits have no AI co-author line (user memory). Before each commit, `git status` must show nothing from `data/ demo/ peek/ work/ .env`.

## Review Focus

1. **Ollama running but the model is not pulled:** the sort is refused before the scan with "Run `ollama pull qwen2.5vl:3b` first." (Task 4 test `test_sort_refused_when_ollama_model_missing`).
2. **Laya's first run with no internet, or the model download fails:** the user gets `LabelerUnavailable` with "Laya could not load its model… connect to the internet once…", not a traceback (Task 3 test `test_model_load_failure_is_plain_words`).
3. **Ollama stops mid-run:** the breaker stops after 10 connection failures, finished chunks stay on disk, and a re-run decides only the missing ids (Task 1 tests `test_breaker_trips_after_streak` and `test_resume_skips_cached_ids`).
4. **The model answers a key that is not in the list or is the wrong kind** (small models can ignore the schema): the file goes to the catch-all, never to a wrong-kind folder (Task 1 test `test_unknown_or_wrong_kind_key_goes_to_catch_all`).
5. **Missing preview, or the grey video placeholder without ffmpeg:** there is no crash and the file goes to the catch-all (Task 1 test `test_missing_thumb_goes_to_catch_all`).

Known and accepted: if the user switches labeller on the same library, the old labeller's chunk files stay in `work/labels/`, so the live view briefly shows a union. `data/labels.json` (what gets applied) holds only the current labeller's answers.

---

### Task 1: PerFileLabeler engine

**Files:**
- Copy: this plan → `docs/superpowers/plans/2026-11-30-local-labellers.md`
- Create: `photosorter/core/labelers/perfile.py`
- Test: `tests/test_labeler_perfile.py`

**Interfaces:**
- Consumes: `Paths` (`thumbs`, `labels`), `read_json`/`write_json` (`photosorter/config.py`), `catch_all_for` (`photosorter/core/categories.py`), `LabelerUnavailable` (`base.py`), `FileRecord`, `Category`, `ProgressFn`.
- Produces:
  - `class DecideFailed(Exception): kind: str; reason: str`
  - `class PerFileLabeler:` with class attributes `name: str`, `workers: int = 1`, and the methods:
    - `prepare(self, cats: list[Category], paths: Paths) -> None`: hook, default no-op, which subclasses use to load a model or check a server. It runs once, before any decide call.
    - `decide(self, record: FileRecord, choices: list[Category], image: Path) -> str | None`: abstract.
    - `label(self, records, cats, paths, on_progress=None, cancel=None) -> dict[str, str]`: meets the `Labeler` protocol.
  - Constants `CHUNK = 30`, `BREAKER_STREAK_FILES = 10`, `PROGRESS_INTERVAL = 0.5`.

- [ ] **Step 1: Copy the plan into the repo.** `cp` this file to `docs/superpowers/plans/2026-11-30-local-labellers.md`.
- [ ] **Step 2: Write the failing tests** with a `FakeLabeler(PerFileLabeler)` whose `decide` reads answers from a dict, using `tmp_path` Paths plus thumbs written as 1-byte files:
  - `test_labels_every_file_and_writes_chunks`: 65 records → `{"0": …, …, "64": …}`, and the files `fake_0000.json`, `fake_0001.json`, `fake_0002.json` exist in `paths.labels`.
  - `test_choices_match_kind`: `decide` sees only video categories for a video record.
  - `test_none_answer_goes_to_catch_all` and `test_unknown_or_wrong_kind_key_goes_to_catch_all`: the result equals `catch_all_for(cats, r.kind).key`.
  - `test_missing_thumb_goes_to_catch_all`: there is no thumb file, `decide` is never called, and the key is the catch-all.
  - `test_resume_skips_cached_ids`: a pre-written `fake_0000.json` covering ids 0-29 means `decide` is called only for ids 30+.
  - `test_failure_leaves_file_out`: `decide` raises `DecideFailed("http", "x")` for id 3, and `"3" not in result`.
  - `test_breaker_trips_after_streak`: every decide raises `DecideFailed("conn", "Ollama is not answering.")`, and `LabelerUnavailable` is raised with that reason in its message after exactly 10 calls (when workers=1).
  - `test_cancel_stops_early`: the cancel event is set after the first decide, so fewer than 30 decides run and no exception is raised.
  - `test_progress_final_event`: the last `on_progress` call is `(len(records), len(records))`.
- [ ] **Step 3: Run** `pytest tests/test_labeler_perfile.py -v`. Expected: FAIL (module missing).
- [ ] **Step 4: Implement `perfile.py`.** Chunks are `records[i*CHUNK:(i+1)*CHUNK]`, cached as `f"{self.name}_{i:04d}.json"`. Read the cache as `ClaudeLabeler._run_batch` does (`(ValueError, OSError)` means not cached) and keep cached ids that are in the chunk. Decide the rest with a `ThreadPoolExecutor(self.workers)`. Write the chunk cache when it finishes, including on cancel, so partial work is kept. The breaker is a lock-guarded `[kind, count]` streak, reset on any success. Once it trips, the remaining decides are skipped. Throttle progress as in `ClaudeLabeler.label`.
- [ ] **Step 5: Run** `pytest tests/test_labeler_perfile.py -v`. Expected: PASS. Then `ruff check photosorter tests`. Expected: clean.
- [ ] **Step 6: Commit** `feat: per-file labeller engine with chunk cache, breaker and catch-all for unsure answers`.

### Task 2: Ollama labeller

**Files:**
- Create: `photosorter/core/labelers/ollama.py`
- Test: `tests/test_labeler_ollama.py`

**Interfaces:**
- Consumes: `PerFileLabeler`, `DecideFailed` (Task 1); `LabelerUnavailable`.
- Produces:
  - `DEFAULT_HOST = "http://127.0.0.1:11434"`, `DEFAULT_MODEL = "qwen2.5vl:3b"`
  - `ollama_host() -> str`: reads `OLLAMA_HOST`, adds `http://` when the scheme is missing, maps `0.0.0.0` to `127.0.0.1`, and raises `LabelerUnavailable(OLLAMA_REMOTE)` when the host is not loopback.
  - `ollama_model() -> str`: `OLLAMA_MODEL` or the default.
  - `ollama_status(timeout: float = 0.5) -> tuple[bool, bool]`: `(running, model_ready)` from `GET {host}/api/tags`. It is `(False, False)` on any `OSError` or `ValueError`. `model_ready` is true when a listed `name` equals the model, or equals `model + ":latest"` when the model has no tag.
  - Messages `OLLAMA_NOT_RUNNING`, `OLLAMA_NO_MODEL` (a format string with `{model}` that tells the user to run `ollama pull {model}`), `OLLAMA_REMOTE`.
  - `class OllamaLabeler(PerFileLabeler)`: `name = "ollama"`, `workers` from `OLLAMA_WORKERS` (default 2, validated like `_env_int` in claude.py). `prepare` raises `LabelerUnavailable` with the not-running or no-model message. `decide` makes one `POST {host}/api/chat`.

- [ ] **Step 1: Write the failing tests.** Monkeypatch `photosorter.core.labelers.ollama.urlopen` with a fake that records the request and returns canned JSON.
  - `test_request_shape`: the body has `model`, `stream: False`, `options.temperature == 0`, `format.properties.folder.enum == [keys of matching kind]`, one user message with `images == [base64 of the thumb bytes]`, and content that contains each `key: rule` line.
  - `test_decide_returns_folder`: the response `{"message": {"content": "{\"folder\": \"food\"}"}}` gives `"food"`.
  - `test_unparseable_answer_is_unsure`: content `"food!"` gives `None`.
  - `test_connection_error_raises_decide_failed`: `URLError` gives `DecideFailed` with kind `"conn"`.
  - `test_remote_host_refused`: `OLLAMA_HOST=http://192.168.1.5:11434` makes `ollama_host()` raise with `OLLAMA_REMOTE`.
  - `test_host_normalised`: `0.0.0.0:11434` becomes `http://127.0.0.1:11434`.
  - `test_status_model_ready_and_missing`: covers the tags list with and without `qwen2.5vl:3b`.
- [ ] **Step 2: Run** `pytest tests/test_labeler_ollama.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** with `urllib.request.Request`/`urlopen` and `json`, using a request timeout of 120 s. The prompt says: "Pick the one folder this {kind} belongs in. Folders, as key: rule:\n…\nIf nothing fits, pick `<catch-all key>`." Set `keep_alive: "10m"` so the model stays loaded between files.
- [ ] **Step 4: Run** the tests. Expected: PASS. Then ruff. Expected: clean.
- [ ] **Step 5: Commit** `feat: Ollama labeller for any local vision model, loopback only`.

### Task 3: Laya labeller and optional extra

**Files:**
- Create: `photosorter/core/labelers/laya.py`
- Modify: `pyproject.toml` (add `laya = ["laya[vision]>=0.5"]` under `[project.optional-dependencies]`)
- Test: `tests/test_labeler_laya.py`

**Interfaces:**
- Consumes: `PerFileLabeler` (Task 1).
- Produces:
  - `laya_installed() -> bool`: `importlib.util.find_spec("laya") is not None`.
  - `LAYA_NOT_INSTALLED = 'Laya is not installed. In this folder run: pip install -e ".[laya]" and then start the sort again.'`
  - `LAYA_LOAD_FAILED` (a format string with `{error}`): "Laya could not load its model ({error}). The first run downloads it, so connect to the internet once and try again."
  - `build_question(choices: list[Category], kind: str) -> dict`: returns `{"folder": {"type": "choice", "instructions": f"Which folder does this {kind} belong in?", "criteria": {c.key: c.rule for c in choices}}}`.
  - `class LayaLabeler(PerFileLabeler)`: `name = "laya"`, `workers = 1` (the model is CPU/GPU bound and shared). `prepare` imports `laya`, which raises `LabelerUnavailable(LAYA_NOT_INSTALLED)` on `ImportError`, then builds the agent once with `laya.Agent(vegaml=os.environ.get("LAYA_MODEL") or True)`. Any exception there raises `LabelerUnavailable(LAYA_LOAD_FAILED)`. `decide` calls `self.agent.predict(image=str(image), questions=build_question(...))` and reads `answers["folder"]`. It returns `None` when `abstain` or `unbound` is true, and otherwise returns `choice`. An exception from predict raises `DecideFailed("predict", str(e)[:300])`.

- [ ] **Step 0 (spike, needs a real install, about 15 min):** in a scratch venv, `pip install "laya[vision]"`, then run `laya.Agent(vegaml=True).predict(image=<any jpg>, questions=build_question(...))` by hand. Confirm the `vegaml=` argument and the `answers["folder"]["choice"]`, `abstain` and `unbound` keys. If the real API differs, change only `prepare`/`decide` and `build_question`, and note the difference in the commit message. Record the first-run download size and the time per image on CPU in `BUILD-TEST-LEDGER.md`.
- [ ] **Step 1: Write the failing tests.** Inject a fake `laya` module with `monkeypatch.setitem(sys.modules, "laya", fake)`.
  - `test_question_shape`: `build_question` output equals the dict above for two photo categories.
  - `test_decide_reads_choice`: the fake predict returns `{"answers": {"folder": {"choice": "food", "abstain": False, "unbound": False}}}`, which gives `"food"`.
  - `test_abstain_is_unsure`: `abstain: True` gives `None`.
  - `test_not_installed_is_plain_words`: with `sys.modules["laya"] = None`, `label()` raises `LabelerUnavailable` whose message contains `pip install -e ".[laya]"`.
  - `test_model_load_failure_is_plain_words`: the fake `Agent` raises `OSError("offline")`, which gives `LabelerUnavailable` mentioning "connect to the internet once".
  - `test_agent_built_once`: over 40 records, `Agent` is constructed exactly once.
- [ ] **Step 2: Run** `pytest tests/test_labeler_laya.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `laya.py` and the pyproject extra.
- [ ] **Step 4: Run** the tests. Expected: PASS. Run `pip install -e .` (without the extra) and then `pytest`. Expected: the full suite passes with Laya absent.
- [ ] **Step 5: Commit** `feat: Laya labeller running Laya's vision reader in-process, as an optional extra`.

### Task 4: Wiring, saved default and server state

**Files:**
- Modify: `photosorter/core/labelers/choice.py` (`LABELER_NAMES = ("claude", "laya", "ollama", "jev", "stub")`, `make_labeler` branches, new `resolve_labeler`)
- Modify: `photosorter/config.py` (`Paths.settings_file -> self.work / "settings.json"`)
- Modify: `photosorter/__main__.py` (`--labeler` default `None`, resolved with `resolve_labeler(paths, args.labeler)`, help text for the new names)
- Modify: `photosorter/api/routes_jobs.py` (`LabelerName` gains `"laya"` and `"ollama"`; `SortIn.labeler` and `RunIn.labeler` become `LabelerName | None = None`, resolved before `_check_labeler`; `_check_labeler` refuses `laya` when `not laya_installed()` and `ollama` when `ollama_status()` is not `(True, True)`, using Task 2's messages)
- Modify: `photosorter/api/schemas.py`, `photosorter/api/routes_state.py` (new `AppState` fields, `POST /api/settings`)
- Test: `tests/test_choice.py` (new), `tests/test_cli.py`, `tests/api/test_jobs_routes.py`, `tests/api/test_state.py`

**Interfaces:**
- Consumes: Tasks 2-3 (`laya_installed`, `ollama_status`, `ollama_model`, the messages).
- Produces:
  - `read_default_labeler(paths: Paths) -> str`: returns `work/settings.json["labeler"]` if it is in `LABELER_NAMES`, otherwise `"claude"`.
  - `resolve_labeler(paths: Paths, name: str | None) -> str`: returns `name` if given, else `read_default_labeler(paths)`.
  - `AppState` gains `default_labeler: str`, `laya_installed: bool`, `ollama_running: bool`, `ollama_model: str` and `ollama_model_ready: bool`.
  - `POST /api/settings` with body `SettingsIn {labeler: Literal["claude", "laya", "ollama", "jev"]}` writes `work/settings.json` atomically and returns `AppState`. The existing Origin guard covers it like the other POST routes.

- [ ] **Step 1: Write the failing tests:**
  - `test_make_labeler_new_names`: `make_labeler("laya")` is a `LayaLabeler` and `"ollama"` gives an `OllamaLabeler`.
  - `test_default_labeler_saved_and_bad_value`: a saved `"laya"` gives `"laya"`, while a saved `"nonsense"` or a missing file gives `"claude"`.
  - `test_cli_uses_saved_default`: `sort … --labeler` omitted with a saved `"stub"` runs the stub labeller.
  - `test_settings_route_saves_and_state_reports`: `POST /api/settings {"labeler":"ollama"}` returns state with `default_labeler == "ollama"`.
  - `test_settings_rejects_stub_and_foreign_origin`: returns 422 for a stub body and 403 for an origin from another site.
  - `test_sort_without_labeler_uses_default`.
  - `test_sort_refused_when_laya_missing`: monkeypatched `laya_installed`, gives 400 with `LAYA_NOT_INSTALLED`.
  - `test_sort_refused_when_ollama_model_missing`: `ollama_status` returns `(True, False)`, which gives 400 with the `ollama pull` message.
  - `test_state_reports_local_labellers`: covers the four new fields.
- [ ] **Step 2: Run** those tests. Expected: FAIL.
- [ ] **Step 3: Implement** the wiring. `build_state` calls `ollama_status()` inside `try`, since the state endpoint must never fail. On error it reports `False`, and `ollama_host()` refusing a remote host also counts as not running.
- [ ] **Step 4: Run** `pytest` (whole suite) and `ruff check .`. Expected: all pass, clean.
- [ ] **Step 5: Commit** `feat: offer laya and ollama everywhere, with a saved default labeller`.

### Task 5: Dashboard

**Files:**
- Regenerate: `web/src/api/types.ts` (`npm run gen:api`)
- Modify: `web/src/components/AdvancedPanel.tsx` (`Labeler = "claude" | "laya" | "ollama" | "jev"`, two new options with a `FREE` badge in the same style as `PAID`, and status text)
- Modify: `web/src/App.tsx` (start from `state.default_labeler`, call `api.saveSettings` when the user picks an option, add guards for laya and ollama next to the existing jev and claude ones)
- Modify: `web/src/components/SetupCard.tsx` (the same guard notices; the estimate sentence names the chosen labeller)
- Modify: `web/src/api/client.ts` (`saveSettings(labeler)` → `POST /api/settings`)
- Modify: `web/src/components/estimates.ts` (`phaseEstimates(files, bytes, scan, labeler = "claude")`; local labellers use `label: 10 + files * SEC_PER_FILE[labeler]` with `laya: 0.6` and `ollama: 1.5`, and a `// shortcut: guessed per-file seconds, calibrate from the Task 3 spike and the first real run` comment)
- Rebuild: `web/dist/`
- Test: `web/src/components/AdvancedPanel.test.tsx` (new or extended), `SetupCard.test.tsx`, `App.test.tsx`, `estimates.test.ts`

**Copy (exact):**
- Laya: title "Laya", badge FREE. Text when installed: "Free, runs on this computer. The first run downloads a small model." Text when missing: `Install it first: pip install -e ".[laya]"`.
- Ollama: title "Ollama", badge FREE. Text when ready: `Free, runs on this computer with ${ollama_model}.` When not running: "Start the Ollama app first (ollama.com)." When the model is missing: `Run: ollama pull ${ollama_model}`.
- Toast or notice when a guard blocks a start: the same sentence as the option's text.
- A line under the options: "Your choice is remembered for next time."

- [ ] **Step 1: Run** `npm run gen:api` in `web/` while the server code from Task 4 is in place. Expected: `types.ts` gains the new fields and route.
- [ ] **Step 2: Write the failing tests:**
  - AdvancedPanel shows four options, and both FREE badges are present.
  - Laya missing shows the pip text.
  - Picking Ollama calls `onLabeler("ollama")`.
  - App sends `saveSettings` once when the choice changes, and the initial choice equals `default_labeler`.
  - Starting with laya missing shows the toast and does not call `api.sort`.
  - `phaseEstimates(100, 0, true, "ollama").label === 160`.
  - The PaidConfirm dialog never appears for laya or ollama.
- [ ] **Step 3: Run** `npm test`. Expected: FAIL on the new tests.
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run** `npm test` and `npx tsc --noEmit`. Expected: pass, clean. Then `npm run build`. Expected: `web/dist/` is updated.
- [ ] **Step 6: Commit** `feat: pick Laya or Ollama in the dashboard, remembered as the default`, including `web/dist/`.

### Task 6: Docs and the real-hardware check

**Files:**
- Modify: `README.md` ("Claude or Jev" becomes "Who labels your photos", a four-column table; install lines for `.[laya]` and Ollama; privacy note that the local labellers send nothing off the computer; env settings)
- Modify: `CLAUDE.md` (setup: offer `pip install -e ".[laya]"` or Ollama when the person wants it free; the command table gains `--labeler laya|ollama`; troubleshooting gets "Laya not installed", "Ollama not running" and "model not pulled")
- Modify: `docs/platform-support.md` (rows for Laya on CPU on Windows, Ollama on Windows, a first-run download behind a proxy)
- Modify: `BUILD-TEST-LEDGER.md` (what ran, what did not)

- [ ] **Step 1: Make the edits above.** Keep the wording plain, as in the existing docs.
- [ ] **Step 2: Real run.** On a 50-file folder, run `photo-sorter sort "<folder>" --dest "<out>" --labeler laya --limit 50`, then the same with `ollama`. Expected: both finish, `sorted.csv` exists, and the originals are unchanged. Record the time per file and update `SEC_PER_FILE` in `estimates.ts` if it is more than 2x off, then rebuild `web/dist/`.
- [ ] **Step 3: Run** `pytest`, then `npm test` in `web/`. Expected: all pass.
- [ ] **Step 4: Commit** `docs: describe the free local labellers and record the first real runs`.

---

## Execution

I recommend **subagent-driven** execution (a fresh implementer and reviewer for each task). Tasks 2-5 all build on the interfaces from Task 1 and Task 4. Mistakes there would show up only in the dashboard, so a review gate after each task pays off. **Native** execution (all six tasks in this session, then one review of the whole branch) is cheaper if you prefer it.

## Verification (end to end)

1. `pytest` and `ruff check .` in the root, and `npm test` plus `npx tsc --noEmit` in `web/`. All must pass, including with Laya not installed.
2. `photo-sorter demo`, then `photo-sorter serve`, then open Advanced. The four options appear. Pick Ollama and reload the page: Ollama is still selected, and `work/settings.json` says `ollama`.
3. With Ollama stopped, pressing Start shows "Start the Ollama app first", and no scan starts.
4. Do a real sort of 50 files with each local labeller (Task 6 Step 2). Watch photos fly into folders live, stop halfway, press Start again, and check that it resumes without redoing finished chunks (the file times in `work/labels/laya_*.json` don't change).
