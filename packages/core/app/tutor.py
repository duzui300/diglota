"""The tutor: inline word glosses, grammar explanations, translations, and review cloze."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from .cache_keys import PROMPT_VERSION as PROMPT_VERSION
from .cache_keys import cache_key as cache_key
from .languages import (
    DEFAULT_PAIR,
    LanguagePair,
    arabic_transliterate,
    deterministic_ipa,
    korean_reading_aid,
    normalize_ipa,
)
from .llm import LLMClient, LLMError

log = logging.getLogger("diglot.tutor")

SYSTEM = DEFAULT_PAIR.system_prompt()

GLOSS_TIMEOUT = 25
LOCAL_GLOSS_TIMEOUT = 60
EXPLAIN_TIMEOUT = 60
BATCH_TIMEOUT = 150

_DEFAULT_LEMMA_GUIDANCE = (
    "dictionary/citation form (e.g. base or infinitive form for verbs, "
    "uninflected base form for nouns and adjectives)"
)

_GLOSS_SYSTEM_TEMPLATE = """{system}

You act as an inline dictionary for a reader who clicked a {target_name} word or phrase.
Always respond with a single compact JSON object containing exactly these keys:
{{
  "lemma": "{lemma_guidance}",
  "display": "the form as it appears in the sentence",
  "pos": "one of: noun, verb, adjective, adverb, pronoun, preposition, conjunction, phrase, interjection",
  "gloss": "short {base_name} translation, 1-4 words",
  "reading": "{reading_guidance}",
  "hanja": "{hanja_guidance}",
  "ipa": "{ipa_guidance}",
  "pronunciation_note": "{pronunciation_note_guidance}",
  "sense": "which sense this is in {base_name}, at most 12 words",
  "note": "1-2 short {base_name} sentences on form/usage/pitfalls, or empty string",
  "example": "one short different {target_name} sentence using the same sense",
  "example_en": "its {base_name} translation",
  "related": ["up to 3 useful related forms, e.g. base form or key inflections"]
}}
Keep every field concise and accurate. Output JSON only."""


def _count_answer_units(text: str, pair: LanguagePair | None) -> int:
    if not text:
        return 0
    if pair is not None and not pair.base.word_spaced:
        return pair.base.count_units(text)
    if pair is None:
        cjk_chars = sum(
            1 for ch in text
            if ("\u3040" <= ch <= "\u30ff") or ("\u4e00" <= ch <= "\u9fff") or ("\u3400" <= ch <= "\u4dbf")
        )
        if cjk_chars > len(text) // 3:
            return max(1, (cjk_chars + 1) // 2) + len(text.split()) - 1
    return len(text.split())


def trim_answer(text: str, *, max_words: int = 130, pair: LanguagePair | None = None) -> str:
    """Backstop for an answer that ignores its length instruction."""
    if not text or _count_answer_units(text, pair) <= max_words:
        return text

    kept: list[str] = []
    used = 0
    for line in text.splitlines():
        words = _count_answer_units(line, pair)
        if kept and used + words > max_words:
            break
        kept.append(line)
        used += words

    trimmed = "\n".join(kept).strip() or text
    if _count_answer_units(trimmed, pair) > max_words:
        splitter = pair.split_sentences if pair is not None else DEFAULT_PAIR.split_sentences
        sentences = splitter(trimmed)
        if len(sentences) > 1:
            joiner = "" if (pair is not None and not pair.base.word_spaced) else " "
            while len(sentences) > 1 and _count_answer_units(joiner.join(sentences), pair) > max_words:
                sentences.pop()
            trimmed = joiner.join(sentences)
    return trimmed


_trim_answer = trim_answer


class Tutor:
    def __init__(self, client: LLMClient, *, pair: LanguagePair | None = None) -> None:
        self.client = client
        self.pair = pair or DEFAULT_PAIR

    def gloss_word(self, *, word: str, sentence: str, article_title: str) -> dict[str, Any]:
        """The dictionary entry behind a click in the reader."""
        pair = self.pair
        aid_map = {aid.id: aid for aid in pair.target.reading_aids}
        if "furigana" in aid_map:
            reading_guidance = "hiragana/kana reading for Japanese kanji terms, or empty string if already pure kana"
        elif "pinyin" in aid_map:
            reading_guidance = "Mandarin Pinyin with tone marks for Chinese Hanzi terms (e.g. shìchǎng), or empty string"
        elif "tashkeel" in aid_map:
            reading_guidance = (
                "Latin transliteration for Arabic terms (e.g. kitāb, marḥaban); "
                "include vocalization marks (harakat/tashkeel) in display and lemma"
            )
        elif "romanization" in aid_map:
            reading_guidance = (
                "Revised Romanization of Korean for Hangul terms (e.g. hangugeo), or empty string"
            )
        else:
            reading_guidance = "phonetic or script reading if helpful, otherwise empty string"
        if "hanja" in aid_map:
            hanja_guidance = "Sino-Korean hanja characters (e.g. 經濟) for Sino-Korean words, or empty string"
        else:
            hanja_guidance = "empty string"
        if "ipa" in aid_map:
            hint = aid_map["ipa"].prompt_hint or f"broad {pair.target.name} IPA wrapped in slashes"
            ipa_guidance = (
                f"broad IPA wrapped in slashes like /.../ for the exact queried surface word (not the lemma); "
                f"use true IPA symbols, never English respellings ({hint})"
            )
            pronunciation_note_guidance = (
                f"at most 12 words in {pair.base.name} on silent letters, liaison, or stress, or empty string"
            )
        else:
            ipa_guidance = (
                "broad IPA wrapped in slashes for the exact queried surface word if helpful, otherwise empty string"
            )
            pronunciation_note_guidance = "at most 12 words on pronunciation if notable, otherwise empty string"
        system = _GLOSS_SYSTEM_TEMPLATE.format(
            system=pair.system_prompt(),
            target_name=pair.target.name,
            base_name=pair.base.name,
            lemma_guidance=pair.target.lemma_guidance or _DEFAULT_LEMMA_GUIDANCE,
            reading_guidance=reading_guidance,
            hanja_guidance=hanja_guidance,
            ipa_guidance=ipa_guidance,
            pronunciation_note_guidance=pronunciation_note_guidance,
        )
        title_line = f'Article: "{article_title}"\n' if article_title else ""
        prompt = f'{title_line}Word: "{word}"\nSentence: {sentence}'
        is_local = bool(getattr(self.client, "is_local", False))
        timeout = LOCAL_GLOSS_TIMEOUT if is_local else GLOSS_TIMEOUT
        attempts = 1 if is_local else 2
        data, _ = self.client.complete_json(
            prompt,
            system=system,
            max_tokens=600,
            effort="none",
            timeout=timeout,
            attempts=attempts,
        )
        result = _as_dict(data)
        if "tashkeel" in aid_map and not str(result.get("reading") or "").strip():
            display_val = result.get("display")
            fallback_reading = (
                arabic_transliterate(display_val if isinstance(display_val, str) else "")
                or arabic_transliterate(word)
            )
            if fallback_reading:
                result["reading"] = fallback_reading
        elif "romanization" in aid_map and not str(result.get("reading") or "").strip():
            display_val = result.get("display")
            fallback_reading = (
                korean_reading_aid(display_val if isinstance(display_val, str) else "")
                or korean_reading_aid(word)
            )
            if fallback_reading:
                result["reading"] = fallback_reading
        raw_ipa = result.get("ipa")
        normalized_ipa = normalize_ipa(raw_ipa if isinstance(raw_ipa, str) else None)
        det_ipa = deterministic_ipa(word, pair.target.code)
        if det_ipa:
            result["ipa"] = det_ipa
        elif normalized_ipa:
            result["ipa"] = normalized_ipa
        elif "ipa" in result:
            result["ipa"] = ""
        return result

    def _explain_prompt(self, *, text: str, sentence: str, question: str | None = None) -> str:
        target_name = self.pair.target.name
        base_name = self.pair.base.name
        means_h, grammar_h, watch_h = self.pair.base.explain_headings
        return f"""A learner is reading a {target_name} article and asked about this passage:

"{text}"

In this sentence:
{sentence}

{("Their question: " + question) if question else "Explain what it means here, and the grammar that matters."}

Answer in {base_name} in at most 60 words. Use exactly this shape, and drop a line rather than pad it:

- **{means_h}:** what it means in this sentence, in a few words
- **{grammar_h}:** the one construction worth knowing -- only if there is something surprising
- **{watch_h}:** the mistake a learner actually makes -- only if there is one

Rules: no preamble, do not restate the question or the sentence, do not explain words the learner did not ask about, do not list every word's morphology, do not add a closing summary. One short clause per line."""

    def explain(self, *, text: str, sentence: str, question: str | None = None) -> str:
        """A short explanation of a phrase, optionally answering a question."""
        prompt = self._explain_prompt(text=text, sentence=sentence, question=question)
        result = self.client.complete(
            prompt, system=self.pair.system_prompt(), max_tokens=700, effort="low",
            timeout=EXPLAIN_TIMEOUT, attempts=2,
        )
        return trim_answer(result.text.strip(), pair=self.pair)

    def stream_explain(self, *, text: str, sentence: str, question: str | None = None) -> Iterator[str]:
        """Stream a short grammar explanation delta by delta."""
        prompt = self._explain_prompt(text=text, sentence=sentence, question=question)
        yield from self.client.stream_chat(
            self.pair.system_prompt(),
            prompt,
            max_tokens=700,
            temperature=0.2,
            effort="low",
            timeout=EXPLAIN_TIMEOUT,
        )

    def cloze_candidates_result(self, *, word: str, sentence: str) -> ClozeOutcome:
        """Return a typed cloze outcome distinguishing LLMError from genuine non-matches."""
        pair = self.pair
        target_name = pair.target.name
        prompt = f"""In this {target_name} sentence, the learner is studying the word "{word}":

{sentence}

Return JSON: {{"surface": "the exact substring of the sentence to replace with a blank -- the inflected form of {word} as it appears, including any attached pronoun. Empty string if the word does not appear."}}"""
        try:
            data, _ = self.client.complete_json(
                prompt, system=pair.system_prompt(), max_tokens=400,
                timeout=GLOSS_TIMEOUT, attempts=1,
            )
        except LLMError:
            return ClozeOutcome(sentence=None, error=True)
        surface = str(_as_dict(data).get("surface") or "").strip()
        if surface and surface in sentence:
            return ClozeOutcome(
                sentence=sentence.replace(surface, "_____", 1),
                error=False,
                surface=surface,
            )
        return ClozeOutcome(sentence=None, error=False)

    def cloze_candidates(self, *, word: str, sentence: str) -> str | None:
        """A sentence from the article with the target word blanked out."""
        return self.cloze_candidates_result(word=word, sentence=sentence).sentence

    def _sentence_translation_prompt(self, *, sentence: str, target: str) -> str:
        return f"""Translate this sentence into {target}. Return only the translation, no commentary.

{sentence}"""

    def sentence_translation(self, *, sentence: str, target: str) -> str:
        """A full translation of one sentence, for the reader's selection popover."""
        prompt = self._sentence_translation_prompt(sentence=sentence, target=target)
        system = self.pair.translation_system_prompt(target)
        result = self.client.complete(
            prompt, system=system, max_tokens=600, temperature=0.0,
            timeout=GLOSS_TIMEOUT, attempts=2,
        )
        return result.text.strip()

    def stream_sentence_translation(self, *, sentence: str, target: str) -> Iterator[str]:
        """Stream a full sentence translation delta by delta."""
        prompt = self._sentence_translation_prompt(sentence=sentence, target=target)
        system = self.pair.translation_system_prompt(target)
        yield from self.client.stream_chat(
            system,
            prompt,
            max_tokens=600,
            temperature=0.0,
            effort="low",
            timeout=GLOSS_TIMEOUT,
        )


@dataclass(frozen=True, slots=True)
class ClozeOutcome:
    """Result of a tutor cloze generation attempt."""

    sentence: str | None
    error: bool = False
    surface: str | None = None


def _as_dict(data: Any) -> dict[str, Any]:
    if isinstance(data, dict):
        return data
    if isinstance(data, list):
        return {"items": data}
    return {}
