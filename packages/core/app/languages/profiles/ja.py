"""Japanese language profile (``ja``)."""

from __future__ import annotations

import functools
import os
import re
import sqlite3
import sys
from pathlib import Path

from ..morphology import LexiconMorphologyRules
from ..types import LanguageProfile, ReadingAid

# Kanji stem + okurigana (breaking at standalone particles so nouns and particles
# stay separate, while keeping で attached inside voiced te-forms, progressive
# forms, and copula forms), Katakana runs, and full Hiragana runs (segmented via
# dictionary-guided bidirectional maximum matching in ``japanese_tokenize``).
_JA_PARTICLE_BREAK = r"はをにへのもやとが"
JA_WORD_PATTERN = (
    rf"[\u4e00-\u9fff\u3400-\u4dbf\u3005]+"
    rf"(?:[んい]で|で(?=す|した|い(?:る|て|た|ます|ました))|(?![{_JA_PARTICLE_BREAK}で])[\u3040-\u309f]){{0,8}}"
    r"|[\u30a0-\u30ff\u30fc]+"
    r"|[\u3040-\u309f\u30fc]+"
)
_JA_TOKEN_RE = re.compile(JA_WORD_PATTERN)
_JA_HIRA_RUN_RE = re.compile(r"^[\u3040-\u309f\u30fc]+$")

# Compact built-in core Japanese hiragana vocabulary so tokenization works cleanly
# even when bundled SQLite lexicons are absent in isolated test environments.
_JA_CORE_WORDS: frozenset[str] = frozenset(
    """おはようございます おはよう こんにちは こんばんは さようなら ありがとう
    ありがとうございます すみません ごめんなさい ください いただきます ごちそうさま
    おねがいします いらっしゃいませ おいしい まずい たのしい うれしい かなしい
    さびしい すばらしい めずらしい やさしい あたたかい すずしい つめたい あぶない
    きたない うるさい いそがしい むずかしい おもしろい つよい よわい おおきい
    ちいさい あたらしい ふるい ながい みじかい たかい ひくい ひろい せまい おもい
    かるい はやい おそい ちかい とおい あかるい くらい きれい しずか にぎやか
    げんき だいじょうぶ たいへん たいせつ べんり ふべん ゆうめい しんせつ まじめ
    ていねい かんたん ふくざつ ひつよう じゅうよう あんぜん きけん しあわせ ざんねん
    ほんとう かわいい かっこいい ゆっくり たくさん とても あまり ぜんぜん すこし
    ちょっと もうすぐ さっき いつも ときどき たまに めったに けっして かならず
    たぶん きっと もしかして ようやく やっと ついに すでに まだ もう また すぐ
    いま きょう あした きのう まいにち まいあさ まいばん ここ そこ あそこ どこ
    これ それ あれ どれ この その あの どの こちら そちら あちら どちら わたし
    あなた かれ かのじょ わたしたち みんな だれ なに なん いつ なぜ どう どうして
    どうやって どんな どのくらい いくつ いくら こと もの ところ とき ため よう
    ほう わけ はず つもり まま あいだ うち あと まえ うえ した なか そと となり
    ちかく むこう そば まわり かわり おかげ せい ばかり だけ ほど くらい ぐらい
    など なんか なんて ながら けれど けれども けど のに ので から まで より
    そして しかし でも だから それで それでは それから それでも そのため ところで
    ところが たとえば もちろん やっぱり やはり だいたい ちょうど まっすぐ どんどん
    はっきり しっかり びっくり すっかり のんびり にっこり うっかり さっぱり そろそろ
    いろいろ さまざま さまざまな わざわざ だんだん ますます いよいよ それぞれ もっとも
    について にとって によって による によると によれば として において においても
    にもかかわらず にとどまらない にほかならない というわけではない といった のうちに
    できる できた できます できない ある あった あります ない なかった いる いた
    います する した します しない なる なった なります ならない である です でした
    だった だろう でしょう ではない ではなく ます ました ません ませんでした ている
    ていた ています ていました くれる くれた くれます あげる あげた あげます もらう
    もらった もらいます ことができる""".split()
)


_JA_LEXICONS_DIR: str | None = None


def set_ja_lexicons_dir(lexicons_dir: str | Path | None) -> None:
    """Register the Japanese lexicon directory configured by the runtime."""
    global _JA_LEXICONS_DIR
    if lexicons_dir is None:
        _JA_LEXICONS_DIR = None
        return
    normalized = str(lexicons_dir).strip()
    _JA_LEXICONS_DIR = normalized or None


def _resolve_ja_lexicons_dir(lexicons_dir: str | Path | None = None) -> str:
    env_dir = os.environ.get("DIGLOT_LEXICONS", "").strip()
    if env_dir:
        return env_dir
    if lexicons_dir is not None:
        explicit = str(lexicons_dir).strip()
        if explicit:
            return explicit
    if _JA_LEXICONS_DIR:
        return _JA_LEXICONS_DIR
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return str(Path(meipass) / "lexicons")
    return str(Path(__file__).resolve().parents[5] / "lexicons")


@functools.lru_cache(maxsize=8)
def _load_ja_vocab(lexicons_dir: str) -> tuple[frozenset[str], int]:
    words: set[str] = set(_JA_CORE_WORDS)
    base = Path(lexicons_dir)
    if base.is_dir():
        def _add_rows(rows: list[tuple[str | None, str | None]]) -> None:
            for term, lemma in rows:
                for cand in (term, lemma):
                    if cand and len(cand) >= 2 and not cand.startswith("を") and _JA_HIRA_RUN_RE.match(cand):
                        words.add(cand)

        pivot_path = base / "pivot.db"
        if pivot_path.is_file():
            try:
                with sqlite3.connect(f"file:{pivot_path}?mode=ro", uri=True) as conn:
                    _add_rows(conn.execute("SELECT term, lemma FROM terms_ja").fetchall())
                    _add_rows(
                        conn.execute(
                            "SELECT term, lemma FROM pair_overrides WHERE pair_id LIKE '%-ja'"
                        ).fetchall()
                    )
            except sqlite3.Error:
                pass
        for db_path in sorted(base.glob("*-ja.db")):
            try:
                with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
                    _add_rows(conn.execute("SELECT term, lemma FROM entries").fetchall())
            except sqlite3.Error:
                pass
    vocab = frozenset(words)
    return vocab, max((len(w) for w in vocab), default=1)


def _ja_fmm_segment(run: str, vocab: frozenset[str], max_len: int) -> list[str]:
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


def _ja_bmm_segment(run: str, vocab: frozenset[str], max_len: int) -> list[str]:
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


def _segment_ja_hiragana_run(run: str, vocab: frozenset[str], max_len: int) -> list[str]:
    if len(run) <= 1 or run in vocab:
        return [run]
    fwd = _ja_fmm_segment(run, vocab, max_len)
    bwd = _ja_bmm_segment(run, vocab, max_len)
    if fwd == bwd:
        return fwd
    if len(fwd) != len(bwd):
        return fwd if len(fwd) < len(bwd) else bwd
    fwd_singles = sum(1 for tok in fwd if len(tok) == 1)
    bwd_singles = sum(1 for tok in bwd if len(tok) == 1)
    if fwd_singles != bwd_singles:
        return fwd if fwd_singles < bwd_singles else bwd
    return bwd

# Ordered longest-first so compound auxiliary endings strip before shorter suffixes.
_JA_CONJUGATION_SUFFIXES = (
    "ませんでした", "していました", "くありません", "んでいました", "いでいました",
    "っていました", "いていました", "ていました", "でいました", "なかったら",
    "しています", "くなかった", "んでいます", "いでいます", "っています",
    "いています", "ています", "でいます", "なかった", "んでいる",
    "んでいて", "んでいた", "いでいる", "いでいて", "いでいた",
    "っている", "っていて", "っていた", "いている", "いていて",
    "いていた", "している", "していた", "されます", "されない",
    "ました", "ません", "ている", "でいる", "ていた",
    "でいた", "ていて", "でいて", "だった", "でした",
    "ければ", "かった", "られる", "させる", "られた",
    "させた", "される", "された", "されて", "しない",
    "します", "くない", "ます", "ない", "なく",
    "たい", "たく", "った", "って", "いた",
    "いて", "いだ", "いで", "んだ", "んで",
    "した", "して", "する", "せず", "せば",
    "くて", "れる", "れた", "せる", "せた",
    "だっ", "です",
)

_JA_SHORT_ENDINGS = (
    "だ", "た", "て", "る", "く", "ぐ", "す", "つ", "ぬ", "ぶ", "む", "う", "い",
)

# Godan i-row (ren'youkei) and a-row (mizenkei) kana stripped when a kanji stem remains.
_JA_GODAN_I_ROW = "いきぎしちりびみに"
_JA_GODAN_A_ROW = "わかがさたらばまな"

# Suffixes that strip a preceding i-row kana when a kanji stem remains
# (polite/desiderative auxiliaries and i-row Ichidan alignment).
_JA_GODAN_I_SUFFIXES = (
    "ませんでした", "ていました", "ています", "なかったら", "なかった",
    "ました", "ません", "ている", "ていた", "ていて",
    "られる", "られた", "させる", "させた", "ます",
    "ない", "なく", "たい", "たく", "る", "た", "て",
)

# Suffixes that strip a preceding a-row kana when a kanji stem remains.
_JA_GODAN_A_SUFFIXES = (
    "なかったら", "なかった", "ない", "なく", "れる", "れた", "せる", "せた",
)

# Passive/causative suffixes that only strip when preceded by an a-row kana
# (so Ichidan verbs like 忘れる/見せる fall through to る/た -> 忘れ/見せ).
_JA_GODAN_A_REQUIRED_SUFFIXES = ("れる", "れた", "せる", "せた")


def japanese_tokenize(text: str, lexicons_dir: str | Path | None = None) -> list[str]:
    """Dependency-free dictionary-guided Japanese tokenizer for unspaced prose."""
    if not text:
        return []
    runs = _JA_TOKEN_RE.findall(text)
    if not runs:
        return []
    vocab: frozenset[str] | None = None
    max_len = 1
    tokens: list[str] = []
    for run in runs:
        if len(run) > 1 and _JA_HIRA_RUN_RE.match(run):
            if vocab is None:
                vocab, max_len = _load_ja_vocab(_resolve_ja_lexicons_dir(lexicons_dir))
            tokens.extend(_segment_ja_hiragana_run(run, vocab, max_len))
        else:
            tokens.append(run)
    return tokens


def japanese_stem(word: str) -> str:
    """Japanese de-conjugation stemmer backed by declarative ``_JA_STEM_RULES``."""
    return JA_PROFILE.stem(word)


_JA_STEM_RULES = {
    "normalize": "nfkc",
    "token_pattern": JA_WORD_PATTERN,
    "suffixes": list(_JA_CONJUGATION_SUFFIXES) + list(_JA_SHORT_ENDINGS),
    "godan_i_row": _JA_GODAN_I_ROW,
    "godan_a_row": _JA_GODAN_A_ROW,
    "godan_i_suffixes": list(_JA_GODAN_I_SUFFIXES),
    "godan_a_suffixes": list(_JA_GODAN_A_SUFFIXES),
    "godan_a_required_suffixes": list(_JA_GODAN_A_REQUIRED_SUFFIXES),
    "min_stem": 1,
    "min_word_len_for_suffix": 2,
    "max_len": 0,
}

JA_STOPWORDS = frozenset(
    """の に は を た が で て と し れ さ ある いる も する から な こと として
    い や れる など なっ ない この ため その あっ よう また もの という あり まで
    られ なる へ か だ これ によって により おり より による ず なり られる において
    ば なかっ なく しかし について せ だっ その後 できる それ う ので なお のみ でき
    き つ における および いう さらに でも ら たり その他 に関する たち ます です でした
    ました ながら けど けれど だけ ほど ばかり そこ ここ""".split()
)

_JA_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": (
            "polite present tense (-ます / です) and core particles (は, が, を, に, で, の); "
            "short everyday clauses connected with そして and でも."
        ),
        "vocabulary": (
            "high-frequency everyday nouns, greetings, time expressions, and concrete verbs "
            "for food, travel, neighborhoods, and daily routines."
        ),
        "gloss_rate": "almost every {target} phrase",
    },
    "A2": {
        "grammar": (
            "past tense (-ました / -た), te-form chaining (-て), ongoing states (-ている), "
            "and everyday connectives (-から, -けど, -たい)."
        ),
        "vocabulary": (
            "common daily verbs, i- and na-adjectives, and frequent compounds "
            "for weather, transit, home, and conversation."
        ),
        "gloss_rate": "most {target} phrases",
    },
    "B1": {
        "grammar": (
            "plain style (-だ / -る), noun-modifying clauses, conditionals (-と, -たら), "
            "and expressing reason or contrast (-ので, -のに, -ことができる)."
        ),
        "vocabulary": (
            "discourse connectors, abstract everyday nouns, and idiomatic expressions "
            "for essays, culture, and short fiction."
        ),
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": (
            "formal written register, passive and causative verbs, nuanced clause endings "
            "(-ながら, -にもかかわらず, -わけではない), and layered subordination."
        ),
        "vocabulary": (
            "editorial, cultural, and academic vocabulary, nuanced adverbs, and "
            "collocations where literal {base} translations diverge."
        ),
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": (
            "full literary and journalistic range, subtle register shifts, and "
            "concise classical-influenced clause compression."
        ),
        "vocabulary": (
            "four-character idioms, figurative expressions, and register-specific "
            "native {target} verbs and mimetics."
        ),
        "gloss_rate": "rarely, and only for true idioms",
    },
}

_JA_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        "  Weave natural {target} phrases or clauses into {base} sentences, adding concise "
        "{base} glosses in (*...*) right after phrases whose meaning is not obvious "
        '(attach inline hiragana furigana on kanji compounds like {市場|いちば}).'
    ),
    "sentence": (
        "  Alternate whole {target} sentences with untouched {base} sentences so every "
        "sentence stays cleanly in a single language."
    ),
}

JA_PROFILE = LanguageProfile(
    code="ja",
    name="Japanese",
    native_name="日本語",
    script="kana",
    direction="ltr",
    word_spaced=False,
    cased=False,
    proficiency_scale="JLPT",
    proficiency_levels=("N5", "N4", "N3", "N2", "N1"),
    lemma_guidance="dictionary form (plain non-past form for verbs and adjectives, bare stem for nouns)",
    focus_guidance="include at least two multi-word expressions (such as compound verbs, particle-verb collocations, or set phrases) rather than only single nouns.",
    code_aliases=("jp",),
    cefr_guidance=_JA_CEFR_GUIDANCE,
    weave_examples=_JA_WEAVE_EXAMPLES,
    word_pattern=JA_WORD_PATTERN,
    stopwords=JA_STOPWORDS,
    function_words=JA_STOPWORDS,
    sentence_end_pattern=r"[。！？.!?…]+[」』\"”'’)\]]*",
    sentence_punct="。！？、.!?…「」『』\"'“‘（）()-–—",
    min_word_length=1,
    min_stem_length=1,
    min_source_length=1,
    tts_locales=("ja-JP", "ja"),
    tts_rate=0.95,
    reading_aids=(
        ReadingAid(
            id="furigana",
            label="Furigana",
            kind="ruby",
            default_mode="adaptive",
            applies_to="both",
            modes=("adaptive", "all", "off"),
            prompt_hint="hiragana reading for kanji words (e.g. {市場|いちば})",
            prompt_rule=(
                "- For Japanese kanji words (in either base or target text), attach inline hiragana "
                "furigana using {kanji|kana} syntax (e.g. {市場|いちば}, {商店街|しょうてんがい}). "
                "Do not annotate pure kana or Latin words."
            ),
            card_field="reading",
            card_label="Reading (furigana)",
            card_placeholder="Reading (hiragana, pinyin…)",
            hydrate_script_pattern=r"[\u4e00-\u9fff\u3400-\u4dbf\u3005]",
            split_trailing_okurigana=True,
            aid_script_pattern=r"[\u3040-\u309f\u30a0-\u30ff]",
        ),
    ),
    tokenizer=japanese_tokenize,
    stemmer=None,
    stem_rules=_JA_STEM_RULES,
    lexicon_rules=LexiconMorphologyRules(
        verbal_pos=("verb", "adj"),
        strict_non_verb_stem=True,
    ),
    explain_headings=("意味", "文法", "注意点"),
    byline_prefix="著者: ",
    fallback_vocab_example="レッスン内で **{term}** を探して文脈の中で読んでみましょう。",
    kokoro_default_voice="jf_alpha",
    kokoro_voice_prefixes=("jf_", "jm_"),
    tts_sample_sentence="こんにちは、これはバイリンガル読書の音声テストです。",
    starter_presets=(
        {
            "id": "ja-a1-bakery",
            "level": "A1",
            "title": "朝のパン屋さん",
            "summary": "A gentle morning visit to a local bakery.",
            "text": (
                "毎朝七時ごろ、家の近くの小さなパン屋さんが開きます。ドアを開けると、焼きたてのパンのあたたかい香りが広がります。\n\n"
                "わたしはいつも食パンとあんぱんを一つずつ買います。店の人は笑顔で「おはようございます」と言ってくれて、一日の始まりが少し楽しくなります。"
            ),
        },
        {
            "id": "ja-a2-station",
            "level": "A2",
            "title": "雨の夕方の駅で",
            "summary": "Waiting for a train on a rainy evening.",
            "text": (
                "夕方になって急に雨が降り出し、駅のホームには傘を持った人がたくさん集まりました。電光掲示板を見ると、次の電車は三分遅れているようです。\n\n"
                "濡れた線路に駅の明かりが映って、いつもより静かな景色に見えました。温かいお茶を飲みながら待っていると、遠くから電車の光がゆっくり近づいてきました。"
            ),
        },
        {
            "id": "ja-b1-bookshop",
            "level": "B1",
            "title": "小さな本屋が街に残すもの",
            "summary": "A short essay on neighborhood bookshops.",
            "text": (
                "インターネットで何でもすぐに注文できる時代になっても、街角の小さな本屋には独特の役割があります。"
                "目的の一冊を探すだけでなく、棚を眺めるうちに思いがけないテーマと出会えるからです。\n\n"
                "店主が季節に合わせて並べた本や手書きの短い紹介文は、その街の関心を静かに映し出します。ページをめくる数分間が、日常の視野を少し広げてくれます。"
            ),
        },
    ),
)
