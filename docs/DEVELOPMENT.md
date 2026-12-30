# Development, testing, and packaging guide

This guide covers local environment setup, automated tests, headless browser verification, corpus QA tools, and Windows packaging.

---

## 1. Local environment setup

Requires Python 3.11 or newer (CI runs on Python 3.12). Node 22 or newer is used for the zero-dependency frontend unit test suite (`tests/js/*.test.mjs`) and CDP UI verification script (`tools/ui_verify.mjs`).

```bash
# Core web server dependencies
pip install -r requirements.txt

# Test dependencies
pip install -r requirements-dev.txt

# Windows desktop shell and PyInstaller build dependencies
pip install -r packages/win/requirements.txt
```

> **Icon regeneration.** `packages/win/make_icon.py` uses `Pillow` (`pip install Pillow`). You only need Pillow if you delete or regenerate `packages/win/assets/diglota.ico`.

### Configuration (`.env`)

Copy `.env.example` to `.env` for machine-level defaults. Every variable is optional. Values saved in the in-app **Settings** panel are written to `data/settings.json` and override `.env`.

| Variable | Default | Purpose |
|---|---|---|
| `LLM_BASE_URL` | *(empty)* | Default OpenAI-compatible API base URL (`http://` or `https://`). |
| `LLM_API_KEY` | *(empty)* | Default API key (optional for localhost and private LAN endpoints; never sent to the browser). |
| `LLM_MODEL` | *(empty)* | Default chat model identifier for weaving, explanations, and translations. |
| `LOOKUP_LLM_BASE_URL` | *(empty)* | Optional fast/local word lookup endpoint (such as Ollama or LM Studio). Configurable in **Settings**. |
| `LOOKUP_LLM_API_KEY` | *(empty)* | Optional API key for the lookup endpoint. |
| `LOOKUP_LLM_MODEL` | *(empty)* | Optional model name for word lookup. |
| `WEAVE_LLM_BASE_URL` | *(empty)* | Optional `.env` override endpoint for lesson weaving. |
| `WEAVE_LLM_API_KEY` | *(empty)* | Optional API key for the weaving endpoint. |
| `WEAVE_LLM_MODEL` | *(empty)* | Optional model name for lesson weaving. |
| `DIGLOT_CORPUS` | `./corpus` | Directory of curated Markdown lessons. |
| `DIGLOT_DATA` | `./data` | Directory for `diglot.db`, `settings.json`, `library/`, `tts_cache/`, `backups/`, and logs. |
| `DIGLOT_LEXICONS` | `./lexicons` | Directory holding the prebuilt concept-pivot offline SQLite lexicon (`pivot.db`, ~6.4 MB covering all 110 ordered combinations of all 11 built-in language profiles, plus optional per-pair `<pair>.db` overrides). |
| `DIGLOT_PROXY` | *(empty)* | Optional HTTP/HTTPS proxy URL for outbound URL fetching. Empty connects directly. |
| `DIGLOT_PAIR` | `en-es` | Active language pair (`en-es`, `en-fr`, `ja-ko`, `en-ja`, `en-ko`, `en-de`, `en-zh`, `en-it`, `en-pt`, `en-ru`, `en-ar`, any of the 110 composed pairs across the 11 profiles, or aliases such as `jp-kr`). |
| `TTS_PROVIDER` | `browser` | Active TTS provider (`browser`, `browser_neural`, `kokoro`, `openedai`, `openai`, `openai_compat`). Configurable in **Settings**. |
| `TTS_BASE_URL` | *(empty)* | Optional OpenAI-compatible TTS endpoint base URL (such as Kokoro or OpenedAI Speech). |
| `TTS_API_KEY` | *(empty)* | Optional API key for the TTS endpoint (optional for localhost and private LAN endpoints). |
| `TTS_MODEL` | *(empty)* | Optional TTS model name (for example `kokoro` or `tts-1`). |
| `TTS_VOICES` | *(empty)* | Optional JSON map of per-language (or legacy per-pair) voice overrides (for example `{"es":"ef_dora","en":"af_heart"}` or `{"en-es":{"target":"ef_dora","base":"af_heart"}}`). |
| `DIGLOT_ALLOWED_EXTENSION_IDS` | *(empty)* | Optional comma-separated Chrome/Firefox extension IDs allowed to access the local clipping API. |
| `DIGLOT_ENV_FILE` | *(empty)* | Optional explicit `.env` file path loaded ahead of `./.env`. |

### Running locally

```bash
# Browser mode (default http://127.0.0.1:8787)
python run.py

# Browser mode with file logging
pythonw run.py --log data/app.log

# Windows double-click browser launcher (windowless)
wscript "Open Diglota.vbs"

# Native Windows desktop window (pywebview / Edge WebView2)
cd packages/win
python -m diglota_win
```

---

## 2. Testing and quality assurance

### Unit and integration tests (`pytest`)

`pytest.ini` sets `testpaths = packages/core/tests packages/win/tests` and `pythonpath = packages/core packages/win`, keeping scripts under `tools/` out of pytest discovery.

```bash
# Core, web, and tools suite with split coverage gates (matches CI)
python -m pytest packages/core/tests -n auto --durations=15 --cov=packages/core/app --cov=packages/web --cov=tools --cov-report= -q -rs
python -m coverage report --include="packages/core/app/*,packages/web/*" --show-missing --fail-under=95
python -m coverage report --include="tools/*" --show-missing --fail-under=80

# Quick run without coverage
python -m pytest -q

# Windows desktop shell tests with coverage gate (matches CI)
python -m pytest packages/win/tests -n auto --durations=15 --cov=packages/win --cov-report=term-missing --cov-fail-under=70 -q -rs
```

Calibration tests in `packages/core/tests/corpus_support.py` require at least `MIN_REAL_CORPUS = 15` Markdown files in `DIGLOT_CORPUS` and skip cleanly when fewer lessons are present.

### Static analysis (`ruff` and `mypy`)

Linting and static type checking are configured in [`pyproject.toml`](../pyproject.toml) (`mypy` checks `packages/core/app`, `packages/web`, `packages/win`, `tools`, and `run.py`):

```bash
# Lint and import sorting
python -m ruff check packages/ tools/ run.py

# Static type checking (uses files configured in pyproject.toml)
python -m mypy
```

### Frontend Node unit tests (`tests/js/`)

Frontend ES modules, extension controllers, and `tools/ui_verify.mjs` lifecycle helpers are tested with Node's built-in test runner with zero npm dependencies:

```bash
# Quick run
node --test tests/js/*.test.mjs

# With CI coverage gates (90% lines, 75% branches, 80% functions)
node --test --experimental-test-coverage --test-coverage-exclude="tests/js/**" --test-coverage-exclude="tools/**" --test-coverage-exclude="packages/extension/vendor/**" --test-coverage-exclude="packages/ui/static/vendor/**" --test-coverage-lines=90 --test-coverage-branches=75 --test-coverage-functions=80 tests/js/*.test.mjs
```

### Headless browser smoke suite (`tools/ui_verify.mjs`)

`tools/ui_verify.mjs` drives headless Chrome or Edge over raw Chrome DevTools Protocol with zero npm dependencies. By default it starts an isolated Diglota server on a free loopback port against a temporary `DIGLOT_DATA` directory and tears everything down when done:

```bash
# Self-contained run (spawns isolated server + headless Chrome/Edge)
node tools/ui_verify.mjs

# Or run against an already-running server
node tools/ui_verify.mjs --url http://127.0.0.1:8787
```

It verifies `en-es`, `en-fr`, `en-ja`, `en-ko`, and `ja-ko` switching, the distraction-free reader, offline word lookup and saving, `+ Weave` modes, Settings Default and Local Word Lookup, unified Review and Saved Words (including FSRS-4.5 grading and Anki CSV export), Progress, and zero JS or console errors.

For live end-to-end network import testing with Playwright against a running server and configured LLM:

```bash
python tools/ui_import_test.py --url https://en.wikipedia.org/wiki/Extensive_reading
```

### Hot-path benchmark and corpus QA tools

```bash
# Benchmark library refresh, /api/library, /api/word/lookup, and /api/stats
python tools/bench_hotpaths.py

# Audit segmentation across all corpus lessons (en-es, en-fr, ja-ko, en-ja, en-ko, en-de, en-zh, en-it, en-pt, en-ru, en-ar)
python tools/segment_qa.py
python tools/segment_qa.py --strict

# Audit offline concept-pivot SQLite lexicon (lexicons/pivot.db: POS parity, hit rates, build sync)
python tools/lexicon_qa.py --strict

# Rebuild offline concept-pivot SQLite lexicon at lexicons/pivot.db
python tools/build_lexicons.py

# Preview how app.diglot segments a single lesson
python tools/segment_preview.py corpus/why-reading-teaches-a-language.md
python tools/segment_preview.py corpus/ja-ko-morning-market.md
```

### Frontend syntax check and browser extension (`packages/extension/`)

The UI uses zero-build native ES modules under [`packages/ui/static/js/`](../packages/ui/static/js/), and [`packages/extension/`](../packages/extension/README.md) ships a zero-build Manifest V3 browser extension that reuses 15 canonical CSS/JS/brand assets (`SYNC_MAP`) synced into `packages/extension/vendor/` plus 4 PNG icons (`16`, `32`, `48`, `128`) in `packages/extension/icons/` and the auto-generated `packages/ui/static/js/lib/default-pair.js`.

```bash
# Sync 15 shared vendor files, 4 PNG icons, and default-pair.js
python tools/sync_extension_assets.py

# Verify extension vendor assets, icons, and default-pair.js have not drifted (also enforced by pytest)
python tools/sync_extension_assets.py --check

# Validate manifest/CSP and package Chrome and Firefox extension archives into dist/
python tools/build_extension.py --browser all

# Check JavaScript syntax across frontend, extension, tests, and tools
find packages/ui/static/js packages/extension tests/js tools -type f \( -name '*.js' -o -name '*.mjs' \) -print0 | xargs -0 -n1 node --check
```

### Continuous Integration (`.github/workflows/ci.yml`)

GitHub Actions (`.github/workflows/ci.yml`) runs three jobs on `pull_request` and pushes to `stitch-staging` and `main`:

| Job | Runner(s) | Checks |
|---|---|---|
| `pytest` | `ubuntu-latest`, `windows-latest` | `python -m pytest packages/core/tests -n auto --durations=15 --cov=packages/core/app --cov=packages/web --cov=tools --cov-report= -q -rs`, `python -m coverage report --include="packages/core/app/*,packages/web/*" --show-missing --fail-under=95`, `python -m coverage report --include="tools/*" --show-missing --fail-under=80`, and `python -m pytest packages/win/tests -n auto --durations=15 --cov=packages/win --cov-report=term-missing --cov-fail-under=70 -q -rs`. |
| `quality` | `ubuntu-latest` | `python -m ruff check packages/ tools/ run.py`, `python -m mypy`, `python tools/sync_extension_assets.py --check`, `python tools/segment_qa.py --strict`, `python tools/lexicon_qa.py --strict`, JS `node --check` syntax pass, `node --test --experimental-test-coverage --test-coverage-exclude="tests/js/**" --test-coverage-exclude="tools/**" --test-coverage-exclude="packages/extension/vendor/**" --test-coverage-exclude="packages/ui/static/vendor/**" --test-coverage-lines=90 --test-coverage-branches=75 --test-coverage-functions=80 tests/js/*.test.mjs`, and `python tools/build_extension.py --browser all`. |
| `ui-verify` | `ubuntu-latest`, `windows-latest` | Headless Chrome/Edge CDP smoke suite via `node tools/ui_verify.mjs`. |

---

## 3. Windows desktop packaging and installer (`packages/win/`)

The Windows desktop build embeds the FastAPI engine and static ES-module UI into a single-process `pywebview` (Edge WebView2) window on a preferred loopback port (`127.0.0.1:18787..18791`, falling back to `:0`).

### Key files

| File | Role |
|---|---|
| `packages/win/diglota_win/shell.py` | Runs FastAPI/Uvicorn in-process on preferred loopback ports `18787..18791` (with `:0` fallback), writes `data/server.json` after startup, enforces the single-instance mutex (`Local\Diglota.Desktop`), saves DPI-aware window geometry in `data/ui.json`, and displays `splash.html` while booting. |
| `packages/win/diglota.spec` | PyInstaller one-dir spec bundling `packages/core/app` and `packages/ui/static` into `dist/Diglota/`. |
| `packages/win/build.py` | Copies `corpus/`, `README.md`, `LICENSE`, and `.env.example` beside `Diglota.exe`, builds `Uninstall.exe`, creates `build/payload.zip`, and wraps the setup executable. |
| `packages/win/installer.py` / `installer.spec` | Self-contained Tkinter installer (`Diglota-Setup-<VERSION>.exe`) that preserves existing `data/` and `corpus/` files on upgrade. |
| `packages/win/uninstaller.py` / `uninstaller.spec` | Self-relocating uninstaller copied into the install folder as `Uninstall.exe`. |
| `packages/win/setup_common.py` | Single source of truth for `VERSION`, zip-slip-safe extraction, shortcut creation, and running-app detection. |

### Build commands

```bash
# 1. Portable desktop folder -> packages/win/dist/Diglota/Diglota.exe
python packages/win/build.py

# 2. Full release: portable folder + uninstaller + Diglota-Setup-2.3.0.exe
python packages/win/build.py --installer

# 3. Rebuild only the installer from an existing dist/Diglota/
python packages/win/build.py --installer-only
```

### Silent install and uninstall flags

```powershell
# Unattended install
.\Diglota-Setup-2.3.0.exe --silent --dir "C:\Apps\Diglota" --no-desktop-shortcut

# Unattended uninstall (keep or delete user library and data)
.\Uninstall.exe --silent --keep-library
.\Uninstall.exe --silent --delete-library
```

### Version bump checklist

When cutting a release, keep versions aligned in (enforced by `packages/core/tests/test_docs_parity.py`):

1. [`packages/core/app/config/server_info.py`](../packages/core/app/config/server_info.py) (`APP_VERSION`, re-exported by `app.config` for `FastAPI`, `/api/status`, and `write_server_info`)
2. [`packages/win/setup_common.py`](../packages/win/setup_common.py) (`VERSION`, kept standalone because the Windows installer specs exclude `app`)
3. [`packages/extension/manifest.json`](../packages/extension/manifest.json) (`"version"`)
4. [`README.md`](../README.md) and [`docs/DEVELOPMENT.md`](DEVELOPMENT.md) (installer and extension archive filenames)

### Maintainer export tool (`tools/publish.py`)

`tools/publish.py` exports git-tracked files into a separate clean directory (`--target <other-dir>`). It refuses to run if `--target` resolves to the source repository itself.
