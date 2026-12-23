"""Tests for the extractor's judgement about what counts as article prose.

The specific thing being tested is bibliography detection, which is a small
piece of code with an outsized effect. Wikipedia's reference list is ordinary
`<p>` and `<li>` markup, so the extractor swept it up as prose and it ended up
in the middle of woven lessons -- untranslatable, unreadable, and enough to
make a paragraph register as "0% Spanish" and wreck any measurement of how
evenly the weave is spread.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.fetch import FetchError, _looks_like_citation, blocks_from_text, extract_article

# ------------------------------------------------------------- citations --


def test_recognises_an_initials_bibliography():
    assert _looks_like_citation(
        "Bamford, J., Day, R. (2004). Extensive reading activities for teaching language. "
        "Cambridge University Press."
    )
    assert _looks_like_citation("Krashen, S. D. (1982). Principles and practice.")


def test_recognises_a_full_name_bibliography():
    assert _looks_like_citation(
        'Rott, Susanne; Williams, Jessica; Cameron, Richard (2002), "The effect of '
        'multiple-choice L1 glosses and input-output cycles on lexical acquisition"'
    )


def test_recognises_a_journal_citation_with_a_doi():
    assert _looks_like_citation(
        "1993, ELT J (1993) 47 (3): 250-267. doi: 10.1093/elt/47.3.250"
    )


def test_recognises_a_numbered_reference_run():
    assert _looks_like_citation(
        "1 2 3 4 Bamford, J. (2004). Extensive reading activities. Cambridge."
    )


def test_leaves_ordinary_prose_alone():
    """The filter has to be conservative: dropping a real paragraph loses part
    of the article, which is worse than keeping a citation."""
    prose = [
        "Extensive reading is the process of reading longer, easier texts for an "
        "extended period of time without a breakdown of comprehension.",
        "Walker, a professor of neuroscience, argues that sleep is the single most "
        "effective thing we can do to reset our brain and body health.",
        "The study, published in 2019, followed two hundred students for a year.",
        "Berkeley, California is where the research centre is based.",
        "Cobb (2007), McQuillan and Krashen (2008), and Cobb (2008) offer contrasting "
        "perspectives on whether graded readers build vocabulary.",
        "In 1993 the journal published a special issue on reading.",
    ]
    for text in prose:
        assert not _looks_like_citation(text), text


def test_a_long_paragraph_is_never_treated_as_a_citation():
    """Even a citation-heavy paragraph is prose if it is long enough -- real
    writing cites sources, and cutting it would be worse than keeping it."""
    long_text = ("The study of reading has a long history. " * 25) + "Smith, A. (1999)."
    assert not _looks_like_citation(long_text)


# -------------------------------------------------------------- extraction --


def filler(subject: str, times: int = 6) -> str:
    return " ".join(
        f"Extensive reading means reading a great deal of easy {subject} material "
        "for pleasure, and it is one of the most reliable routes to fluency."
        for _ in range(times)
    )


def test_extract_drops_a_reference_list():
    html = f"""
    <html><head><title>A Page</title></head><body><article>
      <p>{filler("language")}</p>
      <p>Krashen argued that comprehensible input drives acquisition, and that
         overt grammar study plays a much smaller role than was once assumed.</p>
      <p>Bamford, J., Day, R. (2004). Extensive reading activities for teaching
         language. Cambridge University Press.</p>
      <p>Krashen, S. D. (1982). Principles and practice in second language
         acquisition. Pergamon Press.</p>
      <p>{filler("graded reader")}</p>
    </article></body></html>
    """
    result = extract_article(html)
    texts = [b["text"] for b in result["blocks"]]
    assert result["dropped_citations"] == 2, [t[:60] for t in texts]
    assert not any("Pergamon" in t for t in texts)
    assert not any("Cambridge University Press" in t for t in texts)


def test_extract_still_finds_the_article_beside_the_references():
    html = f"""
    <html><head><title>T</title></head><body><article>
      <p>{filler("reading", 3)}</p>
      <p>{filler("graded reader", 3)}</p>
      <p>{filler("vocabulary", 3)}</p>
    </article></body></html>
    """
    result = extract_article(html)
    assert result["words"] > 100
    assert result["dropped_citations"] == 0


def test_blank_lines_separate_paragraphs():
    result = blocks_from_text(f"{filler('handwriting')}\n\n{filler('typing')}\n")
    texts = [b["text"] for b in result["blocks"]]
    assert len(texts) == 2
    assert result["words"] > 200


def test_hard_wrapped_lines_are_joined_back_into_one_paragraph():
    """Most sources wrap at a column width, so a copy arrives with a newline every
    eighty characters. Treating each of those as its own paragraph would weave a
    single paragraph as a dozen one-line ones."""
    wrapped = "\n".join(filler("handwriting").split())
    result = blocks_from_text(f"{wrapped}\n\n{filler('typing')}")
    assert len(result["blocks"]) == 2
    assert "\n" not in result["blocks"][0]["text"]


def test_the_headline_becomes_the_title_rather_than_a_paragraph():
    result = blocks_from_text("How Handwriting Trains the Brain\n\n" + filler("handwriting"))
    assert result["title"] == "How Handwriting Trains the Brain"
    assert all("Trains the Brain" not in b["text"] for b in result["blocks"])


def test_a_byline_is_read_as_a_byline_not_as_a_headline():
    """"By Sarah Smith" is short and ends in no punctuation, so the headline rule
    would take it for the title if the byline were tested second."""
    text = "How Handwriting Trains the Brain\n\nBy Sarah Smith\n\n" + filler("handwriting")
    result = blocks_from_text(text)
    assert result["title"] == "How Handwriting Trains the Brain"
    assert result["byline"] == "Sarah Smith"


def test_a_short_opening_paragraph_is_not_mistaken_for_a_headline():
    """The headline rule keys off the absence of a full stop, so a real one-line
    opening paragraph -- which ends like a sentence -- stays in the body."""
    opening = "This is a short opening line that still ends like a sentence."
    result = blocks_from_text(f"{opening}\n\n{filler('handwriting')}")
    assert result["title"] is None
    assert result["blocks"][0]["text"] == opening


def test_markdown_headings_survive_as_headings():
    """A paste from a Markdown source, or from the app's own lessons: headings are
    what the reader's contents pane is built from, so they have to survive."""
    result = blocks_from_text(
        "# The Title\n\n" + filler("handwriting") + "\n\n## A Section\n\n" + filler("typing")
    )
    kinds = [b["kind"] for b in result["blocks"]]
    assert kinds == ["p", "h", "p"], kinds
    assert result["blocks"][1]["text"] == "A Section"
    # A leading heading is the article's own title, which is stored separately.
    assert result["title"] == "The Title"


def test_a_paste_with_no_blank_lines_falls_back_to_its_newlines():
    """There is no other structure to find, and one enormous paragraph is the one
    shape the weave cannot distribute Spanish across."""
    lines = "\n".join(
        "Reading a great deal of easy material for pleasure is the reliable route to fluency."
        for _ in range(20)
    )
    result = blocks_from_text(lines)
    assert len(result["blocks"]) == 20


def test_windows_line_endings_are_handled():
    result = blocks_from_text(f"{filler('handwriting')}\r\n\r\n{filler('typing')}\r\n")
    assert len(result["blocks"]) == 2


def test_a_paste_too_short_to_be_an_article_is_refused():
    """With the same reason the fetcher gives: a headline or a summary is not a
    lesson, and the reader should hear why rather than get a two-line one."""
    with pytest.raises(FetchError) as caught:
        blocks_from_text("How Handwriting Trains the Brain\n\nA short summary of the piece.")
    assert "words" in str(caught.value)


def test_an_empty_paste_is_refused():
    with pytest.raises(FetchError):
        blocks_from_text("   \n\n  ")


def test_decode_html_bytes_honors_bom_header_and_meta_charsets():
    from app.fetch import decode_html_bytes

    utf8_bom = b"\xef\xbb\xbf<p>Caf\xc3\xa9</p>"
    assert decode_html_bytes(utf8_bom) == "<p>Café</p>"

    utf16_le = "<p>日本語の本文</p>".encode("utf-16")
    assert decode_html_bytes(utf16_le) == "<p>日本語の本文</p>"

    utf16_be = b"\xfe\xff" + "<p>Bonjour</p>".encode("utf-16-be")
    assert decode_html_bytes(utf16_be) == "<p>Bonjour</p>"

    sjis_html = '<html><head><meta charset="shift_jis"></head><body><p>東京の読書習慣</p></body></html>'.encode("shift_jis")
    assert "東京の読書習慣" in decode_html_bytes(sjis_html)

    # ISO-8859-1 / Latin-1 must map to cp1252 so smart quotes 0x93/0x94 decode cleanly.
    win1252_html = (
        b'<html><head><meta http-equiv="content-type" content="text/html; charset=iso-8859-1"></head>'
        b"<body><p>\x93Smart quotes\x94 and an em\x97dash.</p></body></html>"
    )
    decoded_1252 = decode_html_bytes(win1252_html)
    assert "\u201cSmart quotes\u201d" in decoded_1252
    assert "\u2014" in decoded_1252

    # Header charset overrides meta charset when no BOM is present.
    header_override = (
        '<html><head><meta charset="utf-8"></head><body><p>京都</p></body></html>'.encode("shift_jis")
    )
    assert "京都" in decode_html_bytes(header_override, header_charset="shift_jis")


@pytest.mark.parametrize(
    "bad_url",
    [
        "javascript:alert(1)",
        "data:text/html,<p>hi</p>",
        "file:///etc/passwd",
        "ftp://example.com/file",
        "//example.com/protocol-relative",
    ],
)
def test_fetch_url_rejects_disallowed_schemes_and_protocol_relative(bad_url: str):
    from app.fetch import fetch_url

    with pytest.raises(FetchError) as caught:
        fetch_url(bad_url)
    assert caught.value.code == "invalid_url"


def test_unclosed_nav_and_outer_form_do_not_corrupt_extraction():
    html = f"""
    <html><head><title>Resilient Page</title></head><body>
      <form id="aspnetForm">
        <div class="top-bar"><nav><a href="/">Home</a><a href="/about">About</a></div>
        <nav><a href="/broken">Unclosed Nav</a>
        <article>
          <p>{filler("resilience", 4)}</p>
          <p>{filler("parsing", 4)}</p>
        </article>
      </form>
    </body></html>
    """
    result = extract_article(html)
    texts = [b["text"] for b in result["blocks"]]
    assert result["words"] >= 120
    assert any("resilience" in t for t in texts)
    assert all("Unclosed Nav" not in t for t in texts)


def test_article_header_h1_and_byline_retained_while_site_chrome_ignored():
    html = f"""
    <html>
      <head>
        <link rel="CANONICAL" href="https://example.com/canonical-post">
      </head>
      <body lang="en">
        <header class="site-header"><a href="/">Home</a><a href="/news">News</a></header>
        <article>
          <header class="article-header">
            <h1>Why Deep Reading Matters Today</h1>
            <p class="byline">By Ada Lovelace</p>
          </header>
          <p>{filler("deep reading", 4)}</p>
          <p>{filler("attention", 4)}</p>
        </article>
        <footer class="site-footer"><a href="/privacy">Privacy</a><a href="/terms">Terms</a></footer>
      </body>
    </html>
    """
    result = extract_article(html)
    assert result["title"] == "Why Deep Reading Matters Today"
    assert result["byline"] == "Ada Lovelace"
    assert result["canonical_url"] == "https://example.com/canonical-post"
    assert all("Privacy" not in b["text"] for b in result["blocks"])


def test_inline_spacing_and_no_double_unescape():
    html = f"""
    <html lang="en"><body><article>
      <p>It was <b>un</b>believable to see <b>this</b> <i>now</i>, and <span>東京</span>に行く is natural. {filler("inline", 4)}</p>
      <p>In HTML examples write &amp;lt;div&amp;gt; and &lt;span&gt; without losing literal entities. {filler("entities", 4)}</p>
    </article></body></html>
    """
    result = extract_article(html)
    joined = "\n".join(b["text"] for b in result["blocks"])
    assert "unbelievable" in joined
    assert "un believable" not in joined
    assert "see this now" in joined
    assert "東京に行く" in joined
    assert "東京 に行く" not in joined
    assert "&lt;div&gt;" in joined
    assert "<span>" in joined
    assert result["lang"] == "en"


def test_cjk_short_character_paragraphs_extract_cleanly():
    ja_paras = [
        f"<p>毎朝静かな図書館で本を読む習慣は、語彙力と読解力を着実に伸ばす第{i}の方法である。</p>"
        for i in range(1, 12)
    ]
    html = f"""
    <html lang="ja"><head><title>読書の力</title></head>
    <body><article>{''.join(ja_paras)}</article></body></html>
    """
    assert all(len(p) < 60 for p in ja_paras)
    result = extract_article(html)
    assert result["title"] == "読書の力"
    assert result["words"] >= 120
    assert len(result["blocks"]) >= 8


def test_negative_hint_boundaries_do_not_penalize_commentary_or_shareholder():
    html = f"""
    <html><body>
      <div class="sidebar comments">
        <p>{filler("noise", 1)}</p>
        <p>{filler("other", 1)}</p>
      </div>
      <div class="commentary shareholder-update post-metadata">
        <p>{filler("quarterly essay", 5)}</p>
        <p>{filler("long term thinking", 5)}</p>
      </div>
    </body></html>
    """
    result = extract_article(html)
    joined = " ".join(b["text"] for b in result["blocks"])
    assert "quarterly essay" in joined
    assert "noise" not in joined


def test_json_ld_graph_provides_metadata_and_article_body_fallback():
    import json as _json

    ld = {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "WebSite", "name": "Example Daily"},
            {
                "@type": "NewsArticle",
                "headline": "Structured Fallback Headline",
                "author": [{"@type": "Person", "name": "Elena Rostova"}],
                "mainEntityOfPage": {"@id": "https://example.com/ld-story"},
                "articleBody": f"{filler('structured', 4)}\n\n{filler('metadata', 4)}",
            },
        ],
    }
    html = f"""
    <html>
      <head>
        <script type="application/ld+json">{_json.dumps(ld)}</script>
      </head>
      <body><div id="app"></div></body>
    </html>
    """
    result = extract_article(html)
    assert result["title"] == "Structured Fallback Headline"
    assert result["byline"] == "Elena Rostova"
    assert result["canonical_url"] == "https://example.com/ld-story"
    assert result["words"] >= 120
    assert result["warnings"]


def test_anti_bot_paywall_and_spa_diagnostics(monkeypatch):
    from app import fetch, net

    def raise_cf(*args, **kwargs):
        raise net.NetError(
            "the site returned HTTP 403",
            code="http_error",
            status_code=403,
            headers={"cf-mitigated": "challenge", "server": "cloudflare"},
            body=b"<title>Just a moment...</title><div id='challenge-platform'></div>",
        )

    monkeypatch.setattr(net, "http_request", raise_cf)
    with pytest.raises(FetchError) as cf_err:
        fetch.fetch_url("https://protected.example/post")
    assert cf_err.value.code == "bot_challenge"
    assert cf_err.value.suggest_extension is True
    assert "extension" in str(cf_err.value).lower()

    paywall_html = """
    <html><head>
      <script type="application/ld+json">
        {"@type": "NewsArticle", "headline": "Locked", "isAccessibleForFree": false}
      </script>
    </head><body><article><p>A brief teaser paragraph before the paywall gate appears here.</p></article></body></html>
    """
    with pytest.raises(FetchError) as pw_err:
        extract_article(paywall_html)
    assert pw_err.value.code == "paywall"
    assert pw_err.value.suggest_extension is True

    spa_html = """
    <html><body><div id="__next"></div><script src="/bundle.js"></script></body></html>
    """
    with pytest.raises(FetchError) as spa_err:
        extract_article(spa_html)
    assert spa_err.value.code == "js_required"
    assert spa_err.value.suggest_extension is True


def test_hidden_elements_including_diglota_hidden_are_skipped():
    html = f"""
    <html><body><article>
      <div data-diglota-hidden="1"><div>Nested invisible drawer text that must not appear.</div>Still hidden text.</div>
      <div hidden><p>HTML hidden block that must be skipped completely.</p></div>
      <span aria-hidden="true">Decorative icon text</span>
      <p>{filler("visible prose", 4)}</p>
      <p>{filler("clean extraction", 4)}</p>
    </article></body></html>
    """
    result = extract_article(html)
    joined = " ".join(b["text"] for b in result["blocks"])
    assert "visible prose" in joined
    assert "invisible drawer" not in joined
    assert "Still hidden text" not in joined
    assert "HTML hidden block" not in joined
    assert "Decorative icon" not in joined


def test_title_hint_preserves_short_non_punctuated_first_line():
    first_line = "Prologue on the coastal trail"
    body = f"{first_line}\n\n{filler('coastal walking', 6)}"
    kept = blocks_from_text(body, title_hint="My Custom Lesson Title")
    assert kept["blocks"][0]["text"] == first_line

    matched = blocks_from_text(body, title_hint=first_line)
    assert matched["title"] == first_line
    assert matched["blocks"][0]["text"] != first_line


def test_import_article_html_source_skips_network_fetch_and_weaves(tmp_path: Path, monkeypatch):
    import types

    from app import ingest
    from app.config import Settings

    def fail_fetch(*args, **kwargs):
        raise AssertionError("fetch_url must not be called for html imports")

    monkeypatch.setattr(ingest, "fetch_url", fail_fetch)

    class StubClient:
        model = "stub-model"
        is_local = True
        api_key = ""

        def complete_json(self, prompt, **kwargs):
            if '"items"' in prompt:
                return {"items": [{"target": "el camino", "gloss": "the path"}], "level": "B1"}, None
            return {"vocab": [], "grammar": []}, None

        def complete(self, prompt, **kwargs):
            from app.llm import LLMResult
            return LLMResult(
                text=(
                    "Extensive reading along **el camino** (*the path*) builds strong fluency "
                    "para los lectores que disfrutan de textos largos cada mañana en casa.\n\n"
                    "@@@\n\n"
                    "Every paragraph keeps **el camino** (*the path*) clear mientras el texto "
                    "avanza con frases naturales en español durante la lectura diaria."
                ),
                model="stub-model",
            )

    tutor = types.SimpleNamespace(client=StubClient(), pair=None)
    settings = Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data")
    html = f"""
    <html><head><title>Captured Essay</title></head><body><article>
      <p>{filler("mountain trail", 4)}</p>
      <p>{filler("evening reading", 4)}</p>
    </article></body></html>
    """
    report = ingest.import_article(
        html=html,
        source_url="https://example.com/captured",
        settings=settings,
        tutor=tutor,
        ratio=0.35,
    )
    assert report["title"] == "Captured Essay"
    assert report["url"] == "https://example.com/captured"
    assert Path(report["path"]).exists()

    source_report = ingest.import_article(
        source=ingest.HtmlSource(
            html=html,
            source_url="https://example.com/captured-source",
            title_hint="Explicit Source Title",
        ),
        settings=settings,
        tutor=tutor,
        ratio=0.35,
    )
    assert source_report["title"] == "Explicit Source Title"
    assert source_report["url"] == "https://example.com/captured-source"


def test_div_br_prose_fallback_extracts_articles_without_p_tags():
    html = f"""
    <html><head><title>Old Blog</title></head><body>
      <div class="post-content">
        {filler("vintage blogging", 4)}<br><br>
        {filler("classic layout", 4)}
      </div>
    </body></html>
    """
    result = extract_article(html)
    assert result["title"] == "Old Blog"
    assert result["words"] >= 120
    assert len(result["blocks"]) == 2


def test_build_anchors_reraises_job_cancelled_instead_of_swallowing(tmp_path: Path, monkeypatch):
    import types

    from app import ingest
    from app.config import Settings
    from app.jobs import JobCancelled

    class AnchorCancelClient:
        model = "stub-model"
        is_local = True
        api_key = ""

        def complete_json(self, prompt, **kwargs):
            if '"items"' in prompt:
                return {"items": [{"target": "el camino", "gloss": "the path"}], "level": "B1"}, None
            raise JobCancelled("cancelled during anchors")

        def complete(self, prompt, **kwargs):
            from app.llm import LLMResult
            return LLMResult(
                text=(
                    "Extensive reading along **el camino** (*the path*) builds strong fluency "
                    "para los lectores que disfrutan de textos largos cada mañana en casa.\n\n"
                    "@@@\n\n"
                    "Every paragraph keeps **el camino** (*the path*) clear mientras el texto "
                    "avanza con frases naturales en español durante la lectura diaria."
                ),
                model="stub-model",
            )

    tutor = types.SimpleNamespace(client=AnchorCancelClient(), pair=None)
    settings = Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data")
    text = f"{filler('mountain trail', 4)}\n\n{filler('evening reading', 4)}"
    with pytest.raises(JobCancelled):
        ingest.import_article(text=text, title_hint="Anchor Cancel", settings=settings, tutor=tutor)


def test_parallel_weave_cancellation_exits_promptly_without_hanging(tmp_path: Path, monkeypatch):
    import threading
    import time
    import types

    from app import ingest
    from app.config import Settings
    from app.jobs import JobCancelled

    cancel_flag = threading.Event()
    worker_entered = threading.Event()
    release_workers = threading.Event()

    class CancelProgress:
        def step(self, name: str, **kwargs):
            pass

        def check(self):
            if cancel_flag.is_set():
                raise JobCancelled("cancelled by user")

    call_num = 0

    def slow_weave_chunk(tutor, *, chunk, focus, target, level, weave, **kwargs):
        nonlocal call_num
        call_num += 1
        if call_num == 1:
            return ingest.WovenChunk(paragraphs=["Primer párrafo tejido en español con calma."])
        worker_entered.set()
        release_workers.wait(5.0)
        return ingest.WovenChunk(paragraphs=["Segundo párrafo."])

    monkeypatch.setattr(ingest, "weave_chunk", slow_weave_chunk)
    monkeypatch.setattr(
        ingest,
        "choose_focus_vocabulary",
        lambda *a, **kw: [{"target": "el libro", "gloss": "the book"}],
    )

    tutor = types.SimpleNamespace(
        client=types.SimpleNamespace(model="cloud-model", is_local=False, api_key="sk-test"),
        pair=None,
    )
    settings = Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data")
    # Build enough paragraphs to split into 3+ chunks so remaining runs in ThreadPoolExecutor.
    big_text = "\n\n".join(filler(f"topic {i}", 12) for i in range(6))

    def trigger_cancel():
        worker_entered.wait(2.0)
        cancel_flag.set()

    canceller = threading.Thread(target=trigger_cancel, daemon=True)
    canceller.start()

    started = time.monotonic()
    try:
        with pytest.raises(JobCancelled):
            ingest.import_article(
                text=big_text,
                title_hint="Long Essay",
                settings=settings,
                tutor=tutor,
                progress=CancelProgress(),
            )
        elapsed = time.monotonic() - started
        assert elapsed < 1.5, f"parallel cancellation hung for {elapsed:.2f}s"
    finally:
        release_workers.set()


def test_llm_bounded_response_cap_and_fast_cancel_during_backoff(monkeypatch):
    import io
    import time

    from app.jobs import JobCancelled
    from app.llm import MAX_LLM_RESPONSE_BYTES, LLMClient, LLMError

    oversized = b"{" + (b"a" * (MAX_LLM_RESPONSE_BYTES + 1024)) + b"}"
    monkeypatch.setattr(
        "app.llm.urllib.request.urlopen",
        lambda req, timeout=None: io.BytesIO(oversized),
    )
    client = LLMClient("https://example.invalid/v1", "sk-test", "demo", max_attempts=1)
    with pytest.raises(LLMError, match="4 MiB"):
        client.complete("hi")

    def fail_network(req, timeout=None):
        raise OSError("temporary disconnect")

    monkeypatch.setattr("app.llm.urllib.request.urlopen", fail_network)
    checks = 0

    def cancel_after_first():
        nonlocal checks
        checks += 1
        if checks >= 2:
            raise JobCancelled("stopped")

    retry_client = LLMClient("https://example.invalid/v1", "sk-test", "demo", max_attempts=3)
    started = time.monotonic()
    with pytest.raises(JobCancelled):
        retry_client.complete("hi", cancel_check=cancel_after_first)
    assert time.monotonic() - started < 0.6


def test_llm_sse_enforces_response_size_cap_and_propagates_abort_weave(monkeypatch):
    import io

    from app.ingest import _AbortableProgress, _AbortWeave
    from app.llm import MAX_LLM_RESPONSE_BYTES, LLMClient, LLMError

    class FakeSSEResponse:
        def __init__(self, payload: bytes) -> None:
            self.headers = {"Content-Type": "text/event-stream"}
            self._buf = io.BytesIO(payload)

        def readline(self, size: int = -1) -> bytes:
            return self._buf.readline(size)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    chunk_line = b'data: {"choices":[{"delta":{"content":"' + (b"x" * 65536) + b'"}}]}\n'
    oversized_sse = chunk_line * ((MAX_LLM_RESPONSE_BYTES // len(chunk_line)) + 2)
    monkeypatch.setattr(
        "app.llm.urllib.request.urlopen",
        lambda req, timeout=None: FakeSSEResponse(oversized_sse),
    )
    client = LLMClient("https://example.invalid/v1", "sk-test", "demo", max_attempts=1)
    with pytest.raises(LLMError, match="4 MiB"):
        client.complete("hi", stream=True)

    with pytest.raises(LLMError, match="4 MiB"):
        list(client.stream_chat(None, "hi"))

    def abort_check():
        raise _AbortWeave("aborted")

    monkeypatch.setattr("app.llm.urllib.request.urlopen", lambda req, timeout=None: FakeSSEResponse(b""))
    with pytest.raises(_AbortWeave):
        client.complete("hi", cancel_check=abort_check)

    with pytest.raises(_AbortWeave):
        list(client.stream_chat(None, "hi", cancel_check=abort_check))

    import threading

    ev = threading.Event()
    ev.set()
    steps: list[str] = []

    class DummyProgress:
        def step(self, name: str, **kwargs):
            steps.append(name)

        def check(self):
            pass

    prog = _AbortableProgress(DummyProgress(), ev)
    with pytest.raises(_AbortWeave):
        prog.step("should abort")
    assert steps == []


def test_parallel_weave_does_not_cache_after_abort(tmp_path: Path, monkeypatch):
    import threading
    import time
    import types

    from app import ingest
    from app.config import Settings
    from app.jobs import JobCancelled

    cancel_flag = threading.Event()
    worker_entered = threading.Event()
    release_worker = threading.Event()
    cache_puts: list[str] = []

    class SpyCache:
        def get(self, key: str):
            return None

        def put(self, key: str, value):
            cache_puts.append(key)

    class CancelProgress:
        def step(self, name: str, **kwargs):
            pass

        def check(self):
            if cancel_flag.is_set():
                raise JobCancelled("cancelled")

    call_num = 0

    def slow_weave(tutor, *, chunk, focus, target, level, weave, **kwargs):
        nonlocal call_num
        call_num += 1
        if call_num == 1:
            return ingest.WovenChunk(paragraphs=["Primer párrafo tejido en español."])
        worker_entered.set()
        release_worker.wait(5.0)
        return ingest.WovenChunk(paragraphs=["Late result after abort."])

    monkeypatch.setattr(ingest, "weave_chunk", slow_weave)
    monkeypatch.setattr(
        ingest,
        "choose_focus_vocabulary",
        lambda *a, **kw: [{"target": "el libro", "gloss": "the book"}],
    )

    tutor = types.SimpleNamespace(
        client=types.SimpleNamespace(model="cloud-model", is_local=False, api_key="sk-test"),
        pair=None,
    )
    settings = Settings(corpus_dir=tmp_path / "corpus", data_dir=tmp_path / "data")
    big_text = "\n\n".join(filler(f"topic {i}", 12) for i in range(6))

    def trigger_cancel():
        worker_entered.wait(2.0)
        cancel_flag.set()

    threading.Thread(target=trigger_cancel, daemon=True).start()
    try:
        with pytest.raises(JobCancelled):
            ingest.import_article(
                text=big_text,
                title_hint="Abort Cache Guard",
                settings=settings,
                tutor=tutor,
                progress=CancelProgress(),
                cache=SpyCache(),
            )
        puts_before_release = len(cache_puts)
        release_worker.set()
        time.sleep(0.15)
        assert len(cache_puts) == puts_before_release
    finally:
        release_worker.set()


def test_decode_html_bytes_rejects_non_text_codecs_handles_utf32_and_meta_sniffing():
    from app.fetch import _lookup_charset, decode_html_bytes

    for bad_codec in ("base64", "hex", "zlib", "rot_13", "bz2"):
        assert _lookup_charset(bad_codec) is None
        decoded = decode_html_bytes(b"<p>Caf\xc3\xa9</p>", header_charset=bad_codec)
        assert decoded == "<p>Café</p>"

    utf32_le = b"\xff\xfe\x00\x00" + "<p>東京</p>".encode("utf-32-le")
    assert decode_html_bytes(utf32_le) == "<p>東京</p>"

    utf32_be = b"\x00\x00\xfe\xff" + "<p>Bonjour</p>".encode("utf-32-be")
    assert decode_html_bytes(utf32_be) == "<p>Bonjour</p>"

    # <meta name="description"> mentioning charset=shift_jis must not override UTF-8 body.
    desc_trap = (
        '<html><head><meta name="description" content="How charset=shift_jis works">'
        '<meta charset="utf-8"></head><body><p>Café 東京</p></body></html>'
    ).encode()
    assert "Café 東京" in decode_html_bytes(desc_trap)

    # Invalid/non-text first <meta charset> must keep scanning to the valid <meta charset>.
    second_meta = (
        '<html><head><meta charset="base64"><meta charset="shift_jis"></head>'
        '<body><p>東京の読書</p></body></html>'
    ).encode("shift_jis")
    assert "東京の読書" in decode_html_bytes(second_meta)


def test_inline_whitespace_between_adjacent_spans_is_preserved():
    html = f"""
    <html lang="en"><body><article>
      <p><span>Hello </span><span>world</span> and <span>good</span><span> morning</span>. {filler("spacing", 4)}</p>
      <p>It was <b>un</b>believable in <span>東京</span>に行く. {filler("glue", 4)}</p>
    </article></body></html>
    """
    result = extract_article(html)
    joined = "\n".join(b["text"] for b in result["blocks"])
    assert "Hello world" in joined
    assert "Helloworld" not in joined
    assert "good morning" in joined
    assert "unbelievable" in joined
    assert "東京に行く" in joined


def test_mixed_single_p_and_br_prose_and_inline_phrasing_tags_survive():
    html = f"""
    <html><head><title>Mixed Layout</title></head><body>
      <article>
        <p>A brief introductory paragraph before the legacy break-separated body begins.</p>
        {filler("first section", 4)} with <q>quoted text</q>, <ruby>漢字<rt>かんじ</rt></ruby>,
        <ins>added phrase</ins>, <del>removed note</del>, <kbd>Ctrl+C</kbd>, and
        <custom-tag>custom inline</custom-tag> plus <span>Hello </span><span>world</span>.<br><br>
        {filler("second section", 4)}
      </article>
    </body></html>
    """
    result = extract_article(html)
    joined = "\n".join(b["text"] for b in result["blocks"])
    assert result["words"] >= 120
    assert "introductory paragraph" in joined
    assert "quoted text" in joined
    assert "漢字" in joined
    assert "added phrase" in joined
    assert "removed note" in joined
    assert "Ctrl+C" in joined
    assert "custom inline" in joined
    assert "Hello world" in joined
    assert "Helloworld" not in joined


def test_canonical_url_sanitization_and_jsonld_whitespace_body_ranking():
    import json as _json

    ld = [
        {
            "@type": "NewsArticle",
            "headline": "Empty Body First",
            "url": "javascript:alert(1)",
            "articleBody": "   \n\t  ",
        },
        {
            "@type": "NewsArticle",
            "headline": "Valid Body Second",
            "url": "https://example.com/valid-ld-story",
            "articleBody": f"{filler('valid jsonld', 4)}\n\n{filler('second paragraph', 4)}",
        },
    ]
    html = f"""
    <html><head>
      <link rel="canonical" href="javascript:alert(1)">
      <meta property="og:url" content="http://example.com:99999/bad">
      <script type="application/ld+json">{_json.dumps(ld)}</script>
    </head><body><div id="app"></div></body></html>
    """
    result = extract_article(html)
    assert result["title"] == "Valid Body Second"
    assert result["canonical_url"] == "https://example.com/valid-ld-story"
    assert result["words"] >= 120

    unsafe_only = f"""
    <html><head>
      <link rel="canonical" href="javascript:alert(1)">
    </head><body><article>
      <p>{filler('safe body', 4)}</p>
      <p>{filler('more body', 4)}</p>
    </article></body></html>
    """
    safe_res = extract_article(unsafe_only)
    assert safe_res["canonical_url"] is None


def test_dom_metrics_exact_equivalence_on_nested_inline_br_break_and_links():
    from app.fetch import _compute_dom_metrics, _link_density, _TreeBuilder

    html = """
    <html><body>
      <div class="wrap">
        <span>Hello</span><span>world</span>
        <p>First<br>Second <em>italic   text</em> <a href="/1">outer <a href="/2">inner</a></a></p>
        <div>   </div>
        <div></div>
        <p>Before<div>BlockInside</div>After</p>
        <span><br></span>
        <p>Trailing   <span>  space  </span>  check</p>
      </div>
    </body></html>
    """
    builder = _TreeBuilder()
    builder.feed(html)
    builder.close()
    preorder = _compute_dom_metrics(builder.root)

    for node in preorder:
        metrics = node._metrics
        assert metrics is not None
        assert metrics.trimmed_len == len(node.all_text()), (node.tag, node.all_text())
        assert metrics.child_count == len(node.children), node.tag
        indexed_density = _link_density(node)
        node._metrics = None
        ref_density = _link_density(node)
        node._metrics = metrics
        assert indexed_density == pytest.approx(ref_density), node.tag


def test_extract_article_tokenizes_each_paragraph_once_and_bounds_byline_scan(monkeypatch):
    from app import fetch as fetch_module
    from app.fetch import _compute_dom_metrics, _find_byline, _Node, _TreeBuilder

    # Build a deeply nested div document with 10 paragraphs and no meta author.
    paragraphs = "\n".join(f"<p>{filler(f'topic-{i}', 2)}</p>" for i in range(10))
    depth = 40
    html = (
        "<html><head><title>Nested Article</title></head><body>"
        + "".join(f"<div class='layer-{i}'>" for i in range(depth))
        + "<span class='author'>By Jane Doe</span>"
        + f"<article>{paragraphs}</article>"
        + "</div>" * depth
        + "</body></html>"
    )

    # 1. Verify _find_byline never calls all_text() on full-page wrappers (trimmed_len > 240).
    builder = _TreeBuilder()
    builder.feed(html)
    builder.close()
    _compute_dom_metrics(builder.root)

    wrapper_all_text_calls = 0
    orig_all_text = _Node.all_text

    def guarded_all_text(self: _Node) -> str:
        nonlocal wrapper_all_text_calls
        if self._metrics is not None and self._metrics.trimmed_len > 240:
            wrapper_all_text_calls += 1
        return orig_all_text(self)

    monkeypatch.setattr(_Node, "all_text", guarded_all_text)
    assert _find_byline(builder.root) == "Jane Doe"
    assert wrapper_all_text_calls == 0

    # 2. Verify candidate scoring tokenizes each <p> at most once (instead of O(depth * num_p)).
    monkeypatch.setattr(_Node, "all_text", orig_all_text)
    count_calls = 0
    orig_count = fetch_module.count_source_units

    def counting_units(text: str, pair=None) -> int:
        nonlocal count_calls
        count_calls += 1
        return orig_count(text, pair=pair)

    monkeypatch.setattr(fetch_module, "count_source_units", counting_units)
    result = extract_article(html)
    assert result["byline"] == "Jane Doe"
    assert len(result["blocks"]) == 10
    # 10 in _compute_dom_metrics + 10 in _extract_candidate + 10 in normalize_blocks = 30.
    # Quadratic scoring would have called count_source_units > 800 times for depth=40.
    assert 0 < count_calls <= 35, f"expected linear count_source_units calls, got {count_calls}"


def test_extract_article_linear_scaling_nested_divs_and_div_br_fallback():
    import time

    depth = 120
    # 1. Deeply nested <p> document.
    p_body = "\n".join(f"<p>{filler(f'section-{i}', 2)}</p>" for i in range(12))
    nested_p_html = (
        "<html><head><title>Deep P</title></head><body>"
        + "".join(f"<div class='wrap-{i}'>" for i in range(depth))
        + f"<div class='article-body'>{p_body}</div>"
        + "</div>" * depth
        + "</body></html>"
    )
    t0 = time.perf_counter()
    p_res = extract_article(nested_p_html)
    p_elapsed = time.perf_counter() - t0
    assert len(p_res["blocks"]) == 12
    assert p_res["words"] >= 120
    assert p_elapsed < 1.0, f"nested <p> extraction too slow: {p_elapsed:.3f}s"

    # 2. Deeply nested <div>/<br> fallback document (no <p> tags).
    br_body = "<br><br>".join(filler(f"br-chunk-{i}", 2) for i in range(8))
    leaf_divs = "\n".join(f"<div class='line'>{filler(f'leaf-{i}', 2)}</div>" for i in range(6))
    nested_br_html = (
        "<html><head><title>Deep BR</title></head><body>"
        + "".join(f"<div class='shell-{i}'>" for i in range(depth))
        + f"<div class='story-content'>{br_body}{leaf_divs}</div>"
        + "</div>" * depth
        + "</body></html>"
    )
    t1 = time.perf_counter()
    br_res = extract_article(nested_br_html)
    br_elapsed = time.perf_counter() - t1
    assert br_res["words"] >= 120
    assert len(br_res["blocks"]) >= 10
    assert br_elapsed < 1.0, f"nested div/br extraction too slow: {br_elapsed:.3f}s"


def test_extract_article_strips_ruby_rt_and_rp_including_omitted_end_tags():
    # Include both closed and HTML5 optional-end-tag <ruby> markup.
    body_p1 = (
        "<p><ruby>日本<rt>にほん</rt></ruby>のニュースを"
        "<ruby>漢字<rp>(</rp><rt>かんじ</rt><rp>)</rp></ruby>で"
        "<ruby>読<rt>よ</rt></ruby>む。"
        " " + filler("japanese reading", 4) + "</p>"
    )
    body_p2 = (
        "<p><ruby><rb>日本<rt>にほん<rb>語<rt>ご</ruby>と"
        "<ruby>東京<rp>(<rt>とうきょう<rp>)</ruby>の"
        "<ruby><rb>新聞<rt>しんぶん</ruby>。"
        " " + filler("ruby parsing", 4) + "</p>"
    )
    html = (
        "<html><head><title>Ruby News</title></head>"
        f"<body><article>{body_p1}{body_p2}</article></body></html>"
    )
    result = extract_article(html)
    texts = [b["text"] for b in result["blocks"]]
    joined = " ".join(texts)

    assert "日本のニュースを漢字で読む。" in joined
    assert "日本語と東京の新聞。" in joined
    for leaked in ("にほん", "かんじ", "(かんじ)", "とうきょう", "しんぶん"):
        assert leaked not in joined, f"ruby reading leaked into extracted text: {leaked!r} in {joined!r}"


def test_epub_extraction_strips_ruby_rt_and_rp():
    from app.fetch.local import _extract_epub_xhtml

    xhtml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Chapter 1</title></head>'
        "<body>"
        "<p><ruby>日本<rp>(</rp><rt>にほん</rt><rp>)</rp></ruby>のニュースを"
        "<ruby><rb>漢字<rt>かんじ<rb>学習<rt>がくしゅう</ruby>で学ぶ。</p>"
        "</body></html>"
    )
    _title, body_text, _units = _extract_epub_xhtml(xhtml)
    assert "日本のニュースを漢字学習で学ぶ。" in body_text
    assert "にほん" not in body_text
    assert "かんじ" not in body_text
    assert "がくしゅう" not in body_text


# ----------------------------------------- fetch/http.py error & charset paths --


def test_fetch_http_normalize_and_sanitize_url_edge_cases():
    from app import fetch as fetch_pkg
    from app.fetch import http as fetch_http

    assert not hasattr(fetch_http, "fetch_json")
    assert not hasattr(fetch_http, "_JSON_CONTENT_TYPES")
    assert not hasattr(fetch_pkg, "fetch_json")
    assert not hasattr(fetch_pkg, "_JSON_CONTENT_TYPES")

    assert fetch_http._normalize_fetch_url("example.com/article") == "https://example.com/article"
    assert fetch_http._normalize_fetch_url("93.184.216.34:8443/article") == "https://93.184.216.34:8443/article"
    with pytest.raises(FetchError) as bad_port:
        fetch_http._normalize_fetch_url("93.184.216.34:notaport/article")
    assert bad_port.value.code == "invalid_url"

    assert fetch_http._sanitize_http_url("") is None
    assert fetch_http._sanitize_http_url("https://example.com/a\r\nb") is None
    assert fetch_http._sanitize_http_url("http://example.com:0/path") is None
    assert fetch_http._sanitize_http_url("https://example.com:443/path") == "https://example.com:443/path"

    parsed = fetch_http._validate_public_url("https://example.com/page", resolve_dns=False)
    assert parsed.hostname == "example.com"
    with pytest.raises(FetchError) as ssrf:
        fetch_http._validate_public_url("http://127.0.0.1/secret", resolve_dns=False)
    assert ssrf.value.code == "ssrf_blocked"


def test_fetch_http_charset_lookup_xml_sniffing_and_decode_fallbacks():
    from app.fetch.http import _lookup_charset, _sniff_meta_charset, decode_html_bytes

    assert _lookup_charset("  ''  ") is None
    assert _lookup_charset("nonexistent-codec-xyz") is None

    xml_head = '<?xml version="1.0" encoding="iso-8859-1"?><html/>'
    assert _sniff_meta_charset(xml_head) == "cp1252"

    assert decode_html_bytes(b"") == ""
    # Valid cp1252 bytes that are invalid UTF-8 (0xe9 = é, 0x80 = €)
    assert decode_html_bytes(b"caf\xe9 \x80") == "café €"
    # Bytes undefined in cp1252 (0x81, 0x8d, 0x8f, 0x90, 0x9d) fall back to UTF-8 replace
    replaced = decode_html_bytes(b"bad \x81\x8d\x8f\x90\x9d bytes")
    assert "\ufffd" in replaced
    assert replaced.startswith("bad ")


def test_fetch_http_diagnose_http_error_paywall_bot_and_fallbacks():
    from app import net
    from app.fetch.http import _PAYWALL_MARKERS, _diagnose_http_error

    # HTTP 401 and 402 -> paywall
    for status in (401, 402):
        err = _diagnose_http_error(
            net.NetError(f"HTTP {status}", code="http_error", status_code=status, headers={}, body=b"")
        )
        assert err.code == "paywall"
        assert err.status_code == status
        assert err.retryable is False
        assert err.suggest_extension is True

    # HTTP 403 with paywall marker -> paywall
    marker = _PAYWALL_MARKERS[0]
    err_403_pw = _diagnose_http_error(
        net.NetError(
            "HTTP 403",
            code="http_error",
            status_code=403,
            headers={},
            body=f"<html><body>{marker}</body></html>".encode(),
        )
    )
    assert err_403_pw.code == "paywall"
    assert err_403_pw.status_code == 403
    assert err_403_pw.retryable is False
    assert err_403_pw.suggest_extension is True

    # Bot challenge on 403/429/503 via Cloudflare/bot header or body marker
    err_cf = _diagnose_http_error(
        net.NetError(
            "HTTP 403",
            code="http_error",
            status_code=403,
            headers={"cf-mitigated": "challenge"},
            body=b"Access denied",
        )
    )
    assert err_cf.code == "bot_challenge"
    assert err_cf.retryable is False
    assert err_cf.suggest_extension is True

    err_503_bot = _diagnose_http_error(
        net.NetError(
            "HTTP 503",
            code="http_error",
            status_code=503,
            headers={"server": "cloudflare"},
            body=b"Just a moment...",
        )
    )
    assert err_503_bot.code == "bot_challenge"
    assert err_503_bot.retryable is True

    # Generic 403 and 429 fallbacks
    err_403 = _diagnose_http_error(
        net.NetError("HTTP 403", code="http_error", status_code=403, headers={}, body=b"Forbidden")
    )
    assert err_403.code == "http_error"
    assert err_403.status_code == 403
    assert err_403.retryable is False
    assert err_403.suggest_extension is True

    err_429 = _diagnose_http_error(
        net.NetError("HTTP 429", code="http_error", status_code=429, headers={}, body=b"Too many requests")
    )
    assert err_429.code == "http_error"
    assert err_429.status_code == 429
    assert err_429.retryable is True
    assert err_429.suggest_extension is True

    # Non-bot 503 passes through original NetError fields
    err_503 = _diagnose_http_error(
        net.NetError("HTTP 503", code="http_error", status_code=503, retryable=True, headers={}, body=b"Maintenance")
    )
    assert err_503.code == "http_error"
    assert err_503.status_code == 503
    assert err_503.retryable is True
    assert err_503.suggest_extension is False


def test_fetch_url_success_and_diagnosed_error_dispatch(monkeypatch: pytest.MonkeyPatch):
    from app import net
    from app.fetch.http import fetch_url

    def fake_ok(url, **kwargs):
        return net.HttpResponse(
            url="https://example.com/final",
            status=200,
            headers={"content-type": "text/html; charset=iso-8859-1"},
            body=b"<p>caf\xe9</p>",
            content_type="text/html",
            charset_hint="iso-8859-1",
        )

    monkeypatch.setattr(net, "http_request", fake_ok)
    html, final_url = fetch_url("example.com/start")
    assert html == "<p>café</p>"
    assert final_url == "https://example.com/final"

    def fake_paywall(url, **kwargs):
        raise net.NetError("HTTP 402", code="http_error", status_code=402, headers={}, body=b"")

    monkeypatch.setattr(net, "http_request", fake_paywall)
    with pytest.raises(FetchError) as caught:
        fetch_url("https://example.com/paid")
    assert caught.value.code == "paywall"
    assert caught.value.status_code == 402



