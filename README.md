# Diglota

<p align="center">

  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/python-3.11+-3776AB?logo=python&logoColor=white" alt="Python 3.11+" /></a>
  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/license-AGPL--3.0-blue" alt="License: AGPL-3.0" /></a>
  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/platform-Web%20%7C%20Windows-lightgrey" alt="Platform: Web and Windows" /></a>
  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/storage-SQLite-003B57?logo=sqlite&logoColor=white" alt="SQLite" /></a>
  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/AI-Optional%20%7C%20Local--First-black" alt="Optional AI" /></a>
  <a href="https://hub.xerj.org/contributors/duzui300"><img src="https://hub.xerj.org/contributors/duzui300/badge.svg" alt="XERJ Corpus Hub contributor" /></a>

</p>

Diglota is a local-first language reading app built around the **diglot weave**. It sets target-language phrases with short inline glosses into base-language prose so you can read real articles at any level. It ships with English to Spanish (`en-es`) and English to French (`en-fr`), live language-pair switching with isolated decks and progress per pair, 11 curated starter lessons, and a pluggable language-pair registry ready for additional same-script and cross-script pairs.

The adaptive reader, morphological dictionary lookups, vocabulary coverage metrics, offline cloze and vocabulary drills, sentence capture (**Quotes**), writing metrics, and pure-Python **FSRS-4.5** spaced repetition all run 100% offline with no account and no API key. When you want streaming tutor explanations, open-ended comprehension quizzes, or deck-aware lesson weaving from web URLs, pasted text, or local `.epub`, `.txt`, and `.md` files, connect any OpenAI-compatible chat model in **Settings**, and optionally TypeSafe Jev for calibrated semantic grading.

![Diglota desktop splash screen](assets/splash.png)

![Diglota desktop library overview](assets/desktop.png)

---

## Documentation

- [**Architecture and invariants (`docs/ARCHITECTURE.md`)**](docs/ARCHITECTURE.md) covers the monorepo layout, modular backend and frontend design, SQLite schema, and engineering invariants.
- [**Adding new language pairs (`docs/LANGUAGE_PAIRS.md`)**](docs/LANGUAGE_PAIRS.md) explains how to add same-script (`SameScriptHMMSegmenter`) and cross-script (`CrossScriptSegmenter`) pairs such as `en-zh`, `zh-en`, `en-de`, or `en-ja`.
- [**HTTP and SSE API reference (`docs/API.md`)**](docs/API.md) lists endpoints grouped by domain with offline, LLM, and Jev requirements.
- [**Development, testing, and packaging (`docs/DEVELOPMENT.md`)**](docs/DEVELOPMENT.md) covers environment setup, pytest and browser tests, corpus QA tools, and Windows installer builds.

---

## Three ways to run

Diglota ships as a native Windows desktop app (one-file installer or portable folder) and as a cross-platform local web server.

### 1. One-file Windows installer (recommended on Windows)

Works on Windows 10 and 11 (requires Edge WebView2 runtime, preinstalled on Windows 11).

1. Download or build `Diglota-Setup-1.1.0.exe` (`python packages/win/build.py --installer`).
2. Place the setup executable in the folder where Diglota should live (for example, `D:\Apps\Diglota`).
3. Run it. Setup installs beside itself with no administrator rights and no hidden copy in `%LOCALAPPDATA%`, creating a Start menu shortcut, an optional desktop shortcut, and a Windows **Settings > Apps** entry.

![Diglota Windows installer](assets/installer.png)

> **Updating and uninstalling.** Re-running the installer upgrades program files while preserving your database (`data/`) and lessons (`corpus/`). The uninstaller keeps your library, settings, and deck by default unless you opt to delete them. Silent CLI flags (`--silent`, `--dir`, `--keep-library`) are documented in [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md).

### 2. Portable desktop folder (Windows, from source or build)

```bash
# Install both core and Windows desktop dependencies
pip install -r requirements.txt -r packages/win/requirements.txt

# Run the native desktop window from source
cd packages/win
python -m diglota_win

# Build portable folder -> packages/win/dist/Diglota/Diglota.exe
python packages/win/build.py

# Build portable folder + one-file setup exe -> packages/win/dist/Diglota-Setup-1.1.0.exe
python packages/win/build.py --installer
```

### 3. Web and CLI (cross-platform)

```bash
# Install core dependencies
pip install -r requirements.txt

# Start the server (http://127.0.0.1:8787)
python run.py

# Optional flags
python run.py --port 9000 --reload
pythonw run.py --log data/app.log
```

> **Windows browser launcher (`Open Diglota.vbs`).** Double-click `Open Diglota.vbs` to start the server windowlessly via `pythonw` (logging to `data/app.log`) and open Diglota in your default browser. Stop the server anytime via **Settings > Quit the app**.

---

## Configuration and local-first storage

- **`data/`** (gitignored) stores the SQLite v4 database (`diglot.db`), Settings overrides (`settings.json`), app-imported lessons (`library/`), automatic backups (`backups/`), and logs. Opening a pre-v4 database backs it up automatically into `data/backups/` before initializing schema v4.
- **`corpus/`** stores curated Markdown lessons. Diglota ships 11 interconnected starter lessons (`7` for `en-es` and `4` for `en-fr`) spanning `A1` through `C1` and all five registers (`conversation`, `fiction`, `news`, `essay`, `academic`), and you can add your own `.md` lessons locally.

Configure optional AI services and your active language pair in the in-app **Settings** panel (`data/settings.json`, which takes precedence) using built-in presets (**OpenAI**, **DeepSeek**, **OpenRouter**, **Ollama**, **LM Studio**) and the live **Test connection** check, or via `.env` (see [`.env.example`](.env.example)):

```env
# Optional: semantic evaluation and placement (TypeSafe System One / Jev)
TYPESAFE_API_KEY=your_key_here
TYPESAFE_MODEL=jev-latest

# Optional: streaming tutor, quizzes, glossing, and lesson weaving
LLM_BASE_URL=https://api.openai.com/v1     # Any OpenAI-compatible endpoint
LLM_API_KEY=your_key_here                  # Optional for localhost / LAN endpoints
LLM_MODEL=deepseek-chat                    # Or gpt-4o, etc.

# Optional: separate models for word lookup (e.g. local Ollama) and passage weaving
LOOKUP_LLM_BASE_URL=http://localhost:11434/v1
LOOKUP_LLM_MODEL=qwen3:4b
WEAVE_LLM_BASE_URL=https://api.openai.com/v1
WEAVE_LLM_API_KEY=your_key_here
WEAVE_LLM_MODEL=gpt-4.1

# Optional overrides
DIGLOT_CORPUS=./corpus                     # Curated lesson directory
DIGLOT_DATA=./data                         # Database, settings, and imported library directory
DIGLOT_PROXY=                              # HTTP/HTTPS proxy (leave empty to connect directly)
DIGLOT_PAIR=en-es                          # Active language pair (en-es or en-fr)
DIGLOT_WARM_GLOSSES=off                    # Background pre-warming: off, auto, or on
```

> **Key and network safety.** API keys are never sent to the browser (`repr=False` on `Settings`; the UI receives only `key_set` and a masked `key_hint`), changing an endpoint origin (`scheme`, `host`, or `port`) clears any saved key for that role unless you explicitly supply one, mutating routes enforce same-origin and custom-header CSRF checks, and URL fetching blocks loopback, private, link-local, IPv4-mapped IPv6, non-standard IPv4 literal, and non-global CGNAT addresses.

### Feature availability matrix

| Feature | Offline (no keys) | With Chat LLM (`LLM_*`) | With Chat LLM + TypeSafe Jev |
| :--- | :---: | :---: | :---: |
| **Adaptive Reader, Mastery Cues, Themes, and Custom Page Colour** | Full | Full | Full |
| **Instant Local Glossary and Morphological Lookups** | Full | Full | Full |
| **Interactive Bilingual Read-Aloud (Pause/Resume, Speed, Voice Switch)** | Web Speech API | Web Speech API | Web Speech API |
| **FSRS-4.5 Spaced Repetition (Recognise, Produce, Undo, Relearning, Leeches)** | Full | Full | Full |
| **Sentence Capture (Quotes + TTS) and Anki CSV Export** | Full | Full | Full |
| **Command Palette (`Ctrl/Cmd+K`), Shortcuts (`?`), and Live Pair Switcher** | Full | Full | Full |
| **Reading Analytics, Exposure, and Keyboard-Accessible Passage Map** | Full | Full | Full |
| **Writing Workspace Live Metrics and Revision History (All Pairs)** | Full | + AI Feedback and Revisions | + Calibrated Jev Grading |
| **Practice Drills and Vocabulary Checks** | Offline cloze and vocab checks | Generated + LLM-graded | Generated + Calibrated Jev |
| **Deep Dictionary Entries, Streaming Explanations, and Translation Swap** | Local glossary only | Live SSE streaming tutor | Live SSE streaming tutor |
| **Local `.epub`/`.txt`/`.md`, Web URL, and Paste Import** | Pre-woven `diglot/1` `.md` | Deck-aware autonomous weaving | + Calibrated CEFR and Register |

---

## Core features

### 1. The adaptive reader

![The reader interface](assets/reader.png)

- **Segmented reading and gloss controls.** Switch cleanly between **Diglot**, **Fade Base** (dims base text to 30% opacity with hover peek), and **Target Only**. Set inline glosses to **Adaptive** (automatically fades glosses on mature words you already know, with hover or tap to peek), **All**, or **Off**.
- **Mastery cues and instant save.** Articles highlight target words by SRS stage on load (`new`, `learning`, `young`, `mature`, and `due`). Click any word for an instant offline glossary card with immediate saving, or `Shift+Click` any target word to quick-save without breaking reading flow.
- **Viewport-clamped streaming popovers.** Selecting a phrase opens a toolbar (**Keep**, **Hear**, **Translate**, **Explain**) anchored cleanly inside the viewport. With an LLM configured, explanations and translations stream token by token over SSE, and translations include a one-click direction swap button.
- **Interactive read-aloud player.** Pause and resume without losing your sentence, click the play handle beside any sentence (or `Alt+Click`) to start there, adjust speed (`0.8x`, `1.0x`, `1.2x`), toggle target-only audio, and switch voices automatically when changing language pairs.
- **Keyboard navigation and quick switcher.** Press `Ctrl/Cmd+K` anywhere to jump across lessons, saved words, quotes, and actions, or press `?` for the full shortcut guide (`G` cycle glosses, `F` fade base, `E` target only, `R` read aloud or pause/resume, `S` speak selection, `Esc` close overlays).

### 2. Library shelves, instant filtering, and multi-language isolation

![Library shelves and vocabulary coverage](assets/library.png)

- **Instant filtering and sorting.** Filter lessons by status, register, and search query in memory without reloading, and sort by **Recommended**, **% Known**, **Shortest**, **Level**, or **Recent**.
- **Live language-pair switching.** Switch between `en-es` and `en-fr` from the top bar or **Settings**. Saved words, FSRS cards, quotes, reading progress, exposure history, weekly goals, writings, glossaries, prompts, and library shelves stay isolated per language pair.
- **First-run onboarding.** New learners see a dismissible three-step loop guide alongside 11 ready-to-read starter lessons covering every shelf and register.

### 3. In-context spaced repetition (FSRS-4.5)

![Card review](assets/review.png)

- **Pure-Python FSRS-4.5 scheduler.** Tracks memory stability, difficulty, elapsed-time retrievability, bounded interval fuzzing, and **Leech** flags (`4+` lapses) without external dependencies.
- **Ergonomic Recognise and Produce modes.** Recognise cards provide a visible **Show answer** button, tap-anywhere card reveal, a **Hear** button, and optional audio auto-play. Produce mode blanks target words cleanly (including short words under four letters), adds a clickable diacritic bar for target-language accents, and never leaks the answer when irregular forms do not match regexes.
- **In-session relearning, atomic undo, and deck management.** Rating **Again** (`1`) re-queues the card 3 to 5 positions later in the same session. Press `Z` or click **Undo** to restore the previous card state atomically. Jump directly to your saved deck from the top-bar **Words** tab, filter by review stage, search with accent folding (`cuestion` matches `cuestión`), and export to Anki CSV (`GET /api/export.csv`).

![Saved words view](assets/saved-words.png)

### 4. Sentence capture (Quotes)

Select any passage while reading and click **Keep** to save complete sentence boundaries offline. Kept quotes support TTS **Hear** playback, an inline gloss toggle, full search across text, glosses, and notes, and resurface inside word popovers when you meet those words again.

### 5. Writing workspace

Draft in any active target language (`en-es` or `en-fr`) with targeted prompts drawn from frequent lookups, saved words, quotes, and reading topics, live pair-aware target share metrics, revision history, optional inline **Good / Fix / Style** annotations, side-by-side revisions, and one-click conversion of your draft into a diglot lesson.

### 6. Reading analytics, weekly goals, and passage map

![Progress and analytics](assets/progress.png)

Track target-language words read, new versus familiar versus repeated vocabulary, reading-aid usage per 1,000 words, dynamic weekly goals, and an IDF-weighted, keyboard-accessible force-directed passage map scoped to the active language pair. Resetting study records writes an automatic SQLite backup into `data/backups/` first.

### 7. Semantic grading, local and web import, discovery, and sharing (`diglot/1`)

![Discover engine](assets/discover.png)

- **Three-tier grading and offline drills.** TypeSafe Jev falls back to the chat LLM, then to asymmetric offline overlap that never falsely fails a valid paraphrase. Without an LLM, articles still generate deterministic offline cloze and vocabulary drills.
- **Local file, URL, and paste import.** Drag and drop `.epub` books (with pure-Python chapter extraction and a chapter picker), `.txt`, or `.md` files, or import from public URLs or pasted text. Configure **Level** (`A1` to `C1` or `Auto`), **Target share** (`15%` to `75%`), and **Weave mode** (`Mixed` or `Whole sentences`).
- **Deck-aware weaving.** The weaver feeds your mature words into the prompt so they appear naturally without inline glosses, and recycles due or learning words in fresh context.
- **Discover and portable sharing (`diglot/1`).** Search DuckDuckGo, Wikipedia, and pair-specific curated RSS and Atom feeds. Export and import self-contained `.md` lessons with digest verification and `- **Language Pair:**` metadata.

---

## Testing and benchmarks

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
python tools/bench_hotpaths.py
```

See [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) for calibration corpus details, browser tests (`tools/ui_test.py`), and corpus QA scripts (`tools/segment_qa.py`).

---

## Licence

**GNU Affero General Public License v3.0** (see [`LICENSE`](LICENSE)).

Use it, change it, share it. Anyone distributing it, or running a modified version as a network service, must publish their source under the same terms (AGPL §13).
