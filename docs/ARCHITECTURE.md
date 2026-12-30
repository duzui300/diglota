# Diglota architecture

Diglota is a local-first bilingual reading app built on one Python FastAPI engine, a zero-build ES-module web UI, and an optional Windows `pywebview` desktop shell.

This document covers the repository layout, module boundaries, SQLite schema v6, offline lexicons, pluggable TTS, and concurrency and security invariants. See [`API.md`](API.md) for HTTP and SSE routes, [`LANGUAGE_PAIRS.md`](LANGUAGE_PAIRS.md) for language profiles and pairs, and [`DEVELOPMENT.md`](DEVELOPMENT.md) for testing and packaging.

---

## 1. System overview

```mermaid
flowchart LR
    subgraph Clients
        Browser["Browser (http://127.0.0.1:8787)"]
        Desktop["Windows Desktop (pywebview on 127.0.0.1:18787..18791 or :0)"]
        Extension["Diglota Clipper (MV3 Extension)"]
    end

    subgraph Frontend["packages/ui/static/ (Zero-Build ES Modules)"]
        MainJS["js/main.js (Hash Router & Shell)"]
        SharedJS["15 SYNC_MAP Assets (tokens/components.css, 11 js/lib/*.js, 2 brand SVGs)"]
        LangJS["js/lib/language.js (Active Pair & Script Helpers)"]
        Views["js/views/*, js/modals/*, js/components/*"]
    end

    subgraph Core["packages/core/app/"]
        API["api/ (FastAPI Factory, Host/CSRF/Extension CORS Middleware, Schemas, 8 Route Modules)"]
        FacadeS["server.py (Compatibility Facade)"]
        Runtime["runtime.py (Thread-Safe App Container)"]
        Domain["Domain Packages & Modules (config/, diglot/, net/, fetch/, ingest/, llm/, tts/, services/, glossary/, lexicon/, jobs/, surface_aids, vocab, library, levels, transfer, tutor, srs)"]
        LangPy["languages/ (Profiles, Pair Builder, Registry, Segmenters, Phonetics)"]
        FacadeDB["store.py (Store Facade)"]
        Storage["storage/ (Database Pool, Schema v6, Migrations, Domain Repos)"]
    end

    Browser --> Frontend
    Desktop --> Frontend
    Extension -.vendor sync.-> SharedJS
    Extension --> API
    Frontend --> API
    FacadeS -.re-exports.-> API
    FacadeS -.re-exports.-> Runtime
    API --> Runtime
    Runtime --> Domain
    Domain --> LangPy
    Runtime --> FacadeDB
    FacadeDB --> Storage
    Storage --> SQLite[("data/diglot.db (SQLite WAL, v6)")]
    Domain --> Lexicons[("lexicons/pivot.db & data/tts_cache/")]
    Domain --> Disk[("corpus/*.md & data/library/*.md")]
```

---

## 2. Repository layout

```text
.
├── .github/
│   └── workflows/
│       └── ci.yml                    # GitHub Actions CI: pytest, quality, and ui-verify
├── packages/
│   ├── core/
│   │   ├── app/
│   │   │   ├── languages/            # Modular profile-first language layer
│   │   │   │   ├── types.py          # LanguageProfile, LanguagePair, TokenMatch
│   │   │   │   ├── reading_aids.py   # Declarative ReadingAid descriptors and helpers
│   │   │   │   ├── morphology.py     # Declarative server-side LexiconMorphologyRules & plural/POS guards
│   │   │   │   ├── segmenters/       # protocol.py, viterbi.py, same_script.py, cross_script.py, han_overlap.py (pure domain segmenters)
│   │   │   │   ├── text.py           # fold_text, slugify_text, strip_ruby_markup, preview & sentence helpers
│   │   │   │   ├── scripts.py        # script_predicate Unicode writing-system character predicates
│   │   │   │   ├── stemmer.py        # Shared declarative rule-based stemmer engine (synced with JS)
│   │   │   │   ├── stemmer_compiler.py # Precompiled stemmer rules and last-character suffix-family index
│   │   │   │   ├── prompts.py        # tutor_system_prompt, translation_system_prompt
│   │   │   │   ├── phonetics/        # _g2p_common.py, _notes_common.py, ar.py, ar_notes.py, de.py, de_notes.py, en.py, en_data.py, en_notes.py, es.py, es_notes.py, fr.py, fr_notes.py, ipa.py, it.py, it_notes.py, ko.py, pt.py, pt_notes.py, ru.py, ru_data.py, ru_notes.py (deterministic IPA, Arabic transliteration, Korean Revised Romanization & normalization)
│   │   │   │   ├── builder.py        # build_pair() automatic segmenter & shelf assembly
│   │   │   │   ├── registry.py       # Thread-safe LanguageRegistry with pair aliases
│   │   │   │   ├── profiles/         # en.py, es.py, fr.py, ja.py, ko.py, de.py, zh.py, it.py, pt.py, ru.py, ar.py (11 profiles, incl. RTL ar)
│   │   │   │   └── pairs/            # en_es.py, en_fr.py, ja_ko.py, en_ja.py, en_ko.py, en_de.py, en_zh.py, en_it.py, en_pt.py, en_ru.py, en_ar.py (11 pairs)
│   │   │   ├── storage/              # Modular SQLite persistence
│   │   │   │   ├── db.py             # Thread-tracked pool, BEGIN IMMEDIATE transactions, backup/reset
│   │   │   │   ├── schema.py         # PRAGMA user_version = 6 entrypoints
│   │   │   │   ├── schema_ddl.py     # 9-table DDL definitions
│   │   │   │   ├── migrations.py     # In-place v4/v5 -> v6 schema migrations
│   │   │   │   ├── vocabulary.py     # Vocabulary repository facade composing queries, writes, and Anki export
│   │   │   │   ├── vocabulary_queries.py # Vocabulary reads, stage filters, search, and Anki CSV queries
│   │   │   │   ├── vocabulary_writes.py  # Vocabulary saves, updates, deletes, and FSRS card creation
│   │   │   │   ├── stage_sql.py      # Shared SQL stage-classification predicates
│   │   │   │   ├── reviews.py        # Card grading, review log, atomic undo
│   │   │   │   ├── reading.py        # Progress, lookups, 30-day activity, streak, stats
│   │   │   │   ├── ops.py            # Prompt-versioned AI cache and background job persistence
│   │   │   │   └── search_text.py    # Accent-folded vocabulary search helpers
│   │   │   ├── api/                  # FastAPI HTTP/SSE layer
│   │   │   │   ├── __init__.py       # create_app(), lifespan, JS MIME static handler
│   │   │   │   ├── deps.py           # get_app(), require_tutor(), require_weave_tutor(), require_article()
│   │   │   │   ├── errors.py         # Structured HTTP exception handlers
│   │   │   │   ├── middleware.py     # Host/CSRF guard, extension CORS allowlist, request IDs
│   │   │   │   ├── probes.py         # Endpoint connectivity probes for Settings Test connection
│   │   │   │   ├── sse.py            # Shared cached SSE streaming helper for tutor endpoints
│   │   │   │   ├── schemas/          # Pydantic request models (common, exercises, imports, jobs, library, system, tts, vocabulary)
│   │   │   │   └── routes/           # system, library, vocabulary, exercises, imports, transfer, jobs, tts (8 modules)
│   │   │   ├── services/             # Application service orchestration
│   │   │   │   ├── imports.py        # URL/file/text/clip import coordination
│   │   │   │   ├── library.py        # Library catalogue & article payload assembly
│   │   │   │   ├── library_files.py  # Writable library file lifecycle helpers
│   │   │   │   ├── lookup.py         # Offline + LLM word lookup and deep dictionary resolution
│   │   │   │   └── vocabulary/       # Modular vocabulary service package (article_glossary, csv_export, deck, review_cloze)
│   │   │   ├── diglot/               # Diglot Markdown parser, anchors, inline glosses, span segmenter & corpus helpers
│   │   │   ├── net/                  # Shared stdlib HTTP transport (pinned-DNS SSRF, redirect/auth guards, decompression caps, pool, policy)
│   │   │   ├── fetch/                # Charset/HTML/JSON-LD readability extractor, anti-bot diagnostics, and local .epub/.txt/.md reader
│   │   │   ├── ingest/               # Modular ImportSource (url/html/text) -> woven Markdown pipeline (models, sources, chunking, prompts, weave, salvage, scoring, assemble, finalize, cache, concurrency, pipeline, compat)
│   │   │   ├── llm/                  # OpenAI-compatible HTTP client, streaming SSE, capabilities & thinking/protocol helpers
│   │   │   ├── tts/                  # Pluggable OpenAI-compatible TTS package (service, client, presets, disk_cache, voices, voice_cache, voice_overrides, voice_probe, voice_resolver) & LRU disk cache (data/tts_cache/)
│   │   │   ├── runtime.py            # Thread-safe App container (hot model reload, glossary cache, singleflight lookup)
│   │   │   ├── server.py             # Compatibility facade exporting app, App, ctx, schemas, and route callables
│   │   │   ├── store.py              # Store facade composing storage repositories
│   │   │   ├── config/               # Settings facade package (paths, server_info, persistence, panel, endpoints, settings; each < 200 lines)
│   │   │   ├── cache_keys.py         # Deterministic prompt-versioned cache key builders
│   │   │   ├── errors.py             # Shared domain exception hierarchy
│   │   │   ├── logging_setup.py      # Structured logging & request-ID correlation setup
│   │   │   ├── vocab.py              # Stemming, known-stage mapping, and text vocabulary coverage
│   │   │   ├── glossary/             # Offline layered morphological glossary package (models, index, extract, layered, cache)
│   │   │   ├── surface_aids.py       # Shared surface punctuation normalization, exact-surface checks, and reading-aid backfill
│   │   │   ├── deck_view_cache.py    # Thread-safe per-pair deck view cache
│   │   │   ├── lexicon/              # Read-only offline SQLite lexicon package (morphology, han_vocab, pivot, reader, manager)
│   │   │   ├── library.py            # Unified read-only corpus + writable imported library catalogue
│   │   │   ├── library_coverage.py   # Per-article vocabulary coverage & next-lesson helpers
│   │   │   ├── model_registry.py     # Thread-safe hot-reloadable LLM/TTS client registry
│   │   │   ├── levels.py             # CEFR levels, target-share presets (15% to 75%), and weave grains
│   │   │   ├── transfer.py           # diglot/1 portable Markdown export, digest verification, and import
│   │   │   ├── tutor.py              # Chat LLM prompts, streaming helpers, and PROMPT_VERSION cache keys
│   │   │   ├── srs.py                # Pure-Python FSRS-4.5 spaced repetition scheduler
│   │   │   └── jobs/                 # Bounded thread-pool job manager package (models, events, persistence, manager)
│   │   └── tests/                    # Core pytest suite
│   ├── ui/static/                    # Zero-build frontend (index.html, tokens.css, components.css, style.css, js/, brand/, fonts/, vendor/espeak-phonemizer/)
│   ├── extension/                    # Zero-build MV3 browser extension (manifest.json, capture.js, service-worker.js, popup, options, vendor/, icons/)
│   ├── web/run.py                    # CLI & Uvicorn server entrypoint
│   └── win/                          # Windows desktop shell (diglota_win/), PyInstaller specs, installer/uninstaller & tests/
├── corpus/                           # 172 starter lessons (8 en-es, 6 en-fr, 6 ja-ko, 5 each for en-ja/en-ko/en-de/en-zh/en-it/en-pt/en-ru/en-ar + 112 reverse-to-English, cross-CJK & European)
├── lexicons/                         # Prebuilt concept-pivot offline SQLite lexicon (pivot.db, ~6.4 MB covering all 110 ordered pairs of all 11 built-in profiles)
├── tests/js/                         # Node.js built-in test runner unit tests (*.test.mjs) for UI, extension, and ui_verify.mjs
├── assets/                           # Brand SVG sources & README screenshots
├── tools/                            # bench_hotpaths.py, build_lexicons.py, lexicon_qa.py, lexicon_seed_ar_vocalized.py, lexicon_seed_concepts.py, lexicon_seed_data.py, lexicon_seed_expansion.py, lexicon_seed_new_langs.py, segment_qa.py, segment_preview.py, ui_verify.mjs, ui_import_test.py, sync_extension_assets.py, build_extension.py, publish.py
├── docs/                             # ARCHITECTURE.md, LANGUAGE_PAIRS.md, API.md, DEVELOPMENT.md
├── pyproject.toml                    # Ruff, Mypy, and pytest coverage configuration
├── pytest.ini                        # Pytest testpaths and pythonpath configuration
├── run.py                            # Root launcher delegating to packages/web/run.py
└── Open Diglota.vbs                  # Windows windowless browser launcher
```

---

## 3. Core architectural invariants

1. **Two roots (`PROJECT_ROOT` and `BUNDLE_ROOT`).**
   - Configured in [`packages/core/app/config/`](../packages/core/app/config/).
   - `PROJECT_ROOT` holds writable user state (`data/`, `corpus/`, `.env`). In a frozen PyInstaller build (`sys.frozen`), it resolves to the directory containing `Diglota.exe`.
   - `BUNDLE_ROOT` holds read-only shipped assets (`packages/ui/static/`). When frozen, it resolves to `sys._MEIPASS`.
2. **One engine across all surfaces.**
   - Web (`run.py`), Windows VBS (`Open Diglota.vbs`), and Windows Desktop (`packages/win/diglota_win/shell.py`) run the same FastAPI `app` from `app.server`. The desktop shell prefers loopback ports `18787..18791` (falling back to `:0` on contention) so it never collides with a web instance on port `8787` while remaining auto-discoverable by the browser extension. Both surfaces publish atomic `data/server.json` after binding succeeds and clean it up on exit.
3. **Settings precedence and secret containment.**
   - `data/settings.json` (written atomically via temp file and `os.replace`) overlays `.env` and `DIGLOT_ENV_FILE`. Setting a panel value to `""` deletes the override and falls back to the environment.
   - All API key fields on `Settings` and `LLMEndpoint` carry `repr=False`. `GET /api/settings` returns `key_set` and a masked `key_hint`, never raw key material.
   - Changing a role's base URL origin clears any inherited key for that role unless a new key is explicitly supplied. Localhost and private LAN endpoints do not require an API key.
4. **Role-based LLM routing (`default`, `lookup`, `weave`).**
   - `default` (`LLM_*`) handles streaming explanations, sentence translations, and fallback lookups or weaving.
   - `lookup` (`LOOKUP_LLM_*`, editable in **Settings**) optionally routes word lookups to a fast local model such as Ollama or LM Studio.
   - `weave` (`WEAVE_LLM_*`, optional `.env` override) optionally routes article weaving to a stronger model.
   - Concurrent lookups for the same word coalesce through singleflight locking in `App._ask_tutor()`.
5. **Prompt-versioned caching.**
   - Cached by `tutor.cache_key(feature, ...)` (`PROMPT_VERSION`): word glosses, grammar explanations, sentence translations, cloze candidates, and weave chunks.
   - Transient failures during `deep=True` word lookups do not overwrite an existing valid cached gloss.
6. **Zero-build native ES modules on the frontend.**
   - `packages/ui/static/index.html` loads `<script type="module" src="/static/js/main.js"></script>`.
   - `packages/core/app/api/__init__.py` registers `mimetypes.add_type("text/javascript", ".js")` and `mimetypes.add_type("text/javascript", ".mjs")` and sets `Content-Type: text/javascript; charset=utf-8` and `Cache-Control: no-cache` on `.js` and `.mjs` responses so Windows registry overrides cannot break ES module execution in Edge WebView2 or Chrome (including vendored phonemizer assets under `packages/ui/static/vendor/espeak-phonemizer/`).
   - `tools/sync_extension_assets.py` syncs **15** canonical frontend files (`SYNC_MAP`) from `packages/ui/static/` into `packages/extension/vendor/` — `tokens.css`, `components.css`, `dom.js`, `busy-action.js`, `diag.js`, `api.js`, `weave-controls.js`, `job-card.js`, `job-list-reconciler.js`, `text-utils.js`, `theme.js`, `job-status.js`, `poller.js`, `brand/diglota-mark.svg`, and `brand/diglota-mark-night.svg` — alongside **4** PNG icons (`16`, `32`, `48`, `128`) in `packages/extension/icons/` and the auto-generated `packages/ui/static/js/lib/default-pair.js` fallback snapshot (enforced by `python tools/sync_extension_assets.py --check` and `test_extension_sync.py`).
   - `packages/ui/static/js/lib/api.js` is a pure HTTP transport wrapper (synced to the extension), while `packages/ui/static/js/lib/glossary-cache.js` owns web-only glossary, article-lexicon, and IPA caching.
   - `packages/ui/static/js/lib/language.js` is a compatibility facade over `packages/ui/static/js/lib/language-state.js` (backed by `packages/ui/static/js/lib/language-catalog.js`, `packages/ui/static/js/lib/language-reading-aids.js`, `packages/ui/static/js/lib/language-orthography.js`, and `packages/ui/static/js/lib/language-bidi.js`), `packages/ui/static/js/lib/language-stemmer.js`, `packages/ui/static/js/lib/language-tokenize.js`, `packages/ui/static/js/lib/study-text.js`, and `packages/ui/static/js/lib/speech-voices.js`; `packages/ui/static/js/lib/bilingual-runs.js` unifies bilingual DOM run extraction; TTS playback and voice picking are split across `packages/ui/static/js/lib/speech.js` (`speech-audio-player.js`, `speech-bilingual.js`, `speech-engine.js`, `speech-neural.js`, `speech-prefetch.js`, `speech-presenter.js`, `speech-reader.js`, `speech-text.js`, `speech-transport.js`, `speech-web.js`, `speech-web-voices.js`), `packages/ui/static/js/lib/voice-picker.js`, and `packages/ui/static/js/modals/settings-tts.js` (`neural-panel.js`, `presets.js`, `preview.js`, `voice-controls.js`, `voices.js`), with Kokoro in-browser neural TTS split across `packages/ui/static/js/lib/browser-neural-tts.js` (`browser-neural-cache.js`, `browser-neural-state.js`, `browser-neural-worker.js`) and `packages/ui/static/js/lib/kokoro-catalog.js`, `packages/ui/static/js/lib/kokoro-chunking.js`, `packages/ui/static/js/lib/kokoro-worker-controller.js`, and `packages/ui/static/js/lib/kokoro-worker.js`; shared UI components include `packages/ui/static/js/components/pair-switcher.js` and lookup popovers split across `packages/ui/static/js/components/popover-shell.js`, `packages/ui/static/js/components/lookup-entry-view.js`, `packages/ui/static/js/components/popover-save.js`, and `packages/ui/static/js/components/lookup-popover.js`; reader prose, vocabulary, and reading-aid hydration are layered across `packages/ui/static/js/components/adaptive-prose.js`, `packages/ui/static/js/views/reader/prose-renderer.js`, `packages/ui/static/js/views/reader/aid-dom.js`, `packages/ui/static/js/views/reader/aid-hydration.js`, `packages/ui/static/js/views/reader/vocab-state.js`, and `packages/ui/static/js/views/reader/vocab-actions.js`; library and saved-words views use `packages/ui/static/js/views/library/starter-presets.js` and `packages/ui/static/js/views/cards/templates.js`; and the browser extension popup decomposes capture and pair switching across `packages/extension/lib/popup-capture.js`, `packages/extension/lib/popup-capture-request.js`, `packages/extension/lib/popup-capture-view.js`, `packages/extension/lib/popup-pair.js`, and `packages/extension/lib/popup-pair-helpers.js`. Language profiles drive script tokenization, prose `dir`/RTL target spans, and declarative reading aids (`ipa` phonetic cues for Italian, Portuguese, and Russian; `stress` inline stress marks for Russian; `tashkeel` vocalization/transliteration for Arabic; `furigana`, `pinyin`, and `hanja` ruby for Japanese, Chinese, and Korean; `romanization` Revised Romanization for Korean) through `components/adaptive-prose.js`, `components/shell.js`, and `views/reader/prose-renderer.js`.
7. **Storage compatibility identifiers.**
   - Environment variables (`DIGLOT_*`), database filename (`data/diglot.db`), CSV export filename (`diglot-vocabulary.csv`), `localStorage` prefix (`diglot.*`), and lesson sharing format (`diglot/1`) keep the `diglot` prefix for upgrade compatibility.

---

## 4. Persistence model (`data/diglot.db`)

Managed by [`packages/core/app/storage/`](../packages/core/app/storage/) with SQLite WAL mode, `PRAGMA foreign_keys = ON`, `PRAGMA user_version = 6`, thread-tracked connections closed on `Store.close()`, and explicit `BEGIN IMMEDIATE` write transactions.

Upgrading a v5 database migrates in place by adding the nullable v6 reading-aid columns (`reading`, `hanja`, `ipa`, `pronunciation_note`) to `words` and `meta` to `jobs` while preserving all existing rows. Upgrading a v4 database takes an online SQLite backup into `data/backups/` and migrates in place by dropping removed peripheral tables while preserving existing core tables, creating `lookup_stats` (9 tables total), and applying v6 columns. Incompatible pre-v4 databases are backed up and recreated cleanly.

| Table | Primary key / unique | Purpose |
|---|---|---|
| `words` | `id PK`, `UNIQUE(language_pair, lemma)` | Saved vocabulary terms, lemma, gloss, POS, note, reading aids (`reading`, `hanja`, `ipa`, `pronunciation_note`), source article, context, and `language_pair`. |
| `cards` | `id PK`, `UNIQUE(word_id, kind)` | FSRS-4.5 schedule per saved word (`stability`, `difficulty`, `state`, `interval_days`, `reps`, `lapses`, `last_review`, `due_at`). |
| `reviews` | `id PK` | Append-only review log (`card_id`, `rating`, `reviewed_at`, `elapsed_ms`, `prev_state` snapshot for atomic undo). |
| `article_progress` | `PK(language_pair, slug)` | Scroll `position`, `completed_at`, `last_opened_at`, and `seconds_spent`. |
| `events` | `id PK` | Daily activity ledger (`read`, `review`) scoped by `language_pair`. |
| `cache` | `key PK` | Prompt-versioned JSON cache for glosses, explanations, translations, cloze, and weave chunks. |
| `lookups` | `id PK` | Dictionary lookup history (drives `2+` lookup suggestions in Library and Progress). |
| `lookup_stats` | `PK(language_pair, lemma)` | Materialized per-pair lookup frequency aggregates maintained by trigger on `lookups` (accelerates `2+` lookup suggestions). |
| `jobs` | `id PK` | Persistent background import job history (`queued`, `running`, `done`, `failed`, `cancelled`, plus JSON `meta`). |

---

## 5. Security and concurrency boundaries

- **Same-origin CSRF and extension guard.** `same_origin_csrf_guard` enforces loopback `Host` headers (blocking DNS rebinding) and rejects cross-origin `POST`, `PUT`, `PATCH`, and `DELETE` requests from external websites. Valid `chrome-extension://` and `moz-extension://` origins (optionally pinned via `DIGLOT_ALLOWED_EXTENSION_IDS`) receive CORS headers only on an explicit clipping/job route allowlist and must send `X-Diglota-Request: 1` on mutations.
- **SSRF and payload caps (`net/` / `fetch/`).** Rejects non-`http(s)` schemes and loopback, private, link-local, multicast, reserved, or non-global IP targets across initial requests and HTTP redirects with pinned-DNS connections. Enforces a 5 MiB wire cap and 20 MiB decompression cap.
- **XSS and CSV formula defense.** Frontend validates `http(s):` via `safeHttpUrl()` before rendering external article links. `/api/export.csv` prefixes cells starting with `=`, `+`, `-`, `@`, `\t`, `\r`, or `\n` — or whose left-stripped text begins with `=`, `+`, `-`, or `@` — with `'`.
- **Thread safety and clean shutdown.** `App` synchronizes model reloads (`_model_lock`), glossary rebuilds (`_glossary_lock`), and singleflight lookup coalescing (`_inflight_lock`). `JobManager.stop()` wakes every open `/api/jobs/stream` subscriber with a sentinel so SSE streams exit immediately on shutdown.
