"""Repeatable hot-path latency benchmark on an isolated temporary workspace."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "core"))

from fastapi.testclient import TestClient  # noqa: E402

from app.api import create_app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.runtime import App  # noqa: E402

SAMPLE_MD = (ROOT / "corpus" / "why-reading-teaches-a-language.md").read_text(encoding="utf-8")


def build_fixture(tmp: Path, n_articles: int = 24, n_words: int = 400) -> App:
    corpus_dir = tmp / "corpus"
    data_dir = tmp / "data"
    corpus_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)
    for idx in range(n_articles):
        text = SAMPLE_MD.replace(
            "Why reading teaches a language",
            f"Why reading teaches a language {idx}",
        )
        (corpus_dir / f"lesson-{idx:02d}.md").write_text(text, encoding="utf-8")

    settings = Settings(corpus_dir=corpus_dir, data_dir=data_dir)
    app_state = App(settings)
    app_state.library.refresh()
    for idx in range(n_words):
        app_state.store.add_word(
            term=f"palabra{idx}",
            lemma=f"palabra{idx}",
            gloss=f"word {idx}",
            context=f"Una palabra{idx} nueva en contexto.",
            article_slug="lesson-00",
        )
    for idx in range(min(6, n_articles)):
        app_state.store.save_progress(
            f"lesson-{idx:02d}",
            position=1.0 if idx < 3 else 0.45,
            seconds=120,
            completed=idx < 3,
        )
        app_state.store.log_event("read", slug=f"lesson-{idx:02d}", amount=120)
    return app_state


def bench(fn: Callable[[], object], runs: int = 10) -> dict[str, float | int]:
    fn()
    times: list[float] = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t0) * 1000.0)
    times.sort()
    return {
        "min_ms": round(times[0], 2),
        "median_ms": round(times[len(times) // 2], 2),
        "p90_ms": round(times[int(len(times) * 0.9)], 2),
        "runs": runs,
    }


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="diglota-bench-") as td:
        app_state = build_fixture(Path(td))
        client = TestClient(create_app(app_state))
        try:
            def get_library() -> None:
                resp = client.get("/api/library")
                assert resp.status_code == 200, resp.text

            def word_lookup() -> None:
                resp = client.post(
                    "/api/word/lookup",
                    json={"term": "idioma", "slug": "lesson-00"},
                    headers={"X-Diglota-Request": "1"},
                )
                assert resp.status_code == 200, resp.text

            def get_stats() -> None:
                resp = client.get("/api/stats")
                assert resp.status_code == 200, resp.text

            results = {
                "library_refresh_warm": bench(app_state.library.refresh, runs=5),
                "get_library": bench(get_library, runs=10),
                "word_lookup": bench(word_lookup, runs=15),
                "get_stats": bench(get_stats, runs=10),
            }
            print(json.dumps(results, indent=2))
        finally:
            client.close()
            app_state.jobs.stop()
            app_state.store.close()


if __name__ == "__main__":
    main()
