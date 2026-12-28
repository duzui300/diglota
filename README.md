# Diglota

<p align="center">

  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/python-3.11+-3776AB?logo=python&logoColor=white" alt="Python 3.11+" /></a>
  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/license-AGPL--3.0-blue" alt="License: AGPL-3.0" /></a>
  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/platform-Web%20%7C%20Windows-lightgrey" alt="Platform: Web and Windows" /></a>
  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/storage-SQLite-003B57?logo=sqlite&logoColor=white" alt="SQLite" /></a>
  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/AI-Optional%20%7C%20Local--First-black" alt="Optional AI" /></a>
  <a href="https://hub.xerj.org/contributors/duzui300"><img src="https://hub.xerj.org/contributors/duzui300/badge.svg" alt="XERJ Corpus Hub contributor" /></a>

</p>

Diglota is a local-first bilingual reading app built around the **diglot weave**. It generates bilingual-interleaved articles that set target-language phrases with short inline glosses into base-language prose, and presents them in a distraction-free reader.

Diglota ships with eleven built-in language pairs, 15 additional composed starter pairs (10 reverse-to-English + 5 cross-CJK), and 108 starter lessons: English to Spanish (`en-es`, 8 lessons), English to French (`en-fr`, 6 lessons), Japanese to Korean (`ja-ko`, alias `jp-kr`, 6 lessons), English to Japanese (`en-ja`, 5 lessons), English to Korean (`en-ko`, 5 lessons), English to German (`en-de`, 5 lessons), English to Chinese (`en-zh`, 5 lessons), English to Italian (`en-it`, 3 lessons), English to Portuguese (`en-pt`, 3 lessons), English to Russian (`en-ru`, 3 lessons), and English to Arabic (`en-ar`, 3 lessons), plus 4 A1–B2 lessons each for `es-en`, `fr-en`, `de-en`, `ja-en`, `ko-en`, `zh-en`, `ko-ja`, `ja-zh`, `zh-ja`, `ko-zh`, and `zh-ko` (44 lessons) and 3 A1–B1 lessons each for `it-en`, `pt-en`, `ru-en`, and `ar-en` (12 lessons), across 11 single-language profiles (`en`, `es`, `fr`, `ja`, `ko`, `de`, `zh`, `it`, `pt`, `ru`, `ar` — including right-to-left Arabic support) that compose into 110 ordered language pairs. Switching pairs isolates decks, reading progress, and shelves per pair.

Reading, offline morphological glossary and prebuilt SQLite lexicon lookups (`lexicons/*.db`), vocabulary coverage metrics, pure-Python FSRS-4.5 spaced repetition, Anki CSV export, and `.md` lesson sharing all run offline without an account or API key. Connect any OpenAI-compatible chat model in **Settings** to weave web URLs, `.epub`, `.txt`, or `.md` files, and pasted text into new diglot lessons, or to stream grammar explanations and sentence translations. You can also connect a separate local model (such as Ollama or LM Studio) for fast word lookups, and configure a pluggable OpenAI-compatible TTS endpoint (such as Kokoro or OpenedAI Speech) alongside the built-in browser Web Speech API.

![Diglota desktop splash screen](assets/splash.png)

![Diglota desktop library overview](assets/desktop.png)

---

## Documentation

- [Architecture and invariants (`docs/ARCHITECTURE.md`)](docs/ARCHITECTURE.md) covers the monorepo layout, backend and frontend modules, SQLite schema v6, offline lexicons, pluggable TTS, and security boundaries.
- [Adding new language pairs (`docs/LANGUAGE_PAIRS.md`)](docs/LANGUAGE_PAIRS.md) explains how to compose pairs from language profiles and add same-script (`SameScriptHMMSegmenter`) or cross-script (`CrossScriptSegmenter`) pairs.
- [HTTP and SSE API reference (`docs/API.md`)](docs/API.md) lists every endpoint grouped by route module with offline and AI model requirements.
- [Browser extension (`packages/extension/README.md`)](packages/extension/README.md) explains how to install and use **Diglota Clipper** (MV3) in Chrome, Edge, and Firefox.
- [Development, testing, and packaging (`docs/DEVELOPMENT.md`)](docs/DEVELOPMENT.md) covers local setup, pytest and headless browser verification, extension asset sync/packaging, corpus QA scripts, and Windows installer builds.

---

## Three ways to run

Diglota runs as a Windows desktop app (one-file installer or portable folder) or as a cross-platform local web server.

### 1. One-file Windows installer

Requires Windows 10 or 11 with the Edge WebView2 runtime (preinstalled on Windows 11).

1. Download or build `Diglota-Setup-2.4.0.exe` by running `python packages/win/build.py --installer`.
2. Place the setup executable in the folder where Diglota should live (for example, `D:\Apps\Diglota`).
3. Run it. Setup installs beside itself without administrator rights, adds a Start menu shortcut, adds an optional desktop shortcut, and creates a Windows **Settings > Apps** entry.

![Diglota Windows installer](assets/installer.png)

> **Updating and uninstalling.** Re-running the installer upgrades program files while keeping your database (`data/`) and lessons (`corpus/`). The uninstaller keeps your library, settings, and deck by default unless you choose to delete them. Silent CLI flags (`--silent`, `--dir`, `--keep-library`) are documented in [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md).

### 2. Portable desktop folder on Windows

```bash
# Install core and Windows desktop dependencies
pip install -r requirements.txt -r packages/win/requirements.txt

# Run the native desktop window from source
cd packages/win
python -m diglota_win

# Build portable folder at packages/win/dist/Diglota/Diglota.exe
python packages/win/build.py

# Build portable folder and one-file installer at packages/win/dist/Diglota-Setup-2.4.0.exe
python packages/win/build.py --installer
```

### 3. Local web server (cross-platform)

```bash
# Install core dependencies
pip install -r requirements.txt

# Start the server on http://127.0.0.1:8787
python run.py

# Optional flags
python run.py --port 9000 --reload
pythonw run.py --log data/app.log
```

> **Windows browser launcher (`Open Diglota.vbs`).** Double-click `Open Diglota.vbs` to start the server without a console window via `pythonw` (logging to `data/app.log`) and open Diglota in your default browser. Stop the server from **Settings > Quit the app**.

### Browser extension (`Diglota Clipper`)

Capture logged-in, JS-rendered, or crawler-blocked articles straight from Chrome, Edge, or Firefox into your running local Diglota instance:

1. Download `diglota-extension-2.4.0.zip` from [GitHub Releases](https://github.com/duzui300/diglota/releases) and extract it (or use `packages/extension/` directly from a git checkout).
2. In Chrome or Edge, open `chrome://extensions`, enable **Developer mode**, click **Load unpacked**, and pick the extracted folder. In Firefox, open `about:debugging#/runtime/this-firefox`, click **Load Temporary Add-on**, and choose `manifest.json`.
3. Start Diglota (web server or Windows desktop app), open any webpage, and click the Diglota toolbar icon (or right-click -> **Weave this page in Diglota** / **Weave selection in Diglota**).

The extension auto-discovers both the web server (`http://127.0.0.1:8787`) and the Windows desktop app (`http://127.0.0.1:18787..18791`), previews extracted prose via `POST /api/import/inspect`, supports **Whole page**, **Selection**, and **Edit text** modes, tracks weaving jobs in the background, and opens finished lessons directly in Diglota (`#/read/{slug}`). See [`packages/extension/README.md`](packages/extension/README.md) for custom port settings and `DIGLOT_ALLOWED_EXTENSION_IDS` pinning.

---

## Configuration and local-first storage

- **`data/`** (gitignored) holds the SQLite v6 database (`diglot.db`), Settings overrides (`settings.json`), app-imported lessons (`library/`), cached TTS audio clips (`tts_cache/`), automatic backups (`backups/`), and logs. Upgrading from SQLite v5 migrates in place (adding reading-aid columns on `words` and `meta` on `jobs`), and upgrading from v4 backs up the existing database into `data/backups/` before migrating in place.
- **`corpus/`** holds curated Markdown lessons. Diglota ships 108 starter lessons (`8` for `en-es`, `6` for `en-fr`, `6` for `ja-ko`, `5` for `en-ja`, `5` for `en-ko`, `5` for `en-de`, `5` for `en-zh`, `3` each for `en-it`, `en-pt`, `en-ru`, `en-ar`, plus `4` A1–B2 lessons each for `es-en`, `fr-en`, `de-en`, `ja-en`, `ko-en`, `zh-en`, `ko-ja`, `ja-zh`, `zh-ja`, `ko-zh`, `zh-ko`, and `3` A1–B1 lessons each for `it-en`, `pt-en`, `ru-en`, `ar-en`), and you can drop your own `.md` lessons into this folder.
- **`lexicons/`** holds 110 prebuilt offline SQLite word lexicons (`*.db`, covering all ordered combinations of all 11 built-in language profiles), rebuilt with `python tools/build_lexicons.py` and loaded via `packages/core/app/lexicon.py`.

Configure AI endpoints, pluggable TTS, and your active language pair inside **Settings** (`data/settings.json`, which overrides `.env`). The Settings panel includes presets for **OpenAI**, **DeepSeek**, **OpenRouter**, **Ollama**, and **LM Studio**, a dedicated **Local word lookup** section, pluggable **TTS** presets (**Browser Web Speech**, **Browser Neural (Kokoro)**, **Kokoro**, **OpenedAI Speech**, **OpenAI**), and live **Test connection** checks. Browser Neural (Kokoro) downloads an ~86 MB quantized ONNX model once, runs local WASM inference in a Web Worker, and supports English, Spanish, French, Hindi, Italian, and Portuguese voices; other languages can use Browser Web Speech or an OpenAI-compatible TTS endpoint.

![Voice & Audio settings with Browser Neural Kokoro](assets/tts-settings.png)

You can also configure defaults through `.env` (see [`.env.example`](.env.example)):

```env
# Optional: default model for weaving, grammar explanations, and sentence translations
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=your_key_here
LLM_MODEL=deepseek-chat

# Optional: fast local word lookup model (also configurable in Settings)
LOOKUP_LLM_BASE_URL=http://localhost:11434/v1
LOOKUP_LLM_MODEL=qwen3:4b

# Optional: .env override for lesson weaving
WEAVE_LLM_BASE_URL=https://api.openai.com/v1
WEAVE_LLM_API_KEY=your_key_here
WEAVE_LLM_MODEL=gpt-4.1

# Optional workspace and language overrides
DIGLOT_CORPUS=./corpus
DIGLOT_DATA=./data
DIGLOT_LEXICONS=./lexicons
DIGLOT_PROXY=
DIGLOT_PAIR=en-es

# Optional: pluggable TTS provider (browser, browser_neural, kokoro, openedai, openai, openai_compat)
TTS_PROVIDER=browser
TTS_BASE_URL=http://localhost:8880/v1
TTS_API_KEY=
TTS_MODEL=kokoro
TTS_VOICES=

# Optional: run a local neural TTS server (or select "Browser Neural (Kokoro)" in Settings for zero-setup in-browser ONNX)
# Kokoro-FastAPI: docker run -p 8880:8880 ghcr.io/remsky/kokoro-fastapi-cpu:latest
# OpenedAI Speech: docker run -p 8000:8000 ghcr.io/matatonic/openedai-speech-min:latest

# Optional: restrict local extension API access to specific Chrome/Firefox extension IDs
DIGLOT_ALLOWED_EXTENSION_IDS=
```

> **Key and network safety.** API keys never leave the server (`repr=False` on `Settings`; the browser receives only `key_set` and a masked `key_hint`). Changing an endpoint origin clears any saved key for that role unless you enter a new one. Local endpoints enforce loopback `Host` header checks (blocking DNS rebinding), same-origin CSRF checks, and a strict extension route allowlist (optionally pinned via `DIGLOT_ALLOWED_EXTENSION_IDS`). Outbound HTTP fetching (`packages/core/app/net/`) uses pinned-DNS SSRF validation across redirects, strips `Authorization` and `Cookie` headers on cross-origin redirects, and enforces wire and decompression caps.

### Feature availability matrix

| Feature | Offline (no keys) | With AI Model (Default + optional Local Lookup) |
| :--- | :---: | :---: |
| **Adaptive distraction-free reader, themes, mastery cues, and IPA/Tashkeel reading aids** | Full | Full |
| **Offline glossary, SQLite lexicons, and morphological word lookup** | Full | + LLM fallback and deep dictionary entries |
| **Bilingual read-aloud player (pause, resume, speed, voice switch)** | Web Speech API / local TTS | Web Speech API or OpenAI-compatible TTS (`data/tts_cache/`) |
| **Modular language pairs (11 profiles, 110 ordered pairs incl. RTL Arabic) with isolated decks** | Full | Full |
| **Unified Review and Saved Words (FSRS-4.5, undo, Anki CSV export)** | Full | + context-aware cloze blanking |
| **Progress tiles, reading history, and 30-day activity** | Full | Full |
| **Command palette (`Ctrl/Cmd+K`) and keyboard shortcuts (`?`)** | Full | Full |
| **Streaming grammar explanations and sentence translations** | Unavailable | Live SSE streaming |
| **`+ Weave` from web URLs, browser extension clips, `.epub`/`.txt`/`.md` files, and pasted text** | Pre-woven `diglot/1` `.md` import & dry-run clip preview | Deck-aware background weaving |

---

## Core features

### 1. Adaptive distraction-free reader

![The reader interface](assets/reader.png)

- **Reading and gloss modes.** Switch between **Diglot**, **Fade base** (dims base prose with hover peek), and **Target only**. Set inline glosses to **Adaptive** (fades glosses on mature words, with hover or tap to peek), **All**, or **Off**.
- **Script-aware reading aids.** Italian, Portuguese, and Russian offer inline **IPA** pronunciation cues (toggle **IPA** on the reader toolbar), while Arabic adds a **Tashkeel** vocalization/transliteration ruby aid with **Adaptive**, **All**, and **Off** modes. Chinese **Pinyin**, Japanese **Furigana**, and Korean **Hanja** ruby aids use the same **Auto / All / Off** controls, and the Japanese-Korean (`ja-ko` / `jp-kr`) pair exposes Furigana and Hanja together. Arabic text renders right-to-left inside diglot prose, and target-only mode switches the reader to RTL.
- **Mastery cues and instant save.** Target words reflect their FSRS stage on load (`new`, `learning`, `young`, `mature`, and `due`). Click any word for an instant offline glossary popover, or `Shift+Click` to quick-save without interrupting reading.
- **Selection toolbar with streaming tutor.** Selecting a phrase opens a toolbar with **Hear**, **Translate**, and **Explain**. With a model configured, explanations and translations stream token by token over SSE, and translations support one-click direction swap.
- **Interactive read-aloud player.** Pause and resume without losing your sentence, click the play handle beside any sentence (or `Alt+Click`) to start there, adjust playback rate (`0.8x`, `1.0x`, `1.2x`), toggle target-only audio, and switch TTS voices automatically across language pairs.
- **Keyboard shortcuts and quick switcher.** Press `Ctrl/Cmd+K` to jump across lessons, saved words, and actions. Press `?` for shortcuts (`G` cycle glosses, `F` fade base, `E` target only, `R` read aloud or pause, `S` speak selection, `Esc` close overlays).

### 2. Library and `+ Weave`

![Library shelves and vocabulary coverage](assets/library.png)

- **Instant filtering and sorting.** Filter lessons by reading status (`All`, `Unread`, `Started`, `Finished`) and search query in memory. Sort by **Recommended**, **% Known**, **Shortest**, **Level**, or **Recent**.
- **Weave from URLs, local files, pasted text, or the browser extension.** Click **+ Weave** to import from a web URL, drop a local `.epub` (with pure-Python chapter extraction and chapter picker), `.txt`, or `.md` file, or paste article text. For logged-in, JS-rendered, or paywalled pages, install the zero-build MV3 **Diglota Clipper** extension from [`packages/extension/`](packages/extension/README.md) to capture the active tab or selection straight into Diglota. Pick **Level** (`A1` through `C1` or `Auto`), **Target share** (`15%` to `75%`), and **Weave mode** (`Mixed` or `Whole sentences`).
- **Deck-aware weaving.** The weaver passes your mature words so they appear without inline glosses and recycles due or struggling words in new sentences.
- **Portable `.md` lesson sharing (`diglot/1`).** Export any lesson as a self-contained Markdown file with digest metadata and `- **Language Pair:**` header, or import shared `.md` lessons completely offline.

![Weaving a lesson from a link, local file, or pasted text](assets/weave.png)

### 3. Modular language pairs (11 profiles, 110 ordered pairs, RTL Arabic)

Switch language pairs live from the top bar or **Settings**. Diglota separates 11 single-language profiles (`en`, `es`, `fr`, `ja`, `ko`, `de`, `zh`, `it`, `pt`, `ru`, `ar`) from thin pair builders, composing 110 ordered pairs: same-script pairs such as `en-es`, `en-fr`, `en-de`, `en-it`, and `en-pt`; cross-script pairs such as `ja-ko` (alias `jp-kr`), `en-ja`, `en-ko`, `en-zh`, `en-ru`, and `en-ar`; plus reverse-to-English and cross-CJK starter pairs (`es-en`, `fr-en`, `de-en`, `ja-en`, `ko-en`, `zh-en`, `ko-ja`, `ja-zh`, `zh-ja`, `ko-zh`, `zh-ko`). Arabic is the first right-to-left profile: target spans render RTL inside mixed prose, target-only mode flips the reader direction, and Tashkeel vocalization/transliteration stays aligned over Arabic words. Saved words, FSRS schedules, reading progress, lookup history, and library shelves stay isolated per language pair. The 108 bundled starter lessons and 110 offline lexicons cover all 11 language profiles.

Sample reader views for the four newer profiles — Italian, Portuguese, and Russian with inline IPA cues, and Arabic with right-to-left prose and Tashkeel vocalization:

| Italian (`en-it`) | Portuguese (`en-pt`) |
| :---: | :---: |
| ![Reader view of an Italian lesson with inline IPA cues](assets/reader-italian.png) | ![Reader view of a Portuguese lesson with inline IPA cues](assets/reader-portuguese.png) |
| **Russian (`en-ru`)** | **Arabic (`en-ar`) — RTL prose** |
| ![Reader view of a Russian lesson with inline IPA cues](assets/reader-russian.png) | ![Reader view of an Arabic lesson with right-to-left prose and Tashkeel ruby transliteration](assets/reader-arabic.png) |

CJK starter pairs with their ruby reading aids set to **All**: Pinyin on `en-zh`, Furigana on `en-ja`, Hanja on `en-ko`, and Furigana + Hanja together on `ja-ko` (alias `jp-kr`).

| Chinese (`en-zh`) — Pinyin | Japanese (`en-ja`) — Furigana |
| :---: | :---: |
| ![Reader view of an English-Chinese lesson with Pinyin ruby reading aid](assets/reader-chinese.png) | ![Reader view of an English-Japanese lesson with Furigana ruby reading aid](assets/reader-japanese.png) |
| **Korean (`en-ko`) — Hanja** | **Japanese → Korean (`ja-ko` / `jp-kr`) — Furigana + Hanja** |
| ![Reader view of an English-Korean lesson with Hanja ruby reading aid](assets/reader-korean.png) | ![Reader view of a Japanese-Korean lesson with Furigana and Hanja ruby reading aids](assets/reader-japanese-korean.png) |

### 4. Unified Review and Saved Words

![Card review](assets/review.png)

- **Pure-Python FSRS-4.5 scheduler.** Tracks stability, difficulty, retrievability, bounded interval fuzzing, and **Needs practice** leech flags (`4+` lapses) with zero external dependencies.
- **Recognise and Produce modes.** Recognise cards show the target word in context with **Show answer**, tap-anywhere reveal, **Hear**, and optional auto-play. Produce mode blanks target words cleanly and adds a target-language diacritic bar.
- **In-session relearning, atomic undo, and deck management.** Rating **Again** (`1`) re-queues the card 3 to 5 positions later in the same session. Press `Z` or click **Undo** to restore the previous card state atomically. Switch to the **Saved words** sub-tab (`#/cards`) to filter by stage, search with accent folding, or download an Anki-compatible CSV (`GET /api/export.csv`).

![Saved words view](assets/saved-words.png)

### 5. Lightweight Progress and 30-day activity

![Progress and analytics](assets/progress.png)

Track finished lessons, target words read, saved words, and current streak alongside a 30-day reading and review activity chart, recent reading history, and frequently looked-up unsaved words. Resetting study data writes an automatic SQLite backup into `data/backups/` first while keeping your lessons untouched.

### 6. Local Word Lookup settings

Configure a fast local OpenAI-compatible model (such as Ollama or LM Studio on `localhost`) inside **Settings** specifically for word lookups while keeping a stronger default model for weaving and explanations. Local endpoints do not require an API key, and each model slot has its own **Test connection** check.

---

## Testing and benchmarks

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest --cov=packages/core/app --cov-report=term-missing --cov-fail-under=90
python -m ruff check packages/ tools/
python -m mypy
python tools/sync_extension_assets.py --check
python tools/segment_qa.py --strict
python tools/lexicon_qa.py --strict
node --test tests/js/*.test.mjs
node tools/ui_verify.mjs
python tools/build_extension.py --browser all
python tools/bench_hotpaths.py
```

See [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) for CI workflow jobs (`.github/workflows/ci.yml`), static analysis configuration (`pyproject.toml`), browser verification details, corpus QA tools, and Windows packaging commands.

---

## Licence

**GNU Affero General Public License v3.0** (see [`LICENSE`](LICENSE)).

Use it, change it, and share it. Anyone distributing it, or running a modified version as a network service, must publish their source under the same terms (AGPL §13).
