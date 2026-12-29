"""Han-overlap segmenter and pure in-memory Han run splitter."""

from __future__ import annotations

import functools
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from ..scripts import is_pure_kana, script_predicate
from .protocol import HanVocabProvider, HanVocabSet, build_han_vocab_set
from .viterbi import viterbi_decode

_HAN_RUN_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]+")
_HAN_FULL_RE = re.compile(r"^[\u4e00-\u9fff\u3400-\u4dbf]+$")

_ZH_EXCLUSIVE_FUNCTION_CHARS = frozenset(
    "这那没给让从对过呢吗吧啊很我她它还们什么为虽经个哪你觉开说时样现进长见听读买卖车门问间关头风电飞气欢乐爱书饭馆园场铁"
    "热话语请谢认识记试课谁东马鸟鱼图广发变实经绘续线练终结统总药汉边违运选银杂难颜题类验齿龙樱"
)
_JA_EXCLUSIVE_KANJI_CHARS = frozenset(
    "図館電車駅気語東週飲読買売話聞見長開門問関頭風飛楽愛書飯園場鉄広発変実経絵続線練終結薬漢辺違運選銀雑難顔題類験鳥黒歯竜桜働畑込辻峠枠"
)
_SHARED_SINO_JA_WORDS = frozenset({"非常", "自己", "大家", "所以", "今日"})

_ZH_FALLBACK_WORDS: frozenset[str] = frozenset(
    "今天 明天 昨天 早上 上午 中午 下午 晚上 每天 周末 时间 时候 热茶 早茶 早饭 午饭 晚饭 包子 茶馆 咖啡馆 朋友 老师 学生 公司 "
    "公园 图书馆 电车 市场 房子 城市 世界 国家 地方 家庭 中国 北京 上海 我们 你们 他们 她们 它们 这里 那里 什么 怎么 为什么 "
    "哪个 这个 那个 这些 那些 你好 星期 天气 心情 故事 新闻 文章 语言 汉字 词语 句子 工作 学习 生活 问题 开心 散步 看书 喝茶 "
    "上班 可以 没有 不是 还是 或者 而且 不过 其实 当然 应该 需要 开始 结束 知道 觉得 希望 喜欢 帮助 使用 发展 环境 文化 历史".split()
)
_JA_FALLBACK_KANJI_WORDS: frozenset[str] = frozenset(
    "喫茶店 電車 図書館 会社 天気 日本語 東京駅 東京 週末 駅 朝食 昼食 夕食 病院 銀行 郵便局 地下鉄 新幹線 映画館 美術館 "
    "友達 仕事 買い物 温泉 神社 景色 季節 写真 雑誌 小説 音楽 映画 約束 準備 練習 経験 説明 質問 返事 連絡 確認 予定 計画 切符".split()
)

_DEFAULT_HAN_VOCAB_PROVIDER: HanVocabProvider | None = None


def is_pure_han_compound(term: str, *, min_len: int = 2) -> bool:
    """Return whether ``term`` is a pure-Han string of at least ``min_len`` characters."""
    return len(term) >= min_len and bool(_HAN_FULL_RE.match(term))


def build_han_vocab_with_fallbacks(
    zh_words: Iterable[str],
    ja_words: Iterable[str],
) -> HanVocabSet:
    """Build a :class:`HanVocabSet` merged with the built-in ZH/JA fallback vocabularies."""
    return build_han_vocab_set(
        _ZH_FALLBACK_WORDS.union(zh_words),
        _JA_FALLBACK_KANJI_WORDS.union(ja_words),
        shared_words=_SHARED_SINO_JA_WORDS,
    )


@functools.lru_cache(maxsize=1)
def default_han_vocab_set() -> HanVocabSet:
    """Return the pure in-memory fallback Han vocabulary set."""
    return build_han_vocab_with_fallbacks((), ())


def set_default_han_vocab_provider(provider: HanVocabProvider | None) -> None:
    """Register a runtime-supplied Han vocabulary provider (or ``None`` for fallback)."""
    global _DEFAULT_HAN_VOCAB_PROVIDER
    _DEFAULT_HAN_VOCAB_PROVIDER = provider


def get_default_han_vocab_provider() -> HanVocabProvider | None:
    """Return the currently registered default Han vocabulary provider, if any."""
    return _DEFAULT_HAN_VOCAB_PROVIDER


def _resolve_han_vocab(vocab: HanVocabSet | HanVocabProvider | None = None) -> HanVocabSet:
    if isinstance(vocab, HanVocabSet):
        return vocab
    if vocab is not None:
        return vocab()
    if _DEFAULT_HAN_VOCAB_PROVIDER is not None:
        return _DEFAULT_HAN_VOCAB_PROVIDER()
    return default_han_vocab_set()


def _fmm_split_han(run: str, vocab: frozenset[str], max_len: int) -> list[str]:
    pieces: list[str] = []
    i, n = 0, len(run)
    while i < n:
        match = next(
            (run[i:j] for j in range(min(n, i + max_len), i + 1, -1) if run[i:j] in vocab),
            "",
        )
        pieces.append(match or run[i])
        i += len(match) if match else 1
    return pieces


def _bmm_split_han(run: str, vocab: frozenset[str], max_len: int) -> list[str]:
    pieces: list[str] = []
    j = len(run)
    while j > 0:
        match = next(
            (run[k:j] for k in range(max(0, j - max_len), j - 1) if run[k:j] in vocab),
            "",
        )
        pieces.append(match or run[j - 1])
        j -= len(match) if match else 1
    pieces.reverse()
    return pieces


def _pick_han_split(fwd: list[str], bwd: list[str]) -> list[str]:
    if fwd == bwd:
        return fwd
    if len(fwd) != len(bwd):
        return fwd if len(fwd) < len(bwd) else bwd
    fwd_singles = sum(len(t) == 1 for t in fwd)
    bwd_singles = sum(len(t) == 1 for t in bwd)
    return fwd if fwd_singles < bwd_singles else bwd


def split_han_run(
    run: str,
    *,
    vocab: HanVocabSet | HanVocabProvider | None = None,
) -> list[str]:
    """Split a contiguous pure-Han run into lexical sub-units using a Han vocabulary."""
    if len(run) <= 1:
        return [run] if run else []
    vocab_set = _resolve_han_vocab(vocab)
    if run in vocab_set.split_vocab:
        return [run]
    fwd = _fmm_split_han(run, vocab_set.split_vocab, vocab_set.max_len)
    bwd = _bmm_split_han(run, vocab_set.split_vocab, vocab_set.max_len)
    return _pick_han_split(fwd, bwd)


def _han_core_span(part: str) -> tuple[int, int] | None:
    is_cjk = script_predicate("cjk")
    start = next((idx for idx, ch in enumerate(part) if is_cjk(ch)), len(part))
    end = len(part) - next((idx for idx, ch in enumerate(reversed(part)) if is_cjk(ch)), len(part))
    core = part[start:end]
    if len(core) <= 1 or not all(is_cjk(ch) for ch in core):
        return None
    return start, end


def split_han_unit(
    part: str,
    *,
    vocab: HanVocabSet | HanVocabProvider | None = None,
) -> list[str]:
    """Split a kana-free Han unit into lexical sub-units while preserving edge punctuation."""
    if not part or any(is_pure_kana(ch) for ch in part):
        return [part] if part else []
    bounds = _han_core_span(part)
    if bounds is None:
        return [part]
    start, end = bounds
    pieces = split_han_run(part[start:end], vocab=vocab)
    if len(pieces) <= 1:
        return [part]
    pieces[0], pieces[-1] = part[:start] + pieces[0], pieces[-1] + part[end:]
    return pieces


@dataclass(frozen=True)
class HanOverlapSegmenter:
    """Segmenter for Han-overlapping pairs (``ja-zh`` and ``zh-ja``)."""

    base_code: str
    target_code: str
    base_script: str
    target_script: str
    zh_words: frozenset[str] = frozenset()
    switch_penalty: float = 1.2
    punctuated_switch: float = 0.35
    vocab_provider: HanVocabSet | HanVocabProvider | None = field(default=None, repr=False, compare=False)

    _zh_single_chars: frozenset[str] = field(init=False, repr=False, compare=False)
    _zh_multi_words: tuple[str, ...] = field(init=False, repr=False, compare=False)
    _zh_exclusive_chars: frozenset[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        singles = frozenset(w for w in self.zh_words if len(w) == 1)
        multis = tuple(
            sorted(
                (w for w in self.zh_words if len(w) >= 2 and w not in _SHARED_SINO_JA_WORDS),
                key=len,
                reverse=True,
            )
        )
        object.__setattr__(self, "_zh_single_chars", singles)
        object.__setattr__(self, "_zh_multi_words", multis)
        object.__setattr__(self, "_zh_exclusive_chars", _ZH_EXCLUSIVE_FUNCTION_CHARS)

    def _zh_sign(self) -> float:
        return 1.0 if self.target_script == "cjk" else -1.0

    def _score_han_heuristics(self, han_core: str) -> float:
        has_zh = any(ch in self._zh_exclusive_chars for ch in han_core)
        has_ja = any(ch in _JA_EXCLUSIVE_KANJI_CHARS for ch in han_core)
        if has_zh != has_ja:
            return 1.8 if has_zh else -1.8
        if any(mw in han_core for mw in self._zh_multi_words):
            return 2.0
        if len(han_core) >= 3 and sum(ch in self._zh_single_chars for ch in han_core) >= 2:
            return 0.8
        return 0.0

    def _score_han_core(self, han_core: str, vocab_set: HanVocabSet) -> float:
        if han_core in vocab_set.ja_exclusive:
            return -2.0
        if han_core in vocab_set.zh_exclusive:
            return 2.0
        if han_core in _SHARED_SINO_JA_WORDS:
            return 0.0
        return self._score_han_heuristics(han_core)

    def word_score(self, word: str) -> float:
        if not word:
            return 0.0
        zh_sign = self._zh_sign()
        if any(is_pure_kana(ch) for ch in word):
            return -2.5 * zh_sign
        is_cjk = script_predicate("cjk")
        han_core = "".join(ch for ch in word if is_cjk(ch))
        if not han_core:
            return 0.0
        vocab_set = _resolve_han_vocab(self.vocab_provider)
        return self._score_han_core(han_core, vocab_set) * zh_sign

    def decode(
        self,
        scores: Sequence[float],
        weights: Sequence[float] | None = None,
        soft_break: Sequence[bool] | None = None,
        *,
        base_return: Sequence[bool] | None = None,
        target_enter: Sequence[bool] | None = None,
    ) -> list[int]:
        return viterbi_decode(
            scores,
            weights=weights,
            switch_penalty=self.switch_penalty,
            soft_break=soft_break,
            punctuated_switch=self.punctuated_switch,
            base_return=base_return,
            target_enter=target_enter,
        )

    def has_target_language(self, text: str) -> bool:
        src = text or ""
        if self.target_script == "kana" and any(is_pure_kana(ch) for ch in src):
            return True
        return any(
            self.word_score(p) > 0.5
            for run in _HAN_RUN_RE.findall(src)
            for p in split_han_run(run, vocab=self.vocab_provider)
        )
