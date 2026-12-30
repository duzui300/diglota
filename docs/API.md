# Diglota HTTP and SSE API reference

All endpoints are served by the local FastAPI application ([`packages/core/app/api/`](../packages/core/app/api/)) bound to `127.0.0.1`. API keys never leave the server.

### Requirement tags

- **Offline** works with no API keys configured.
- **AI model** requires a configured OpenAI-compatible endpoint (`LLM_*`, or `LOOKUP_LLM_*` / `WEAVE_LLM_*` for role-specific endpoints) and returns HTTP `503` when unset.

### Security note

Every request validates that the `Host` header targets loopback (`127.0.0.1`, `localhost`, or `::1`), blocking DNS rebinding. All mutating routes (`POST`, `PUT`, `PATCH`, `DELETE`) pass through `same_origin_csrf_guard` in [`packages/core/app/api/middleware.py`](../packages/core/app/api/middleware.py), which rejects external `http(s)` origins with HTTP `403` and emits no CORS headers for websites. Valid `chrome-extension://` and `moz-extension://` origins (optionally restricted via `DIGLOT_ALLOWED_EXTENSION_IDS`) receive echoed CORS and Private Network Access headers only on the clipping and job route allowlist (`GET /api/status`, `/api/languages`, `/api/import/options`, `/api/jobs`, `/api/jobs/{id}`; `POST /api/import/preview`, `/api/import/inspect`, `/api/import`, `/api/import/pair`, `/api/jobs/{id}/cancel`; `DELETE /api/jobs/{id}`), and must send `X-Diglota-Request: 1` on mutations. Extension origins receive HTTP `403` on `/api/settings`, `/api/reset`, `/api/quit`, `/api/article/*`, `/api/transfer/*`, `/api/words`, `/api/word/*`, and `DELETE /api/jobs`.

---

## 1. System, languages, and settings (`api/routes/system.py`)

| Method | Path | Tier | Description |
|---|---|---|---|
| `GET` | `/api/status` | Offline | App identity (`app`, `version`, `mode`), server readiness, article, word, and due counts, configured LLM role summaries, active language pair, registered pair/profile summaries, `starter_pairs`, and conditional `starter_presets` (included only when the active pair has no starter lessons to keep payload size compact). Never returns raw API keys. |
| `GET` | `/api/languages` | Offline | Lists registered built-in language pairs (`en-es`, `en-fr`, `ja-ko`, `en-ja`, `en-ko`, `en-de`, `en-zh`, `en-it`, `en-pt`, `en-ru`, `en-ar`), all 11 single-language profiles (`en`, `es`, `fr`, `ja`, `ko`, `de`, `zh`, `it`, `pt`, `ru`, `ar` — composable into 110 ordered pairs, including RTL Arabic and declarative `reading_aids` metadata), native `starter_presets` keyed by profile code, and the active pair ID. |
| `GET` | `/api/settings` | Offline | Returns active pair and non-secret settings for `llm` (default), `lookup_llm`, `weave_llm`, and `tts` (`ready`, `local`, `key_set`, masked `key_hint`, `from`, `override`). |
| `POST` | `/api/settings` | Offline | Saves overrides (`llm_*`, `lookup_llm_*`, `weave_llm_*`, `tts_*`, `active_pair`) atomically to `data/settings.json` and hot-reloads AI clients. An empty string clears an override back to `.env`. |
| `POST` | `/api/settings/test` | Offline (probes target endpoint) | Sends a short test completion (`Reply with OK.`) against the default, lookup, or weave endpoint and returns `{ok, latency_ms, model, detail}` with secret scrubbing on errors. |
| `POST` | `/api/reset` | Offline | Takes an online SQLite backup under `data/backups/` and clears accumulated study records while leaving lessons on disk untouched. |
| `POST` | `/api/quit` | Offline | Gracefully shuts down the local server when started with a shutdown hook (`run.py`, `Open Diglota.vbs`, or Windows desktop shell). Returns `501` if unmanaged. |

---

## 2. Library, reading, and progress (`api/routes/library.py`)

| Method | Path | Tier | Description |
|---|---|---|---|
| `GET` | `/api/library` | Offline | Active-pair article catalogue with shelf, vocabulary coverage, reading progress, word and due counts, and `worth_saving` (words looked up `2+` times and not yet saved). |
| `GET` | `/api/article/{slug}` | Offline | Full parsed article with blocks, spans, focus vocabulary, known terms, `known_stages` map for adaptive glosses, progress, and coverage. |
| `DELETE` | `/api/article/{slug}` | Offline | Deletes an app-imported lesson inside `data/library/` and forgets its reading progress while keeping saved words. Refuses (`409`) to delete user-owned files in `corpus/` or multi-passage files. |
| `POST` | `/api/article/{slug}/progress` | Offline | Saves scroll `position` (`0.0` to `1.0`), `seconds`, and `completed` flag, and records a `read` activity event. |
| `GET` | `/api/stats` | Offline | Lightweight progress summary for the active pair: finished and started article counts, target words read, deck stage counts, due count, streak, 30-day activity series, frequent lookups, and reading history. |

---

## 3. Vocabulary, glossary, and FSRS-4.5 review (`api/routes/vocabulary.py`)

| Method | Path | Tier | Description |
|---|---|---|---|
| `POST` | `/api/word/lookup` | Offline (glossary/cache) or Lookup AI model on miss / `deep=true` | Resolves a word cheapest-source-first (exact, fold, or lemma cache, then offline glossary, then stem cache, then Lookup LLM with singleflight coalescing) and logs the lookup. Accepts JSON `{term, sentence, slug, pair, deep, fresh}`; `fresh=true` bypasses cached failures. |
| `GET` | `/api/glossary` | Offline | Compact whole-word local glossary index for zero-latency clicks in the reader (pass optional `?slug=...` to merge article-scoped offline SQLite lexicon entries). |
| `GET` | `/api/glossary/article/{slug}` | Offline | Returns article-scoped offline SQLite lexicon entries and a deterministic IPA map for uncovered target words in `slug`. |
| `GET` | `/api/lookups?minimum=2` | Offline | Frequently looked-up unsaved words for the active pair (stopword-filtered). |
| `POST` | `/api/word/save` | Offline | Idempotently saves a word for the active language pair and creates its FSRS-4.5 recall card. |
| `GET` | `/api/words?search=...&stage=...&sort=...&limit=...&offset=...&include_preview=...` | Offline | Lists up to `2,000` saved words for the active pair with optional `stage` filter, `sort` order, `limit`/`offset` pagination, optional `include_preview` toggle, FSRS stage, interval preview, and accent-folded search across term, gloss, lemma, POS, context, and article title. |
| `PATCH` | `/api/word/{word_id}` | Offline | Updates editable fields (such as gloss, POS, note, reading, hanja, IPA, pronunciation note, or context) on an existing saved word. |
| `DELETE` | `/api/word/{word_id}` | Offline | Deletes a saved word and cascades to its cards and reviews. |
| `GET` | `/api/export.csv` | Offline | Downloads an Anki-compatible UTF-8 CSV (`diglot-vocabulary.csv`) with spreadsheet formula-prefix neutralization. |
| `GET` | `/api/vocabulary-index` | Offline | Maps library article slugs to saved deck words appearing in their focus vocabulary. |
| `GET` | `/api/review?limit=40&new=12` | Offline | Returns due FSRS cards plus up to `new` fresh cards for the active pair, backfilling context sentences from the source article when missing. |
| `POST` | `/api/review/{card_id}` | Offline | Submits an FSRS-4.5 rating (`again`, `hard`, `good`, `easy`) and optional `elapsed_ms`. Returns updated schedule, button previews, and `review_id` for undo. |
| `POST` | `/api/review/undo` | Offline | Atomically restores the card state saved in `reviews.prev_state` for the latest review of that card (`409` if a newer review already exists). |
| `POST` | `/api/review/cloze` | Offline (cache) or Lookup/Default AI model | Generates and caches a clean cloze blank for a Produce review sentence when regex matching cannot safely blank an irregular form. |

---

## 4. Tutor assist (`api/routes/exercises.py`)

| Method | Path | Tier | Description |
|---|---|---|---|
| `POST` | `/api/explain` | Default AI model | Returns a concise grammar or usage explanation for a selected phrase (cached by prompt version and pair). |
| `POST` | `/api/explain/stream` | Default AI model | Streams a grammar or usage explanation token by token over Server-Sent Events (`delta`, `done`, `error`). |
| `POST` | `/api/translate` | Default AI model | Translates selected text into a target language code or name (`en`, `es`, `fr`, `ja`, `ko`, and others). Cached by prompt version and pair. |
| `POST` | `/api/translate/stream` | Default AI model | Streams a sentence translation token by token over Server-Sent Events (`delta`, `done`, `error`). |

---

## 5. Import and weaving (`api/routes/imports.py`)

| Method | Path | Tier | Description |
|---|---|---|---|
| `POST` | `/api/import` | Weave/Default AI model | Queues a background job to weave an SSRF-checked `url`, browser-captured `html` snapshot (up to 4 MiB), or pasted `text` (up to 500 KiB) into a diglot Markdown lesson. Exactly one of `url`, `html`, or `text` is required. Returns `{job_id, status, queued}`. |
| `POST` | `/api/import/inspect` | Offline | Dry-run article extraction without requiring an AI model. Accepts exactly one of `url`, `html`, or `text` plus optional `source_url` and `title_hint`, returning `{ok, title, byline, lang, canonical_url, source_url, words, paragraphs, headings, excerpt, plain_text, warnings, dropped_citations}` or HTTP `422` with coded diagnostics (`code`, `status_code`, `suggest_extension`). |
| `POST` | `/api/import/extract` | Offline | Extracts text and selectable chapters from a base64-encoded local `.epub`, `.txt`, or `.md` file, detecting pre-woven `diglot/1` lessons. |
| `GET` | `/api/import/options` | Offline | Returns CEFR levels, target-share presets and bounds, and weave modes for the active pair. |
| `POST` | `/api/import/pair` | Offline | Switches the active language pair (also allowlisted for the Diglota Clipper extension) and hot-reloads active-pair state. |
| `POST` | `/api/import/preview` | Offline | Returns a one-line summary of the selected level, target share, and weave mode. |

---

## 6. Lesson export and `.md` sharing (`api/routes/transfer.py`)

| Method | Path | Tier | Description |
|---|---|---|---|
| `GET` | `/api/transfer/export/{slug}?creator=...` | Offline | Downloads a `diglot/1` stamped Markdown lesson (`.md` attachment). |
| `POST` | `/api/transfer/inspect` | Offline | Inspects a shared `.md` lesson without importing: verifies digest, checks duplicates, and measures vocabulary coverage. Also mounted at `POST /api/share/inspect`. |
| `POST` | `/api/transfer/import` | Offline | Synchronously saves a verified shared `.md` lesson into `data/library/` under a collision-free slug and refreshes the library. Also mounted at `POST /api/share/import`. |

---

## 7. Background jobs and SSE (`api/routes/jobs.py`)

| Method | Path | Tier | Description |
|---|---|---|---|
| `GET` | `/api/jobs` | Offline | Snapshot of running, queued, and recent finished jobs plus `active` count (`retry_params` is included only for `failed` jobs and omitted as `null` otherwise). |
| `GET` | `/api/jobs/stream` | Offline | Server-Sent Events stream (`text/event-stream`): emits an initial `snapshot` event, live `job` updates, and `: keep-alive` heartbeats. Exits cleanly on shutdown. |
| `GET` | `/api/jobs/{job_id}` | Offline | Returns status, step, progress counters, elapsed seconds, error, `retry_params` (populated only when `status == "failed"`), and result of one job. |
| `POST` | `/api/jobs/{job_id}/cancel` | Offline | Requests cooperative cancellation of a queued or running job. |
| `DELETE` | `/api/jobs/{job_id}` | Offline | Dismisses a finished job (`404` if missing, `409` if still running). |
| `DELETE` | `/api/jobs` | Offline | Clears all finished jobs from memory and SQLite. |

---

## 8. Pluggable Text-to-Speech (`api/routes/tts.py`)

| Method | Path | Tier | Description |
|---|---|---|---|
| `GET` | `/api/tts/voices` | Offline (probes remote TTS endpoint when configured) | Returns active saved TTS provider status, remote voice list, saved per-language (and legacy per-pair) voice overrides, built-in presets, per-language sample sentences (`samples`), reachability diagnostics, and `data/tts_cache/` stats. |
| `POST` | `/api/tts/voices/probe` | Candidate or configured TTS endpoint (CSRF-protected) | Probes a candidate or saved TTS provider (`{provider, base_url, refresh}`) for available remote voices and reachability diagnostics. |
| `POST` | `/api/tts/speak` | Configured TTS endpoint | Synthesizes speech through the configured OpenAI-compatible TTS endpoint with LRU disk caching in `data/tts_cache/` (`X-TTS-Cache: hit|miss`). |
| `POST` | `/api/tts/test` | Configured TTS endpoint | Synthesizes a short sample sentence to verify a TTS endpoint before or after saving (`X-TTS-Latency-Ms`). |
| `POST` | `/api/tts/cache/clear` | Offline | Deletes all cached TTS audio clips from `data/tts_cache/`. |
