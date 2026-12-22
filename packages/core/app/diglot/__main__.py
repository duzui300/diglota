"""CLI inspection helper for ``python -m app.diglot``."""

from __future__ import annotations

import sys
from pathlib import Path

from .corpus import parse_corpus


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    here = Path(__file__).resolve()
    core_corpus = here.parents[2] / "corpus"
    fallback = core_corpus if core_corpus.exists() else here.parents[4] / "corpus"
    target = Path(args[0]) if args else fallback
    for art in parse_corpus(target):
        s = art.stats()
        print(f"{art.slug}")
        print(f"    title   : {art.title}")
        print(f"    author  : {art.author}")
        print(f"    day     : {art.day}   blocks: {len(art.blocks)}")
        print(f"    target  : {s['target_ratio']:.0%} of {s['words']} words")
        print(f"    vocab   : {len(art.focus_pairs())} focus pairs, {len(art.vocab)} anchors")
        print(f"    grammar : {len(art.grammar)} notes")
    return 0


if __name__ == "__main__":  # pragma: no cover - manual inspection helper
    raise SystemExit(main())
