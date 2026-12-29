"""Tests for passing a lesson to someone.

Two things are being pinned here, and they are different in kind.

The first is *fidelity*: a lesson must survive the trip out and back with the
same words, the same vocabulary notes and the same grammar notes. That is the
test that matters, and it is the one that found the bugs -- a serialiser that
emitted `**presento**un` lost the word, and a grammar block written with bullets
came back with no grammar at all. Both were invisible to every other test in the
suite, because nothing else re-reads what this app writes.

The second is *honesty*: the stamp must say who made the lesson, the digest must
notice a change without refusing the file, and an import must never quietly
overwrite a lesson the reader already has.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


from app import transfer
from app.config import corpus_dir
from app.diglot import content_fingerprint, parse_article, parse_file

CORPUS = corpus_dir()
# The reader's library lives at the workspace root, not beside the engine package.
IMPORTS = Path(__file__).resolve().parents[3] / "data" / "library"


class Entry:
    """A LibraryEntry, without building a Library around it."""

    def __init__(self, article, path=None, imported=True):
        self.article = article
        self.imported = imported
        self.path = path


def _real_lessons(folder):
    """Every lesson on disk, with the file it came from -- which is what the
    export path actually uses."""
    if not folder.is_dir():
        return []
    return [(article, path)
            for path in sorted(folder.glob("*.md"))
            if not path.name.lower().startswith("readme")
            for article in parse_file(path)]


LESSON = """### Article Identification & Preview

- **Article Title:** A Woven Lesson
- **Author:** Someone
- **Direct URL:** https://example.com/a
- **Preview:** A short preview of what this is about.
- **Register:** essay

# A Woven Lesson

**By Someone**

El arte se vuelve **más personal** (*more personal*) cada vez, y los anales (*annals*)
de la historia del arte **pintan** (*they paint*) un panorama diferente.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **volverse** / **se vuelve** (*to become*)
1. Se vuelve más difícil con el tiempo.

**Grammar Breakdown**

1. **Present Tense:** The third person singular is used for general statements.
- *Example:* "El arte se vuelve personal."
"""


LOSSY_LESSON = """### Article Identification & Preview

- **Article Title:** Italic Aside Lesson
- **Author:** Someone
- **Direct URL:** https://example.com/lossy
- **Preview:** A lesson containing an italic aside that makes regeneration lossy.

# Italic Aside Lesson

Notice (*really* important) that **el idioma** (*the language*) grows naturally.
"""

COMPILATION_LESSONS = """### Day 1

### Article Identification & Preview

- **Article Title:** First Compiled Lesson
- **Author:** Someone
- **Direct URL:** https://example.com/day-1
- **Preview:** First lesson inside a multi-lesson compilation.

# First Compiled Lesson

**By Someone**

El arte se vuelve **más personal** (*more personal*) cada vez, y los lectores
**pintan** (*they paint*) un panorama diferente.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **volverse** (*to become*)
1. Se vuelve más claro cada día.

### Day 2

### Article Identification & Preview

- **Article Title:** Second Compiled Lesson
- **Author:** Someone
- **Direct URL:** https://example.com/day-2
- **Preview:** Second lesson inside a multi-lesson compilation.

# Second Compiled Lesson

**By Someone**

Every chapter shows how **la memoria** (*the memory*) guarda cada palabra nueva
cuando el contexto **ayuda** (*helps*) al lector.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **la memoria** (*the memory*)
1. La memoria mejora con la lectura.
"""


def _write_synthetic_lessons(folder: Path, files: dict[str, str]) -> list[tuple]:
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (folder / name).write_text(content, encoding="utf-8")
    return _real_lessons(folder)


def parsed(text: str = LESSON):
    article = parse_article(text, fallback_slug="a-woven-lesson")
    assert article is not None
    return article


@pytest.mark.parametrize("source_kind", ["corpus", "imports"])
def test_every_lesson_survives_the_round_trip(source_kind, tmp_path):
    """The test that found the serialiser's bugs.

    Every real lesson (when present on disk) plus synthetic imported/corpus
    fixtures are exported and read back, and the reading text, the vocabulary
    and the grammar must all be identical.
    """
    if source_kind == "corpus":
        lessons = _real_lessons(CORPUS)
        if not lessons:
            lessons = _write_synthetic_lessons(tmp_path / "corpus", {"synthetic-corpus.md": LESSON})
    else:
        lessons = _real_lessons(IMPORTS) + _write_synthetic_lessons(
            tmp_path / "imports",
            {"synthetic-import.md": LESSON.replace("A Woven Lesson", "An Imported Lesson")},
        )
    assert lessons
    broken = []
    for article, path in lessons:
        out = transfer.export_text(Entry(article, path), creator="alice", origin="hand-made")
        back, _share, intact = transfer.verify(out)
        if back is None:
            broken.append(f"{article.slug}: unparseable")
            continue
        problems = []
        if content_fingerprint(article) != content_fingerprint(back):
            problems.append("reading text differs")
        if intact is not True:
            problems.append(f"digest mismatch ({intact})")
        if article.vocab != back.vocab:
            problems.append("vocabulary differs")
        if article.grammar != back.grammar:
            problems.append("grammar differs")
        if problems:
            broken.append(f"{article.slug}: {', '.join(problems)}")
    assert not broken, "round trip lost something:\n" + "\n".join(broken)


def test_export_prefers_the_authors_file_over_regenerating_it(tmp_path):
    """Why the export path reads a file instead of writing one.

    Regeneration from the parsed model cannot always be faithful to text that
    contains markup: a sentence with an italic aside or a malformed gloss parses
    into literal asterisks, and re-emitting them changes what they mean. Runs
    over any real lessons on disk plus a deterministic synthetic lossy lesson so
    the file-copying fallback is always exercised.
    """
    synthetic = _write_synthetic_lessons(tmp_path / "lossy", {"lossy-aside.md": LOSSY_LESSON})
    lessons = _real_lessons(IMPORTS) + _real_lessons(CORPUS) + synthetic
    lossy = 0
    for article, path in lessons:
        regenerated, _share, intact = transfer.verify(
            transfer.share_text(article, creator="alice"))
        if regenerated is not None and intact is True:
            continue
        lossy += 1
        copied, _s, copied_intact = transfer.verify(
            transfer.export_text(Entry(article, path), creator="alice"))
        assert copied is not None and copied_intact is True, article.slug
        assert content_fingerprint(copied) == content_fingerprint(article), article.slug
    assert lossy >= 1, "expected at least one lossy lesson to exercise file-copy fallback"


def test_every_real_lesson_exports_faithfully_including_compilations(tmp_path):
    """A compilation holds several lessons in one file, so export has to take the
    author's own chunk of it. Stamping the whole file would export all of them
    under one name, and regenerating the chunk is lossy."""
    synthetic = _write_synthetic_lessons(
        tmp_path / "compilations", {"synthetic-compilation.md": COMPILATION_LESSONS}
    )
    lessons = _real_lessons(IMPORTS) + _real_lessons(CORPUS) + synthetic
    assert lessons
    files = {path for _article, path in lessons}
    for article, path in lessons:
        out = transfer.export_text(Entry(article, path), creator="alice")
        back, _share, intact = transfer.verify(out)
        assert back is not None and intact is True, article.slug
        assert content_fingerprint(back) == content_fingerprint(article), article.slug
        # One lesson per export, never a whole compilation.
        assert not re.search(r"^#{1,6}\s+Day\s+\d+", out, re.M), article.slug
    assert any(len(parse_file(path)) > 1 for path in files), "expected at least one multi-lesson compilation"


def test_a_bold_word_keeps_its_surrounding_spaces():
    """`**presento**un` is not markup to the parser, and because the placeholder
    carries the text, a bold span written that way loses the word entirely."""
    text = "El arte **pintan** un panorama, y **sigue** (*continues*) igual."
    block = parsed(f"# T\n\n{text}").blocks[0]
    out = "".join(transfer._span_markup(s) for s in block.spans)
    assert "**pintan**" in out and "**sigue**" in out
    reread = parse_article(f"# T\n\n{text}", fallback_slug="x")
    assert reread is not None
    assert "pintan" in reread.blocks[0].plain
    assert "sigue" in reread.blocks[0].plain


def test_a_gloss_goes_after_the_word_not_after_the_space():
    """The gloss attaches to the span it *ends* -- the word, not the span's
    trailing space. Written after the space it lands before one instead, which
    makes it a unit of its own and glues the gloss to the next word."""
    text = "El arte **pintan** (*they paint*) un panorama diferente."
    block = parsed(f"# T\n\n{text}").blocks[0]
    out = "".join(transfer._span_markup(s) for s in block.spans)
    assert "**pintan** (*they paint*) un panorama" in out, out
    # and the whole thing survives a reparse, gloss attached to the right word
    back = parse_article(f"# T\n\n{out}", fallback_slug="t")
    assert back is not None
    assert back.blocks[0].plain == block.plain
    glossed = [s for s in back.blocks[0].spans if s.gloss]
    assert [s.gloss for s in glossed] == ["they paint"]


def test_the_anchors_are_written_in_shapes_the_parser_reads():
    """A bulleted grammar title is read as a field of the *previous* note, so a
    lesson serialised that way comes back with no grammar at all."""
    article = parsed()
    out = transfer.lesson_markdown(article)
    assert "1. **Present Tense:**" in out, out
    assert "- *Example:*" in out
    back = parse_article(f"# T\n\n{out}", fallback_slug="t")
    assert back is not None
    assert len(back.grammar) == 1
    assert back.grammar[0].title == "Present Tense"


# ------------------------------------------------------------------- digest --


def test_the_digest_ignores_front_matter():
    """Otherwise stamping a file would invalidate its own digest."""
    article = parsed()
    stamped = transfer.share_text(article, creator="alice", origin="hand-made")
    assert transfer.read_share(stamped).digest == transfer.body_digest(article)


def test_the_digest_covers_the_vocabulary_box():
    """A tampered word list is as much a change as a tampered paragraph -- the
    box is part of what the lesson teaches."""
    article = parsed()
    article.vocab[0].gloss = "something else entirely"
    assert transfer.body_digest(article) != transfer.body_digest(parsed())


def test_the_digest_covers_the_grammar_notes():
    article = parsed()
    article.grammar[0].title = "Something Else"
    assert transfer.body_digest(article) != transfer.body_digest(parsed())


def test_a_change_is_reported_without_refusing_the_file():
    """Advisory, not a verdict: hand-fixing a typo in a shared lesson is a
    reasonable thing to do, and refusing to read it would be hostile."""
    text = transfer.share_text(parsed(), creator="alice")
    edited = text.replace("panorama diferente", "panorama muy diferente")
    article, share, intact = transfer.verify(edited)
    assert article is not None, "it still parses"
    assert intact is False, "and it says so"
    assert share.creator == "alice"

    report = transfer.inspect(edited)
    assert report["ok"] is True
    assert report["intact"] is False


def test_a_file_with_no_digest_reports_no_opinion():
    article, _share, intact = transfer.verify(LESSON)
    assert article is not None
    assert intact is None, "no digest is not the same as a failing digest"


# -------------------------------------------------------------------- stamp --


def test_the_stamp_records_who_and_how():
    article = parsed()
    text = transfer.share_text(article, creator="alice", origin="woven by a model")
    share = transfer.read_share(text)
    assert share.format == transfer.FORMAT
    assert share.creator == "alice"
    assert share.origin == "woven by a model"
    assert share.created and share.digest
    assert share.foreign is False


def test_a_newer_format_is_flagged_rather_than_trusted():
    text = transfer.share_text(parsed()).replace("diglot/1", "diglot/99")
    share = transfer.read_share(text)
    assert share.foreign is True
    assert transfer.inspect(text)["foreign_format"] is True


def test_restamping_replaces_rather_than_stacks():
    """A lesson shared twice should carry one stamp, not a growing stack."""
    article = parsed()
    once = transfer.share_text(article, creator="alice")
    twice = transfer.stamp_text(once, article=article, creator="bob")
    assert twice.count("Diglot Format") == 1
    assert twice.count("Shared By") == 1
    assert transfer.read_share(twice).creator == "bob", "the newest sender wins"


def test_a_file_with_no_front_matter_gets_one():
    """A bare ``- **Field:** value`` at the top of a file with no front matter is
    read as the first line of prose, so the block has to be created."""
    article = parsed()
    bare = transfer.lesson_markdown(article)
    stamped = transfer.stamp_text(bare, article=article, creator="alice")
    assert stamped.startswith("### Article Identification & Preview")
    back, share, _intact = transfer.verify(stamped)
    assert back is not None
    assert share.creator == "alice"
    assert content_fingerprint(back) == content_fingerprint(article), "and the prose is untouched"


def test_a_files_own_format_field_is_not_ours_to_replace():
    text = LESSON.replace("- **Author:** Someone", "- **Format:** a house style\n- **Author:** Someone")
    article = parsed(text)
    stamped = transfer.stamp_text(text, article=article, creator="alice")
    assert "a house style" in stamped
    assert stamped.count("Diglot Format") == 1


def test_a_filename_is_safe_and_content_addressed():
    article = parsed()
    name = transfer.filename(article)
    assert name.endswith(".md")
    assert "/" not in name and "\\" not in name and ":" not in name
    assert transfer.body_digest(article) in name, "two lessons with one title cannot collide"


# ------------------------------------------------------------------- inspect --


def test_something_that_is_not_a_lesson_is_refused_with_a_reason():
    for junk in ("", "   ", "just some prose, no front matter, no anchors",
                 "<html><body>a web page</body></html>"):
        report = transfer.inspect(junk)
        assert report["ok"] is False, junk
        assert report["error"]


def test_inspect_describes_what_the_lesson_is():
    report = transfer.inspect(transfer.share_text(parsed(), creator="alice", origin="hand-made"))
    assert report["ok"] is True
    assert report["title"] == "A Woven Lesson"
    assert report["author"] == "Someone"
    assert report["stats"]["words"] > 0
    assert report["anchor_count"] == 1
    assert report["grammar_count"] == 1
    assert report["share"]["creator"] == "alice"
    assert [t["es"] for t in report["teaches"]], "the lesson's own syllabus is listed"


def test_an_oversized_file_is_refused_before_it_is_parsed():
    report = transfer.inspect("x" * (transfer.MAX_BYTES + 1))
    assert report["ok"] is False
    assert "limit" in report["error"]


class FakeLibrary:
    """Just enough of Library for duplicate detection and coverage."""

    def __init__(self, entries=()):
        self._entries = list(entries)

    def all(self, *, pair_id: str | None = None):
        if pair_id:
            return [e for e in self._entries if e.article.language_pair == pair_id]
        return self._entries

    def coverage(self, article, deck):
        pairs = article.focus_pairs()
        known = {w["term"] for w in deck}
        hit = [p for p in pairs if p.es.strip() in known]
        return {"total": len(pairs), "known": len(hit),
                "ratio": round(len(hit) / len(pairs), 3) if pairs else 1.0}


def test_a_lesson_already_on_the_shelf_is_recognised():
    existing = parsed()
    report = transfer.inspect(
        transfer.share_text(existing), library=FakeLibrary([Entry(existing)])
    )
    assert report["duplicate"]["match"] == "same text"


def test_the_same_source_under_a_different_weave_is_still_a_duplicate():
    """The same article fetched twice is the likeliest duplicate of all, and its
    Spanish can differ by a paragraph."""
    existing = parsed()
    other = parsed(LESSON.replace("un panorama diferente", "un panorama bastante diferente"))
    assert content_fingerprint(other) != content_fingerprint(existing)
    report = transfer.inspect(
        transfer.share_text(other), library=FakeLibrary([Entry(existing)])
    )
    assert report["duplicate"]["match"] == "same source"


def test_same_source_url_in_another_language_pair_is_not_a_duplicate():
    """Importing the same source URL in a second language pair must not warn as duplicate."""
    es_article = parsed()
    assert es_article.language_pair == "en-es"

    fr_markdown = """### Article Identification & Preview

- **Article Title:** A Woven Lesson (French)
- **Author:** Someone
- **Direct URL:** https://example.com/a
- **Language Pair:** en-fr
- **Preview:** A short preview of what this is about.

# A Woven Lesson (French)

**By Someone**

Art becomes **plus personnel** (*more personal*) every time, and the annals
of art history **peignent** (*they paint*) a different panorama.
"""
    fr_article = parse_article(fr_markdown, fallback_slug="a-woven-lesson-fr")
    assert fr_article is not None
    assert fr_article.language_pair == "en-fr"

    report = transfer.inspect(
        transfer.share_text(fr_article),
        library=FakeLibrary([Entry(es_article)]),
    )
    assert report["ok"] is True
    assert report["language_pair"] == "en-fr"
    assert report["duplicate"] is None


def test_api_transfer_inspect_and_word_save_scope_by_article_pair(tmp_path):
    """End-to-end check: /api/transfer/inspect scopes duplicates by pair, and
    /api/word/save targets the article's language_pair without mutating active_pair."""
    from fastapi.testclient import TestClient

    from app import server
    from app.config import Settings

    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir()
    (corpus_dir / "es-lesson.md").write_text(LESSON, encoding="utf-8")

    fr_lesson = """### Article Identification & Preview

- **Article Title:** French Same Source
- **Author:** Someone
- **Direct URL:** https://example.com/a
- **Language Pair:** en-fr
- **Preview:** Same source URL woven for French.

# French Same Source

**By Someone**

Art becomes **plus personnel** (*more personal*) every time, and critics
**peignent** (*they paint*) a new picture.
"""
    settings = Settings(corpus_dir=corpus_dir, data_dir=data_dir, active_pair="en-es")
    app_instance = server.App(settings)
    client = TestClient(server.create_app(app_instance))

    # Inspecting a French lesson with the same source URL as an en-es lesson has no duplicate.
    inspect_resp = client.post("/api/transfer/inspect", json={"text": fr_lesson})
    assert inspect_resp.status_code == 200, inspect_resp.text
    inspect_data = inspect_resp.json()
    assert inspect_data["language_pair"] == "en-fr"
    assert inspect_data["duplicate"] is None

    # Importing without switching keeps active_pair on en-es.
    import_resp = client.post("/api/transfer/import", json={"text": fr_lesson})
    assert import_resp.status_code == 200, import_resp.text
    fr_slug = import_resp.json()["slug"]
    assert app_instance.active_pair.id == "en-es"

    # Re-inspecting the same French lesson now detects the duplicate within en-fr.
    re_inspect = client.post("/api/transfer/inspect", json={"text": fr_lesson})
    assert re_inspect.status_code == 200
    assert re_inspect.json()["duplicate"] is not None

    # Saving a word from the French article targets en-fr deck, not en-es.
    save_resp = client.post(
        "/api/word/save",
        json={
            "term": "peignent",
            "lemma": "peindre",
            "gloss": "to paint",
            "article_slug": fr_slug,
        },
    )
    assert save_resp.status_code == 200, save_resp.text
    assert app_instance.store.word_count(language_pair="en-fr") == 1
    assert app_instance.store.word_count(language_pair="en-es") == 0
    assert app_instance.active_pair.id == "en-es"


def test_api_cross_pair_word_lookup_and_explain_use_article_pair(tmp_path):
    """Cross-pair /api/word/lookup and /api/explain(/stream) must route the article's
    language_pair through cache keys, glossary, lexicon, and tutor prompts without
    mutating active_pair or contaminating active-pair caches."""
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from app import server
    from app.cache_keys import explain_cache_key
    from app.config import Settings
    from app.tutor import Tutor, cache_key

    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir()
    (corpus_dir / "es-lesson.md").write_text(LESSON, encoding="utf-8")

    fr_lesson = """### Article Identification & Preview

- **Article Title:** Café under the Rain
- **Author:** Someone
- **Direct URL:** https://example.com/fr-cafe
- **Language Pair:** en-fr
- **Preview:** A French conversation in the rain.

# Café under the Rain

**By Someone**

We waited while the painters **peignent** (*they paint*) near the window,
and a quiet **chat** watched the rain.
"""
    (corpus_dir / "fr-cafe-rain-conversation.md").write_text(fr_lesson, encoding="utf-8")

    settings = Settings(corpus_dir=corpus_dir, data_dir=data_dir, active_pair="en-es")
    app_instance = server.App(settings)
    try:
        # Record every pair passed to lexicons.lookup.
        lexicon_pairs_seen: list[str] = []
        orig_lex_lookup = app_instance.lexicons.lookup

        def spy_lex_lookup(term, *, pair=None):
            lexicon_pairs_seen.append(pair.id if pair is not None else "")
            return orig_lex_lookup(term, pair=pair)

        app_instance.lexicons.lookup = spy_lex_lookup  # type: ignore[method-assign]

        # Seed an en-es cache entry for a homograph to ensure en-fr does not reuse or overwrite it.
        es_chat_key = cache_key("gloss", "chat", pair="en-es")
        app_instance.store.cache_put(es_chat_key, {"gloss": "Spanish chatroom", "lemma": "chat"})

        # Stub LLM client to inspect system/user prompts for gloss, explain, and stream_explain.
        prompts_seen: list[tuple[str, str, str]] = []

        class _StubClient:
            model = "stub-model"
            is_local = False

            def complete_json(self, prompt, *, system="", **kwargs):
                prompts_seen.append(("gloss", system, prompt))
                return (
                    {
                        "lemma": "chat",
                        "display": "chat",
                        "pos": "noun",
                        "gloss": "cat",
                        "sense": "feline animal",
                        "note": "",
                        "example": "Le chat dort.",
                        "example_en": "The cat sleeps.",
                        "related": [],
                    },
                    None,
                )

            def complete(self, prompt, *, system="", **kwargs):
                prompts_seen.append(("complete", system, prompt))
                return SimpleNamespace(text="- **Means:** French grammar explanation.")

            def stream_chat(self, system, user, **kwargs):
                prompts_seen.append(("stream", system, user))
                yield "- **Means:** "
                yield "French streamed explanation."

        app_instance.tutor = Tutor(_StubClient(), pair=app_instance.active_pair)  # type: ignore[arg-type]
        client = TestClient(server.create_app(app_instance))

        # 1. Glossary lookup on the French article hits the en-fr glossary (not en-es).
        glossed_resp = client.post(
            "/api/word/lookup",
            json={
                "term": "peignent",
                "sentence": "the painters peignent near the window",
                "slug": "fr-cafe-rain-conversation",
            },
        )
        assert glossed_resp.status_code == 200, glossed_resp.text
        glossed_data = glossed_resp.json()
        assert glossed_data["gloss"] == "they paint"
        assert glossed_data["source"] == "focus"

        # 2. Uncovered French homograph ("chat") must bypass en-es cache, query lexicon under
        # en-fr, invoke tutor with French system prompt, and write only to en-fr cache.
        lookup_resp = client.post(
            "/api/word/lookup",
            json={
                "term": "chat",
                "sentence": "un chat regarde la pluie",
                "slug": "fr-cafe-rain-conversation",
            },
        )
        assert lookup_resp.status_code == 200, lookup_resp.text
        lookup_data = lookup_resp.json()
        assert lookup_data["gloss"] != "Spanish chatroom"
        assert lexicon_pairs_seen == ["en-fr"]
        assert app_instance.store.cache_get(es_chat_key) == {
            "gloss": "Spanish chatroom",
            "lemma": "chat",
        }
        # Deep tutor lookup forces tutor call and verifies French prompt + en-fr cache isolation.
        deep_resp = client.post(
            "/api/word/lookup",
            json={
                "term": "chat",
                "sentence": "un chat regarde la pluie",
                "slug": "fr-cafe-rain-conversation",
                "deep": True,
            },
        )
        assert deep_resp.status_code == 200, deep_resp.text
        assert deep_resp.json()["gloss"] == "cat"
        gloss_prompts = [sys_p for kind, sys_p, _ in prompts_seen if kind == "gloss"]
        assert gloss_prompts and "French" in gloss_prompts[-1]
        assert "Spanish" not in gloss_prompts[-1]
        assert app_instance.store.cache_get(cache_key("gloss", "chat", pair="en-fr")) is not None
        assert app_instance.store.cache_get(es_chat_key) == {
            "gloss": "Spanish chatroom",
            "lemma": "chat",
        }
        assert app_instance.store.lookup_count("chat", language_pair="en-fr") >= 2
        assert app_instance.store.lookup_count("chat", language_pair="en-es") == 0

        # 3. /api/explain with slug resolves en-fr tutor and isolates cache from en-es.
        es_explain_key = explain_cache_key("un chat", "un chat regarde la pluie", "", pair="en-es")
        app_instance.store.cache_put(es_explain_key, {"explanation": "Spanish cached explain"})
        exp_resp = client.post(
            "/api/explain",
            json={
                "text": "un chat",
                "sentence": "un chat regarde la pluie",
                "slug": "fr-cafe-rain-conversation",
            },
        )
        assert exp_resp.status_code == 200, exp_resp.text
        assert exp_resp.json()["explanation"] == "- **Means:** French grammar explanation."
        explain_prompts = [(sys_p, usr_p) for kind, sys_p, usr_p in prompts_seen if kind == "complete"]
        assert explain_prompts and "French" in explain_prompts[-1][0] and "French" in explain_prompts[-1][1]
        assert app_instance.store.cache_get(es_explain_key) == {"explanation": "Spanish cached explain"}

        # 4. /api/explain/stream with slug resolves en-fr tutor and isolates cache from en-es.
        stream_resp = client.post(
            "/api/explain/stream",
            json={
                "text": "la pluie",
                "sentence": "un chat regarde la pluie",
                "slug": "fr-cafe-rain-conversation",
            },
        )
        assert stream_resp.status_code == 200, stream_resp.text
        assert "French streamed explanation." in stream_resp.text
        stream_prompts = [(sys_p, usr_p) for kind, sys_p, usr_p in prompts_seen if kind == "stream"]
        assert stream_prompts and "French" in stream_prompts[-1][0] and "French" in stream_prompts[-1][1]
        assert (
            app_instance.store.cache_get(
                explain_cache_key("la pluie", "un chat regarde la pluie", "", pair="en-fr")
            )
            is not None
        )
        assert (
            app_instance.store.cache_get(
                explain_cache_key("la pluie", "un chat regarde la pluie", "", pair="en-es")
            )
            is None
        )

        # Global active_pair must remain untouched throughout.
        assert app_instance.active_pair.id == "en-es"
    finally:
        app_instance.store.close()


def test_api_tts_speak_cross_pair_falls_back_to_provider_default_not_active_pair(tmp_path, monkeypatch):
    """Cross-pair /api/tts/speak must never inherit the active pair's saved voice."""
    from fastapi.testclient import TestClient

    from app import server
    from app.api.routes import tts as tts_routes
    from app.config import Settings
    from app.tts import TTSResult

    data_dir = tmp_path / "data"
    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(corpus_dir=corpus_dir, data_dir=data_dir, active_pair="en-es")
    app_instance = server.App(settings)
    try:
        client = TestClient(server.create_app(app_instance))
        save_res = client.post(
            "/api/settings",
            json={
                "active_pair": "en-es",
                "tts_provider": "openai_compat",
                "tts_base_url": "http://127.0.0.1:8880/v1",
                "tts_api_key": "",
                "tts_model": "tts-1",
                "tts_voices": {"en-es": {"target": "spanish_voice"}},
            },
        )
        assert save_res.status_code == 200, save_res.text

        voices_seen: list[str] = []

        def fake_synthesize(**kwargs):
            voices_seen.append(str(kwargs.get("voice")))
            return TTSResult(audio=b"ID3", content_type="audio/mpeg", cached=False, cache_key="test")

        monkeypatch.setattr(tts_routes, "synthesize_speech", fake_synthesize)

        # 1. Cross-pair request with lang="fr" and no pair/voice -> provider default ("alloy"), not "spanish_voice".
        r1 = client.post(
            "/api/tts/speak",
            json={"text": "Bonjour", "role": "target", "lang": "fr", "speed": 1.0},
        )
        assert r1.status_code == 200, r1.text
        assert voices_seen[-1] == "alloy"

        # 2. Cross-pair request with explicit pair="en-fr" and no saved en-fr voice -> provider default ("alloy").
        r2 = client.post(
            "/api/tts/speak",
            json={"text": "Bonjour", "role": "target", "lang": "fr", "pair": "en-fr", "speed": 1.0},
        )
        assert r2.status_code == 200, r2.text
        assert voices_seen[-1] == "alloy"

        # 3. Active-pair request still uses the active pair's configured voice.
        r3 = client.post(
            "/api/tts/speak",
            json={"text": "Hola", "role": "target", "lang": "es", "speed": 1.0},
        )
        assert r3.status_code == 200, r3.text
        assert voices_seen[-1] == "spanish_voice"

        # 4. Once en-fr has its own configured voice, cross-pair request uses en-fr's voice.
        save_res2 = client.post(
            "/api/settings",
            json={
                "tts_voices": {
                    "en-es": {"target": "spanish_voice"},
                    "en-fr": {"target": "french_voice"},
                }
            },
        )
        assert save_res2.status_code == 200, save_res2.text
        r4 = client.post(
            "/api/tts/speak",
            json={"text": "Bonsoir", "role": "target", "lang": "fr", "pair": "en-fr", "speed": 1.0},
        )
        assert r4.status_code == 200, r4.text
        assert voices_seen[-1] == "french_voice"

        # Global active_pair must remain untouched.
        assert app_instance.active_pair.id == "en-es"
    finally:
        app_instance.store.close()


def test_a_genuinely_new_lesson_is_not_a_duplicate():
    report = transfer.inspect(
        transfer.share_text(parsed()), library=FakeLibrary([Entry(parsed(
            LESSON.replace("A Woven Lesson", "Another Lesson")
                  .replace("https://example.com/a", "https://example.com/b")))]))
    assert report["duplicate"] is None


def test_inspect_reports_how_much_of_the_lesson_is_already_known():
    """The question a recipient actually has: is this worth my time?"""
    text = transfer.share_text(parsed())
    empty = transfer.inspect(text, library=FakeLibrary(), deck=[])
    assert empty["known"]["known"] == 0
    full = transfer.inspect(text, library=FakeLibrary(), deck=[{"term": "pintan"}])
    assert full["known"]["known"] >= 1


# ---------------------------------------------------------------------- write --


def test_writing_never_overwrites_an_existing_lesson(tmp_path):
    out = transfer.write(LESSON, library_dir=tmp_path, slug="a-lesson")
    assert out.exists()
    with pytest.raises(FileExistsError):
        transfer.write(LESSON.replace("Someone", "Someone Else"), library_dir=tmp_path, slug="a-lesson")
    assert out.read_text(encoding="utf-8") == LESSON, "the first copy is untouched"


def test_writing_creates_the_folder_it_is_given(tmp_path):
    target = tmp_path / "not" / "yet"
    out = transfer.write(LESSON, library_dir=target, slug="a-lesson")
    assert out.parent.is_dir()


def test_lesson_markdown_round_trips_heading_inline_markup():
    md = (
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Museum Visit\n\n"
        "# Museum Visit\n\n"
        "## The art of **el museo** (*the museum*) today\n\n"
        "El arte **vive** (*lives*) aquí.\n"
    )
    article = parse_article(md, fallback_slug="museum-visit")
    assert article is not None

    body_md = transfer.lesson_markdown(article)
    assert "## The art of **el museo** (*the museum*) today" in body_md

    shared = transfer.share_text(article, creator="alice")
    back, _share, intact = transfer.verify(shared)
    assert back is not None
    assert intact is True
    assert content_fingerprint(back) == content_fingerprint(article)

    headings = [b for b in back.blocks if b.kind == "h"]
    assert len(headings) == 1
    assert headings[0].level == 2
    assert headings[0].plain == "The art of el museo today"
    es_spans = [s for s in headings[0].spans if s.lang == "es"]
    assert len(es_spans) == 1
    assert es_spans[0].text.strip() == "el museo"
    assert es_spans[0].bold is True
    assert es_spans[0].target is True
    assert es_spans[0].gloss == "the museum"


def test_lesson_markdown_round_trips_heading_ruby_and_bold():
    md = (
        "### Article Identification & Preview\n\n"
        "- **Article Title:** Tokyo Walk\n"
        "- **Language Pair:** en-ja\n\n"
        "# Tokyo Walk\n\n"
        "## Walking through **{商店街|しょうてんがい}** (*shopping street*)\n\n"
        "We walked down the quiet street in the morning.\n"
    )
    article = parse_article(md, fallback_slug="tokyo-walk")
    assert article is not None

    body_md = transfer.lesson_markdown(article)
    assert "## Walking through **{商店街|しょうてんがい}** (*shopping street*)" in body_md

    shared = transfer.share_text(article, creator="alice")
    back, _share, intact = transfer.verify(shared)
    assert back is not None
    assert intact is True
    assert content_fingerprint(back) == content_fingerprint(article)

    headings = [b for b in back.blocks if b.kind == "h"]
    assert len(headings) == 1
    assert headings[0].plain.strip() == "Walking through 商店街"
    ja_spans = [s for s in headings[0].spans if s.lang == "ja"]
    assert len(ja_spans) == 1
    assert ja_spans[0].text.strip() == "商店街"
    assert ja_spans[0].bold is True
    assert ja_spans[0].target is True
    assert ja_spans[0].gloss == "shopping street"
    assert ja_spans[0].annotations == [{"base": "商店街", "aid": "しょうてんがい", "start": 0, "end": 3}]

