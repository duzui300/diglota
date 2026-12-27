# Extending Diglota to New Language Pairs

Diglota uses a modular profile-first language architecture in [`packages/core/app/languages/`](../packages/core/app/languages/) paired with a lightweight client helper in [`packages/ui/static/js/lib/language.js`](../packages/ui/static/js/lib/language.js).

Built-in and composed starter pairs out of the box (73 starter lessons total — 40 across the 7 built-in pairs plus 33 A1–B1 lessons across 6 reverse-to-English and 5 cross-CJK pairs):

- **`en-es`** (English to Spanish). Default same-script pair with 8 starter lessons.
- **`en-fr`** (English to French). Same-script pair with 6 starter lessons.
- **`ja-ko`** (Japanese to Korean, alias `jp-kr`). Cross-script pair with 6 starter lessons.
- **`en-ja`** (English to Japanese). Cross-script pair with 5 starter lessons.
- **`en-ko`** (English to Korean). Cross-script pair with 5 starter lessons.
- **`en-de`** (English to German). Same-script pair with 5 starter lessons.
- **`en-zh`** (English to Chinese). Cross-script pair with 5 starter lessons and inline `pinyin` ruby reading aid.

Runtime profiles without bundled starter lessons: **Italian (`it`)**, **Portuguese (`pt`)**, **Russian (`ru`)**, and **Arabic (`ar`, `direction="rtl"`)**. They compose with any of the 11 profiles into 110 ordered pairs and work immediately with imported `.md` lessons or AI-woven lessons. Italian, Portuguese, and Russian declare an inline `ipa` phonetic reading aid (default off), while Arabic declares a `tashkeel` ruby reading aid (default `adaptive`, with `all` and `off` modes) and right-to-left prose support. The 42 prebuilt lexicons cover the 7 starter-corpus profiles. The CJK starter lessons (`en-zh`, `en-ja`, `en-ko`, `ja-ko`) already carry inline ruby markup for Pinyin, Furigana, and Hanja, and the reader toolbar exposes Auto / All / Off controls per active reading aid.

---

## 1. Architecture overview

Language rules are separated into single-language profiles and thin pair builders:

| Module | Responsibility |
|---|---|
| [`languages/types.py`](../packages/core/app/languages/types.py) | `ReadingAid`, `LanguageProfile` (including script-aware `split_sentences()` and `count_units()`), and `LanguagePair`. |
| [`languages/segmenters.py`](../packages/core/app/languages/segmenters.py) | `DiglotSegmenter` protocol, shared two-state `viterbi_decode()`, `SameScriptHMMSegmenter`, and `CrossScriptSegmenter`. |
| [`languages/text.py`](../packages/core/app/languages/text.py) | Unicode-safe `slugify_text()`, `fold_text()`, `strip_ruby_markup()`, head/content-word extraction, and preview/sentence helpers (`join_sentences()`, `shorten_preview()`). |
| [`languages/scripts.py`](../packages/core/app/languages/scripts.py) | `script_predicate()` Unicode writing-system character predicates (`latin`, `cjk`, `kana`, `hangul`, `cyrillic`, `arabic`, `greek`, `devanagari`, `thai`, `hebrew`). |
| [`languages/stemmer.py`](../packages/core/app/languages/stemmer.py) | Declarative rule-based stemmer engine serialized to the frontend (`language-stemmer.js`) for Python–JS parity. |
| [`languages/prompts.py`](../packages/core/app/languages/prompts.py) | `tutor_system_prompt()` and `translation_system_prompt()` parameterized by language pair. |
| [`languages/phonetics/`](../packages/core/app/languages/phonetics/) | Deterministic broad IPA transcription (`ar.py`, `de.py`, `de_notes.py`, `en.py`, `en_data.py`, `en_notes.py`, `es.py`, `es_notes.py`, `fr.py`, `fr_notes.py`, `ipa.py`, `it.py`, `pt.py`, `ru.py`), `deterministic_ipa()`, `normalize_ipa()`, and `resolve_surface_ipa()`. |
| [`languages/profiles/`](../packages/core/app/languages/profiles/) | One file per language (`en.py`, `es.py`, `fr.py`, `ja.py`, `ko.py`, `de.py`, `zh.py`, `it.py`, `pt.py`, `ru.py`, `ar.py` — 11 profiles, including `direction="rtl"` for Arabic). Defined once and reusable as either base or target language (110 composable pairs). |
| [`languages/builder.py`](../packages/core/app/languages/builder.py) | `build_pair(base, target, ...)` automatically picks `CrossScriptSegmenter` when `base.script != target.script` or `SameScriptHMMSegmenter` when same-script, inherits profile CEFR/weave guidance, and generates default shelves if omitted. |
| [`languages/pairs/`](../packages/core/app/languages/pairs/) | Thin pair definitions (`en_es.py`, `en_fr.py`, `ja_ko.py`, `en_ja.py`, `en_ko.py`, `en_de.py`, `en_zh.py`) holding optional custom shelves, CEFR overrides, weave examples, and aliases. |
| [`languages/registry.py`](../packages/core/app/languages/registry.py) | Thread-safe `LanguageRegistry` supporting `register_profile()`, `register_pair()`, `create_pair(base_code, target_code)`, and profile/pair alias resolution (such as `jp` -> `ja`, `kr` -> `ko`, `jp-kr` -> `ja-ko`). |

All registered pairs and profiles are served to the frontend via `GET /api/languages`.

---

## 2. Composing a new pair from existing profiles (1 call)

When both languages already exist in `languages/profiles/` (for example `fr` and `es`, or `ko` and `ja`), create and register the pair in one line:

```python
from app.languages import create_pair

create_pair("fr", "es")
create_pair("ko", "ja")
```

`create_pair()` looks up both profiles, chooses the matching segmenter (`SameScriptHMMSegmenter` for `fr-es`, `CrossScriptSegmenter` for `ko-ja`), generates default shelves, and registers the pair.

---

## 3. Adding a new language profile (e.g., `nl` or `pl`)

1. **Create `packages/core/app/languages/profiles/<code >.py`** with one `LanguageProfile`:
   - Set `code`, `name`, `native_name`, `script` (`latin`, `cjk`, `kana`, `hangul`, `cyrillic`, `arabic`, `greek`, `devanagari`, `thai`, `hebrew`), `direction` (`"ltr"` or `"rtl"`), `word_spaced`, `cased`, `word_pattern`, `sentence_end_pattern`, `stopwords`, and `tts_locales`.
   - For right-to-left scripts, set `direction="rtl"`; the UI marks RTL target spans, flips target-only prose direction, and keeps ruby transliteration aligned. Declare optional `reading_aids` (`ReadingAid`) — `kind="phonetic"` renders inline IPA cues (as in `it`, `pt`, `ru`), while `kind="ruby"` renders inline ruby annotations (as in `ar` tashkeel and `zh` pinyin). The API and reader pick these up automatically from the profile.
   - For same-script languages (such as Dutch `nl` or Polish `pl`), also supply `hmm_words`, `hmm_suffixes`, `accent_chars`, optional `nouns_capitalized`, and optional declarative `stem_rules`.
   - For unspaced scripts (such as Thai `th`, or built-in Chinese `zh` / Japanese `ja`), supply a `tokenizer` (or rely on the built-in 2-character chunk fallback in `count_units()`).
2. **Export the profile** in `packages/core/app/languages/profiles/__init__.py` and add it to `BUILTIN_PROFILES`.
3. **Create a pair file** in `packages/core/app/languages/pairs/<base>_<target>.py` calling `build_pair(BASE_PROFILE, TARGET_PROFILE, ...)`, then add it to `BUILTIN_PAIRS` in `packages/core/app/languages/pairs/__init__.py`.

```python
from app.languages import LanguageProfile, build_pair, register_pair, register_profile
from app.languages.profiles import EN_PROFILE

NL_PROFILE = LanguageProfile(
    code="nl",
    name="Dutch",
    native_name="Nederlands",
    script="latin",
    direction="ltr",
    word_spaced=True,
    cased=True,
    word_pattern=r"[A-Za-zÀ-ÖØ-öø-ÿ]+",
    stopwords=frozenset({"de", "het", "een", "van", "in", "en", "op", "te", "dat", "die", "voor", "met", "is", "zijn"}),
    sentence_end_pattern=r"[.!?…]+[\"'”’)\]]*",
    sentence_punct=".!?…\"'“‘-–—(",
    tts_locales=("nl-NL", "nl-BE", "nl"),
    tts_rate=0.95,
)

register_profile(NL_PROFILE)
register_pair(build_pair(EN_PROFILE, NL_PROFILE))
```

---

## 4. Lesson front matter and storage conventions

### Markdown front matter

Lessons default to `en-es` when no language pair is declared. Declare any pair (or registered alias) in the front-matter block:

```markdown
### Article Identification & Preview

- **Article Title:** 朝の市場で交わすあいさつ
- **Author:** Diglota Editorial
- **Language Pair:** ja-ko
```

`diglot.parse_article()` resolves the pair (logging a warning if unknown), splits unspaced script boundaries cleanly, and attaches inline glosses in `(*...*)` to the preceding target-language span. Non-ASCII titles automatically generate collision-free ASCII slugs with a deterministic short hash.

### SQLite schema (`user_version = 6`)

The 9 SQLite tables (`words`, `cards`, `reviews`, `article_progress`, `events`, `cache`, `lookups`, `lookup_stats`, `jobs`) are defined in [`packages/core/app/storage/schema_ddl.py`](../packages/core/app/storage/schema_ddl.py): eight pair-scoped tables are isolated by `language_pair` (`UNIQUE(language_pair, lemma)` on `words`, `PRIMARY KEY(language_pair, slug)` on `article_progress`, `PRIMARY KEY(language_pair, lemma)` on `lookup_stats`), while `cache` isolates entries via prompt-versioned keys (`key PRIMARY KEY`) rather than a `language_pair` column.

### Activating a pair via environment

Set `DIGLOT_PAIR` in `.env` or switch live from the top bar:

```env
DIGLOT_PAIR=ja-ko
```
