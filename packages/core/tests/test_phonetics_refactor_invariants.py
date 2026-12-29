"""Regression and architectural invariant tests for refactored phonetics G2P and note modules."""

from __future__ import annotations

import ast
import pathlib
import re

from app.languages import phonetics
from app.languages.phonetics import _g2p_common, _notes_common

PHONETICS_DIR = pathlib.Path(__file__).resolve().parents[1] / "app" / "languages" / "phonetics"


def _ast_cyclomatic_complexity(node: ast.AST) -> int:
    complexity = 1
    for child in ast.walk(node):
        if isinstance(
            child,
            (
                ast.If,
                ast.While,
                ast.For,
                ast.AsyncFor,
                ast.ExceptHandler,
                ast.IfExp,
                ast.With,
                ast.AsyncWith,
                ast.Assert,
            ),
        ):
            complexity += 1
        elif isinstance(child, ast.BoolOp):
            complexity += len(child.values) - 1
        elif isinstance(child, ast.comprehension):
            complexity += 1 + len(child.ifs)
    return complexity


def test_phonetics_complexity_and_public_sibling_import_invariants() -> None:
    for path in sorted(PHONETICS_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        is_notes = path.name.endswith("_notes.py") or path.name == "_notes_common.py"
        cc_limit = 10 if is_notes else 12
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                cc = _ast_cyclomatic_complexity(node)
                assert cc <= cc_limit, f"{path.name}:{node.lineno} {node.name} has CC={cc} (> {cc_limit})"
            if path.name.endswith("_notes.py") and isinstance(node, ast.ImportFrom):
                if node.module and not node.module.startswith("_"):
                    for alias in node.names:
                        assert not alias.name.startswith("_"), (
                            f"{path.name} imports private symbol {alias.name!r} from {node.module!r}"
                        )


def test_phonetics_single_source_registry_and_docstring() -> None:
    assert not hasattr(phonetics, "_RAW_FOR_BUILTIN")
    doc = phonetics.__doc__ or ""
    for code in ("es", "fr", "de", "en", "it", "pt", "ru"):
        assert f"``{code}``" in doc
        transcriber = phonetics._TRANSCRIBERS[code]
        assert callable(getattr(transcriber, "_raw_transcriber", None))


def test_g2p_common_and_notes_common_edge_cases() -> None:
    word_re = re.compile(r"[a-z]+")
    non_latin = re.compile(r"[^a-z\s]")
    assert _g2p_common.transcribe_phrase("hello", non_script_re=non_latin, word_re=word_re) is None
    assert _g2p_common.syllabify_maximal_onset([], []) == []
    assert _g2p_common.syllabify_maximal_onset([("p", False)], []) == [[("p", False)]]
    assert _g2p_common.match_prefix_table("abc", (("xy", "z"),)) is None

    assert _notes_common.format_note_cues([]) is None
    assert _notes_common.format_note_cues(["   ", ""]) is None
    long_cue = " ".join(f"w{i}" for i in range(15)) + ";"
    formatted = _notes_common.format_note_cues([long_cue])
    assert formatted is not None
    assert len(formatted.split()) == 12
    assert not formatted.endswith((";", ","))
    packed = _notes_common.format_note_cues(
        [
            "soft sign palatalizes consonant",
            "unstressed о reduces to /ɐ/ or /ə/",
            "stress on marked syllable",
        ]
    )
    assert packed == "Soft sign palatalizes consonant; unstressed о reduces to /ɐ/ or /ə/"
    assert len(packed.split()) <= _notes_common.DEFAULT_MAX_NOTE_WORDS
    assert _notes_common.prepare_ipa_note_inputs(
        "hello",
        non_script_re=non_latin,
        word_re=re.compile(r"[0-9]+"),
        to_ipa=lambda _s: "/helo/",
    ) is None
    assert _notes_common.build_text_note(
        None,
        script_re=re.compile(r"[a-z]"),
        preprocess=lambda s: s,
        extract_primary=lambda s: s,
        collect_cues=lambda _r, _p: [],
    ) is None
