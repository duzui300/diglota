# Diglota

<p align="center">
  <a href="https://duzui300.github.io/diglota-page/"><img src="https://img.shields.io/badge/website-diglota--page-29574b" alt="Diglota Launch Page" /></a>
  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/python-3.11+-3776AB?logo=python&logoColor=white" alt="Python 3.11+" /></a>
  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/license-AGPL--3.0-blue" alt="License: AGPL-3.0" /></a>
  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/platform-Web%20%7C%20Windows-lightgrey" alt="Platform: Web and Windows" /></a>
  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/storage-SQLite-003B57?logo=sqlite&logoColor=white" alt="SQLite" /></a>
  <a href="https://github.com/duzui300/diglota"><img src="https://img.shields.io/badge/AI-Optional%20%7C%20Local--First-black" alt="Optional AI" /></a>
  <a href="https://hub.xerj.org/contributors/duzui300"><img src="https://hub.xerj.org/contributors/duzui300/badge.svg" alt="XERJ Corpus Hub contributor" /></a>
</p>

<p align="center">
  <strong><a href="https://duzui300.github.io/diglota-page/">Try the interactive Launch Page</a></strong> ·
  <a href="https://github.com/duzui300/diglota/releases">Download latest release</a> ·
  <a href="docs/ARCHITECTURE.md">Architecture</a> ·
  <a href="docs/DEVELOPMENT.md">Development</a>
</p>

Diglota is a local-first bilingual reading app built around the **diglot weave**. Start in a language you already read. Diglota weaves target-language words, phrases, or whole sentences into the same text with inline glosses, then fades the scaffolding as each word sticks.

Reading, offline SQLite lexicons (`lexicons/pivot.db`, a concept-pivot database covering all 110 ordered pairs), morphological lookups, pure-Python FSRS-4.5 spaced repetition, Anki CSV export, and `.md` lesson sharing all run offline with no account and no API key. Add any OpenAI-compatible model in **Settings** only when you want to weave new articles, stream grammar explanations, or translate sentences; optional local lookup models (Ollama / LM Studio) and pluggable TTS endpoints (Kokoro / OpenedAI Speech) are also supported.

![Diglota desktop library overview](assets/desktop.png)

## Quick start

### Windows desktop app

Requires Windows 10 or 11 with Edge WebView2 (preinstalled on Windows 11).

1. Download `Diglota-Setup-2.6.0.exe` from [GitHub Releases](https://github.com/duzui300/diglota/releases) or build it with `python packages/win/build.py --installer`.
2. Move the executable into the folder where Diglota should live, then run it. No administrator rights are needed.
3. Re-running the installer updates program files while keeping your database (`data/`) and lessons (`corpus/`).

### Local web server (macOS, Linux, Windows)

```bash
pip install -r requirements.txt
python run.py
```

Open `http://127.0.0.1:8787`. On Windows, you can also double-click `Open Diglota.vbs` to launch without a console window and stop the server from **Settings > Quit the app**.

### Browser extension (`Diglota Clipper`)

Capture logged-in or JS-rendered pages straight from Chrome, Edge, or Firefox:

1. Download and unzip `diglota-extension-2.6.0.zip` from [GitHub Releases](https://github.com/duzui300/diglota/releases), or load `packages/extension/` from a git checkout.
2. Load it unpacked in `chrome://extensions` (Chrome or Edge) or `about:debugging#/runtime/this-firefox` (Firefox).
3. Start Diglota, open any page, and click the Diglota toolbar icon. See [`packages/extension/README.md`](packages/extension/README.md) for port discovery and pinning.

## What Diglota does

![The reader interface](assets/reader.png)

- **Calm, adaptive reader.** Switch between **Diglot**, **Fade base**, and **Target only** (`Paper`, `Sepia`, and `Night` themes). Inline glosses fade automatically on mature words and expand on hover or tap.
- **Word and sentence reading assistance.** Click any word for an instant offline lookup popover, or `Shift+Click` to save it. Select any sentence to open **Hear**, **Translate**, and **Explain**, or start the bottom read-aloud player (`0.6x` to `1.5x` speed, Browser Web Speech, local Browser Neural Kokoro WASM, or any OpenAI-compatible TTS endpoint).
- **Flexible `+ Weave` controls.** Import web URLs, `.epub`, `.txt`, `.md`, pasted text, or browser clips with three independent controls: **Level** (`A1` through `C2`, HSK, JLPT, TOPIK, or `Auto`), **Target share** (`15%` to `75%`), and **Mix** (`Mixed` or `Whole sentences`).
- **Built-in FSRS-4.5 review and progress.** Study saved words in **Recognise** or **Produce** mode with atomic undo (`Z`), 30-day reading activity, and Anki CSV export.

<details>
<summary>More screenshots: Weave modal, Review, Saved words, Progress, and TTS settings</summary>

| Weave a lesson | Card review |
| :---: | :---: |
| ![Weaving a lesson](assets/weave.png) | ![Card review](assets/review.png) |
| **Saved words** | **Voice and audio settings** |
| ![Saved words](assets/saved-words.png) | ![TTS settings](assets/tts-settings.png) |
| **Progress** | **Windows installer** |
| ![Progress and analytics](assets/progress.png) | ![Windows installer](assets/installer.png) |

</details>

## 11 languages, 110 directed pairs

Diglota composes 11 single-language profiles (`en`, `es`, `fr`, `ja`, `ko`, `de`, `zh`, `it`, `pt`, `ru`, `ar`) into 110 directed language pairs with isolated decks, progress, and shelves per pair. The app bundles **172 starter lessons** and a **concept-pivot offline SQLite lexicon** (`lexicons/pivot.db`, ~6.4 MB) covering all 110 ordered pairs, including the eleven built-in pairs (`en-es`, `en-fr`, `en-de`, `en-it`, `en-pt`, `en-ru`, `en-ar`, `en-zh`, `en-ja`, `en-ko`, `ja-ko`) plus 10 reverse-to-English, 5 cross-CJK, and 12 European composed starter pairs.

Each script uses native reading aids: **Pinyin** (`en-zh`), **Furigana** with okurigana splitting (`en-ja`), **Hanja** and **Revised Romanization** (`en-ko`), simultaneous **Furigana + Hanja** (`ja-ko`), inline **Stress** marks (`en-ru`), right-to-left inline **Tashkeel** vocalization (`en-ar`), and broad **IPA** cues on Latin and Cyrillic languages.

| Chinese (`en-zh`) | Japanese (`en-ja`) |
| :---: | :---: |
| ![Chinese reader with Pinyin](assets/reader-chinese.png) | ![Japanese reader with Furigana](assets/reader-japanese.png) |
| **Japanese to Korean (`ja-ko`)** | **Arabic (`en-ar`) RTL** |
| ![Japanese-Korean reader with Furigana and Hanja](assets/reader-japanese-korean.png) | ![Arabic RTL reader with Tashkeel](assets/reader-arabic.png) |

<details>
<summary>More language previews: Italian, Portuguese, Russian, and Korean</summary>

| Italian (`en-it`) | Portuguese (`en-pt`) |
| :---: | :---: |
| ![Italian reader with IPA](assets/reader-italian.png) | ![Portuguese reader with IPA](assets/reader-portuguese.png) |
| **Russian (`en-ru`)** | **Korean (`en-ko`)** |
| ![Russian reader with IPA](assets/reader-russian.png) | ![Korean reader with Hanja](assets/reader-korean.png) |

</details>

## Offline vs. optional AI

| Capability | Offline (no keys) | With OpenAI-compatible AI |
| :--- | :---: | :---: |
| Reader, themes, script aids, FSRS-4.5 review, Anki CSV, `.md` sharing | Full | Full |
| Concept-pivot offline SQLite lexicon (`lexicons/pivot.db`) and morphological lookup | Full | + LLM deep entries and fast local lookup (Ollama / LM Studio) |
| Read-aloud player | Web Speech API / Browser Kokoro WASM | + OpenAI-compatible TTS with local cache |
| `+ Weave` from URLs, `.epub`, text, or extension clips | Pre-woven `.md` import and clip preview | Deck-aware background weaving |
| Sentence **Translate** and **Explain** | Unavailable | Live SSE streaming |

## Developer guide

### Storage and configuration

- **`data/`** (gitignored) stores SQLite schema `v6` (`diglot.db`), UI settings (`settings.json`), imported lessons (`library/`), cached audio (`tts_cache/`), and automatic backups (`backups/`).
- **`corpus/`** stores the 172 starter lessons in portable `diglot/1` Markdown format.
- **`lexicons/`** stores the concept-pivot offline SQLite lexicon (`lexicons/pivot.db`, ~6.4 MB across all 110 directed pairs) rebuilt with `python tools/build_lexicons.py` (optional per-pair `<pair>.db` overrides supported).
- Configure models, TTS, and proxy defaults inside **Settings** or via `.env` (see [`.env.example`](.env.example)). API keys stay server-side; local routes enforce loopback `Host` and CSRF checks, and outbound fetches run pinned-DNS SSRF validation.

### Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) covers the monorepo layout, SQLite schema `v6`, the concept-pivot offline lexicon, TTS, and security boundaries.
- [`docs/LANGUAGE_PAIRS.md`](docs/LANGUAGE_PAIRS.md) explains profile composition and adding new languages.
- [`docs/API.md`](docs/API.md) documents every HTTP and SSE endpoint.
- [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) covers CI jobs, Windows desktop packaging (`python packages/win/build.py`), and corpus QA.
- [`packages/extension/README.md`](packages/extension/README.md) documents the MV3 browser extension.

### Running tests and checks

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest packages/core/tests -n auto --durations=15 --cov=packages/core/app --cov=packages/web --cov=tools --cov-report= -q -rs
python -m coverage report --include="packages/core/app/*,packages/web/*" --show-missing --fail-under=95
python -m coverage report --include="tools/*" --show-missing --fail-under=80
python -m pytest packages/win/tests -n auto --durations=15 --cov=packages/win --cov-report=term-missing --cov-fail-under=70 -q -rs
python -m ruff check packages/ tools/ run.py
python -m mypy
python tools/sync_extension_assets.py --check
python tools/segment_qa.py --strict
python tools/lexicon_qa.py --strict
node --test --experimental-test-coverage --test-coverage-exclude="tests/js/**" --test-coverage-exclude="tools/**" --test-coverage-exclude="packages/extension/vendor/**" --test-coverage-exclude="packages/ui/static/vendor/**" --test-coverage-lines=90 --test-coverage-branches=75 --test-coverage-functions=80 tests/js/*.test.mjs
node tools/ui_verify.mjs
python tools/build_extension.py --browser all
```

## Licence

**GNU Affero General Public License v3.0** (see [`LICENSE`](LICENSE)). Use it, modify it, and share it under AGPL-3.0 terms.
