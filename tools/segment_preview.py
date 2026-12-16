"""Render a parsed article back to text with language tags made visible.

Target-language runs are wrapped in braces with their language code (for example
``{ES ...}``, ``{FR ...}``, ``{KO ...}``), glosses appear in angle brackets, and
focus words keep their asterisks.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "core"))

from app import diglot  # noqa: E402
from app.config import corpus_dir  # noqa: E402
from app.languages import get_pair_or_default  # noqa: E402

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

CORPUS = corpus_dir()


def render(article: diglot.Article) -> str:
    pair = get_pair_or_default(article.language_pair)
    tag = pair.target.code.upper()
    out: list[str] = [f"# {article.title} [{pair.id}]", f"by {article.author}", ""]
    for block in article.blocks:
        if block.kind == "h":
            out.append(f"\n{'#' * block.level} {block.plain}\n")
            continue
        if block.kind in ("byline", "date"):
            out.append(f"  [{block.kind}: {block.plain}]")
            continue
        line = []
        for span in block.spans:
            if pair.is_target_span(span.lang):
                text = f"*{span.text}*" if span.bold else span.text
                gloss = f"<{span.gloss}>" if span.gloss else ""
                line.append(f"{{{tag} {text.strip()}}}{gloss}")
            else:
                line.append(span.text)
        out.append("".join(line).strip())
    return "\n".join(out)


def main() -> None:
    wanted = sys.argv[1] if len(sys.argv) > 1 else None
    wanted_path = Path(wanted) if wanted else None
    if wanted_path and wanted_path.is_file():
        articles = diglot.parse_file(wanted_path)
    else:
        needle = wanted_path.stem if wanted_path and wanted_path.suffix == ".md" else wanted
        articles = [
            article for article in diglot.parse_corpus(CORPUS)
            if not needle or needle in article.slug
        ]
    for article in articles:
        print("=" * 100)
        print(render(article))
        print()
        print(f"--- focus vocab ({len(article.focus_pairs())}) ---")
        for pair in article.focus_pairs()[:25]:
            print(f"    {pair.es!r}  ->  {pair.en!r}")
        print(f"--- anchors ({len(article.vocab)}) ---")
        for anchor in article.vocab[:8]:
            print(f"    {anchor.term!r} / {anchor.gloss!r} / {len(anchor.examples)} ex")
        print(f"--- grammar ({len(article.grammar)}) ---")
        for note in article.grammar[:8]:
            print(f"    {note.title!r}")
            print(f"        ex : {(note.example or '')[:110]!r}")
            print(f"        exp: {(note.explanation or '')[:110]!r}")


if __name__ == "__main__":
    main()
