"""Mandarin Chinese language profile (``zh``)."""

from __future__ import annotations

import functools
import os
import re
import sqlite3
import sys
from pathlib import Path

from ..types import LanguageProfile, ReadingAid

ZH_WORD_PATTERN = r"[\u4e00-\u9fff\u3400-\u4dbf]+"
_ZH_RUN_RE = re.compile(ZH_WORD_PATTERN)
_ZH_FULL_RUN_RE = re.compile(r"^[\u4e00-\u9fff\u3400-\u4dbf]+$")

_ZH_SINGLE_PARTICLES = ("了", "着", "过", "们")

# Compact built-in core Chinese compounds so tokenization works cleanly even
# when bundled SQLite lexicons are absent in isolated test environments.
_ZH_CORE_WORDS: frozenset[str] = frozenset(
    """人们 为了 能源 智能 现在 而是 但是 重要 社会 因为 所以 虽然 如果 然后 已经
    非常 一起 大家 我们 你们 他们 她们 它们 自己 什么 怎么 为什么 哪个 这个 那个
    这些 那些 这里 那里 时候 什么时候 你好 星期 今天 明天 昨天 时间 问题 工作 学习
    生活 朋友 老师 学生 中国 北京 上海 城市 世界 国家 地方 家庭 房子 茶馆 早茶
    灯笼 高铁 缓解 公共汽车 解决方案 想法 过程 方向 到达 收到 暖和 难过 必要 不同
    总是 有时 很快 过去 思想 和平 对话 可以 没有 不是 还是 或者 而且 不过 其实
    当然 应该 需要 开始 结束 知道 觉得 希望 喜欢 帮助 使用 发展 环境 天气 文化
    历史 科学 技术 经济 教育 健康 安全 自然 传统 现代 建筑 设计 交通 铁路 运河
    气候 绿色 太阳 阳光 空气 声音 颜色 味道 心情 故事 新闻 文章 语言 汉字 词语
    句子 阅读 理解 记忆 研究 调查 报告 数据 系统 网络 信息 服务 市场 价格 公司
    企业 政府 社区 居民 邻居 游客 乘客 司机 医生 记者 很多 一些 许多 可能 正在
    一直 仍然 不仅 只有 只要 无论 尽管 除了 以前 以后 之间 周围 里面 外面 上面
    下面 前面 后面 旁边 中间""".split()
)


_ZH_LEXICONS_DIR: str | None = None


def set_zh_lexicons_dir(lexicons_dir: str | Path | None) -> None:
    """Register the Chinese lexicon directory configured by the runtime."""
    global _ZH_LEXICONS_DIR
    if lexicons_dir is None:
        _ZH_LEXICONS_DIR = None
        return
    normalized = str(lexicons_dir).strip()
    _ZH_LEXICONS_DIR = normalized or None


def _resolve_zh_lexicons_dir(lexicons_dir: str | Path | None = None) -> str:
    env_dir = os.environ.get("DIGLOT_LEXICONS", "").strip()
    if env_dir:
        return env_dir
    if lexicons_dir is not None:
        explicit = str(lexicons_dir).strip()
        if explicit:
            return explicit
    if _ZH_LEXICONS_DIR:
        return _ZH_LEXICONS_DIR
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return str(Path(meipass) / "lexicons")
    return str(Path(__file__).resolve().parents[5] / "lexicons")


@functools.lru_cache(maxsize=8)
def _load_zh_vocab(lexicons_dir: str) -> tuple[frozenset[str], int]:
    words: set[str] = set(_ZH_CORE_WORDS)
    base = Path(lexicons_dir)
    if base.is_dir():
        pivot_path = base / "pivot.db"
        if pivot_path.is_file():
            try:
                with sqlite3.connect(f"file:{pivot_path}?mode=ro", uri=True) as conn:
                    for sql in (
                        "SELECT term, lemma FROM terms_zh",
                        "SELECT term, lemma FROM pair_overrides WHERE pair_id LIKE '%-zh'",
                    ):
                        for term, lemma in conn.execute(sql):
                            for candidate in (term, lemma):
                                if candidate and len(candidate) >= 2 and _ZH_FULL_RUN_RE.match(candidate):
                                    words.add(candidate)
            except sqlite3.Error:
                pass
        for db_path in sorted(base.glob("*-zh.db")):
            try:
                conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            except sqlite3.Error:
                continue
            try:
                for term, lemma in conn.execute("SELECT term, lemma FROM entries"):
                    for candidate in (term, lemma):
                        if candidate and len(candidate) >= 2 and _ZH_FULL_RUN_RE.match(candidate):
                            words.add(candidate)
            except sqlite3.Error:
                pass
            finally:
                conn.close()
    vocab = frozenset(words)
    max_len = max((len(w) for w in vocab), default=1)
    return vocab, max_len


def _fmm_segment(run: str, vocab: frozenset[str], max_len: int) -> list[str]:
    out: list[str] = []
    n = len(run)
    i = 0
    while i < n:
        end = min(n, i + max_len)
        matched = False
        for j in range(end, i + 1, -1):
            piece = run[i:j]
            if piece in vocab:
                out.append(piece)
                i = j
                matched = True
                break
        if not matched:
            out.append(run[i])
            i += 1
    return out


def _bmm_segment(run: str, vocab: frozenset[str], max_len: int) -> list[str]:
    out: list[str] = []
    j = len(run)
    while j > 0:
        start = max(0, j - max_len)
        matched = False
        for i in range(start, j - 1):
            piece = run[i:j]
            if piece in vocab:
                out.append(piece)
                j = i
                matched = True
                break
        if not matched:
            out.append(run[j - 1])
            j -= 1
    out.reverse()
    return out


def _segment_zh_run(run: str, vocab: frozenset[str], max_len: int) -> list[str]:
    if len(run) <= 1 or run in vocab:
        return [run]
    fwd = _fmm_segment(run, vocab, max_len)
    bwd = _bmm_segment(run, vocab, max_len)
    if fwd == bwd:
        return fwd
    if len(fwd) != len(bwd):
        return fwd if len(fwd) < len(bwd) else bwd
    fwd_singles = sum(1 for tok in fwd if len(tok) == 1)
    bwd_singles = sum(1 for tok in bwd if len(tok) == 1)
    if fwd_singles != bwd_singles:
        return fwd if fwd_singles < bwd_singles else bwd
    return bwd


def chinese_tokenize(text: str, lexicons_dir: str | Path | None = None) -> list[str]:
    """Dictionary-guided bidirectional maximum-matching Chinese tokenizer."""
    if not text:
        return []
    runs = _ZH_RUN_RE.findall(text)
    if not runs:
        return []
    vocab, max_len = _load_zh_vocab(_resolve_zh_lexicons_dir(lexicons_dir))
    tokens: list[str] = []
    for run in runs:
        tokens.extend(_segment_zh_run(run, vocab, max_len))
    return tokens


def chinese_stem(word: str) -> str:
    """Chinese stemmer backed by declarative ``_ZH_STEM_RULES``."""
    return ZH_PROFILE.stem(word)


_ZH_STEM_RULES = {
    "normalize": "nfkc",
    "suffixes": [],
    "single_char_suffixes": list(_ZH_SINGLE_PARTICLES),
    "min_stem": 1,
    "min_single_char_stem": 1,
    "max_len": 0,
}

ZH_STOPWORDS = frozenset(
    """的 了 在 是 和 与 也 都 就 而 被 把 给 让 向 从 到 对 于 着 过 呢 吗 吧 啊
    很 更 最 不 没 没有 会 能 可以 要 想 有 这 那 这些 那些 这里 那里 我 你 他 她 它
    我们 你们 他们 自己 什么 怎么 为什么 哪个 因为 所以 但是 如果 虽然 然后 已经
    还 又 再 只 才 非常 一起 大家""".split()
)

_ZH_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": (
            "simple SVO sentences with 是, 有, 在, and time-before-verb order; basic connectors "
            "和, 也, 但是; common measure words (个, 杯, 本)."
        ),
        "vocabulary": (
            "HSK 1-2 everyday nouns, greetings, food, time expressions, and concrete verbs "
            "for cafes, markets, and daily routines."
        ),
        "gloss_rate": "almost every {target} phrase",
    },
    "A2": {
        "grammar": (
            "completed action 了, experiential 过, progressive 正在, comparisons with 比, "
            "and everyday clause connectors 因为...所以 and 虽然...但是."
        ),
        "vocabulary": (
            "HSK 2-3 daily verbs, resultative complements (看见, 听懂), and common two-character "
            "compounds for weather, transit, and neighborhood life."
        ),
        "gloss_rate": "most {target} phrases",
    },
    "B1": {
        "grammar": (
            "把 and 被 constructions, directional complements, topic-comment clauses, "
            "and paired connectors 不但...而且, 只要...就, 除了...以外."
        ),
        "vocabulary": (
            "HSK 3-4 discourse connectors, abstract everyday compounds, and common four-character "
            "expressions used in essays and journalism."
        ),
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": (
            "formal written register (书面语), compact serial-verb clauses, passive and causative "
            "frames, and layered concessions (尽管, 无论...都, 与其...不如)."
        ),
        "vocabulary": (
            "HSK 4-5 editorial, economic, and academic compounds, nuanced adverbs, and "
            "collocations where literal {base} translations diverge."
        ),
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": (
            "full journalistic and literary range, classical-influenced compression, and "
            "deliberate rhythmic parallelism."
        ),
        "vocabulary": (
            "HSK 5-6 idioms (成语), figurative compounds, and register-specific verbs "
            "that reward reading in context."
        ),
        "gloss_rate": "rarely, and only for true idioms",
    },
}

_ZH_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        "  Weave natural {target} phrases or clauses into {base} sentences, adding concise "
        "{base} glosses in (*...*) right after phrases whose meaning is not obvious "
        "(attach inline Pinyin with tone marks like {茶馆|cháguǎn})."
    ),
    "sentence": (
        "  Alternate whole {target} sentences with untouched {base} sentences so every "
        "sentence stays cleanly in a single language."
    ),
}

ZH_PROFILE = LanguageProfile(
    code="zh",
    name="Chinese",
    native_name="中文",
    script="cjk",
    direction="ltr",
    word_spaced=False,
    cased=False,
    proficiency_scale="HSK",
    proficiency_levels=("HSK 1", "HSK 2", "HSK 3", "HSK 4", "HSK 5", "HSK 6"),
    lemma_guidance="standard simplified Chinese dictionary headword (bare verb/noun compound without aspect particles 了/着/过)",
    focus_guidance="include at least two multi-word expressions (such as verb-object phrases, paired connectors, or common four-character idioms) rather than only single nouns.",
    cefr_guidance=_ZH_CEFR_GUIDANCE,
    weave_examples=_ZH_WEAVE_EXAMPLES,
    word_pattern=ZH_WORD_PATTERN,
    stopwords=ZH_STOPWORDS,
    function_words=ZH_STOPWORDS,
    sentence_end_pattern=r"[。！？.!?…]+[」』”\"'’)\]]*",
    sentence_punct="。！？、，；：.!?…「」『』“”\"'‘’（）()-–—",
    min_word_length=1,
    min_stem_length=1,
    min_source_length=1,
    tts_locales=("zh-CN", "zh-TW", "zh"),
    tts_rate=0.95,
    reading_aids=(
        ReadingAid(
            id="pinyin",
            label="Pinyin",
            kind="ruby",
            default_mode="adaptive",
            applies_to="both",
            modes=("adaptive", "all", "off"),
            prompt_hint="Mandarin Pinyin with tone marks for Hanzi words (e.g. {市场|shìchǎng})",
            prompt_rule=(
                "- For Mandarin Chinese Hanzi words (in either base or target text), attach inline "
                "Pinyin with tone marks using {hanzi|pinyin} syntax (e.g. {市场|shìchǎng}, {茶馆|cháguǎn}). "
                "Do not annotate Latin words."
            ),
            card_field="reading",
            card_label="Pinyin reading",
            card_placeholder="Pinyin with tone marks",
            aid_script_pattern=r"[A-Za-z\u00c0-\u024f\u1e00-\u1eff]",
            base_script_pattern=r"[\u4e00-\u9fff\u3400-\u4dbf]",
        ),
    ),
    tokenizer=chinese_tokenize,
    stemmer=None,
    stem_rules=_ZH_STEM_RULES,
    explain_headings=("意思", "语法", "注意"),
    byline_prefix="作者：",
    fallback_vocab_example="在课文中找到 **{term}** 并在上下文中阅读。",
    kokoro_default_voice="zf_xiaobei",
    kokoro_voice_prefixes=("zf_", "zm_"),
    tts_sample_sentence="你好，这是双语阅读的语音测试。",
    starter_presets=(
        {
            "id": "zh-a1-tea",
            "level": "A1",
            "title": "清晨的小茶馆",
            "summary": "A peaceful morning at a neighborhood tea shop.",
            "text": (
                "每天早上七点，街角的小茶馆就会准时开门。走进店里，淡淡的茶香和刚出笼的点心味道让人觉得很安心。\n\n"
                "我喜欢坐在靠窗的位置，慢慢喝一杯热茶，看窗外骑车上班的邻居。虽然只有二十分钟，但这一天的节奏都会变得从容起来。"
            ),
        },
        {
            "id": "zh-a2-canal",
            "level": "A2",
            "title": "傍晚河边的灯火",
            "summary": "Walking along the canal as evening lanterns light up.",
            "text": (
                "傍晚六点以后，河边的微风凉快了许多。两岸的小店陆续点亮了暖黄色的灯笼，灯光轻轻倒映在水面上。\n\n"
                "我沿着石板路慢慢散步，听见远处传来轻快的聊天声和茶杯碰撞的声音。走完这一段路，白天的忙碌仿佛也被河水带走了。"
            ),
        },
        {
            "id": "zh-b1-rail",
            "level": "B1",
            "title": "慢下来阅读的价值",
            "summary": "A short essay on the value of unhurried reading.",
            "text": (
                "信息更新得越快，人们越容易只看标题就匆匆划过。然而真正让人记住并产生思考的，往往是愿意花十来分钟静下心来读完的一段完整文字。\n\n"
                "当我们不再急着寻找结论，而是跟着作者的线索慢慢体会细节时，记忆和理解都会变得更加牢固。每天留出一点安静的阅读时间，本身就是一种很好的休息。"
            ),
        },
    ),
)
