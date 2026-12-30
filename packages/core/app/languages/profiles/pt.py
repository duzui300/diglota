"""Portuguese language profile (``pt``)."""

from __future__ import annotations

from ..morphology import (
    DEFAULT_LATIN_PLURAL_RULES,
    LexiconMorphologyRules,
    PluralRule,
    StemTailPair,
)
from ..phonetics.pt import portuguese_to_ipa
from ..phonetics.pt_notes import portuguese_pronunciation_note
from ..types import LanguageProfile, ReadingAid

PT_ACCENTS = frozenset("áàâãéêíóôõúçÁÀÂÃÉÊÍÓÔÕÚÇ")
PT_WORD_PATTERN = r"[A-Za-zÁÀÂÃÉÊÍÓÔÕÚÇáàâãéêíóôõúç]+(?:['’-][A-Za-zÁÀÂÃÉÊÍÓÔÕÚÇáàâãéêíóôõúç]+)*"

_PT_PROCLITICS = ("d'",)

_PT_CLITICS = (
    "-lhes", "-nos", "-vos", "-los", "-las", "-lhe",
    "-se", "-me", "-te", "-lo", "-la", "-os", "-as", "-o", "-a",
)

_PT_IRREGULARS: dict[str, str] = {
    "ser": "ser", "sou": "ser", "es": "ser", "somos": "ser", "sao": "ser", "era": "ser", "eram": "ser", "foi": "ser", "fui": "ser", "foram": "ser", "fomos": "ser", "seja": "ser", "sejam": "ser", "sido": "ser",
    "estar": "est", "estou": "est", "esta": "est", "estao": "est", "estava": "est", "esteve": "est", "estive": "est", "estiveram": "est", "esteja": "est",
    "ter": "ter", "tenho": "ter", "tem": "ter", "temos": "ter", "tinhamos": "ter", "tinha": "ter", "tinham": "ter", "teve": "ter", "tive": "ter", "tiveram": "ter", "tenha": "ter", "tido": "ter",
    "fazer": "faz", "faco": "faz", "faz": "faz", "fazem": "faz", "fez": "faz", "fiz": "faz", "fizeram": "faz", "feito": "faz", "feita": "faz", "fara": "faz",
    "ir": "ir", "vou": "ir", "vai": "ir", "vamos": "ir", "vao": "ir", "ia": "ir", "iam": "ir",
    "vir": "vir", "venho": "vir", "vem": "vir", "vimos": "vir", "veio": "vir", "vieram": "vir", "vindo": "vir",
    "dizer": "diz", "digo": "diz", "diz": "diz", "dizem": "diz", "disse": "diz", "disseram": "diz", "dito": "diz", "dita": "diz",
    "poder": "pod", "posso": "pod", "pode": "pod", "podem": "pod", "podeu": "pod", "pude": "pod", "puderam": "pod", "possa": "pod",
    "querer": "quer", "quero": "quer", "quer": "quer", "querem": "quer", "quis": "quer", "quiseram": "quer", "queira": "quer",
    "saber": "sab", "sei": "sab", "sabe": "sab", "sabem": "sab", "soube": "sab", "souberam": "sab", "saiba": "sab",
    "ver": "ver", "vejo": "ver", "ve": "ver", "veem": "ver", "viu": "ver", "viram": "ver", "visto": "ver", "vista": "ver",
    "dar": "dar", "dou": "dar", "da": "dar", "dao": "dar", "deu": "dar", "deram": "dar", "dado": "dar", "dada": "dar",
    "por": "por", "ponho": "por", "poe": "por", "poem": "por", "pus": "por", "pos": "por", "puseram": "por", "posto": "por", "posta": "por",
    "trazer": "traz", "trago": "traz", "traz": "traz", "trouxe": "traz", "trouxeram": "traz",
    "escrever": "escrev", "escrito": "escrev", "escrita": "escrev",
    "abrir": "abr", "aberto": "abr", "aberta": "abr",
    "cobrir": "cobr", "coberto": "cobr", "coberta": "cobr",
    "paes": "pao", "caes": "cao",
}

_PT_SUFFIXES = (
    "ariamos", "eriamos", "iriamos", "avamos", "iamos", "ariam", "eriam", "iriam",
    "arias", "erias", "irias", "aremos", "eremos", "iremos", "assem", "essem", "issem",
    "aria", "eria", "iria", "aram", "eram", "iram", "avao", "avam", "ando", "endo", "indo",
    "amos", "emos", "imos", "aste", "este", "iste", "ados", "adas", "idos", "idas",
    "ava", "iam", "ias", "ado", "ada", "ido", "ida", "ara", "era", "ira",
    "oes", "aes", "aos", "ais", "eis", "ois", "uis",
    "ao", "al", "el", "il", "ol", "ul", "is", "ei",
    "ar", "er", "ir", "es", "os", "as", "am", "em", "o", "a", "e", "s",
)

_PT_STEM_RULES = {
    "normalize": "fold",
    "preserve_words": ["onde"],
    "strip_proclitics": list(_PT_PROCLITICS),
    "pre_suffixes": list(_PT_CLITICS),
    "pre_suffix_min_len": 4,
    "irregulars": dict(_PT_IRREGULARS),
    "suffixes": list(_PT_SUFFIXES),
    "post_suffix_replacements": [["qu", "c"], ["gu", "g"]],
    "min_stem": 3,
    "max_len": 6,
}


def portuguese_stem(word: str) -> str:
    """Portuguese inflectional stemmer backed by declarative ``_PT_STEM_RULES``."""
    return PT_PROFILE.stem(word)


_PT_CORE_STOP = frozenset(
    """o a os as um uma uns umas de do da dos das em no na nos nas por pelo pela
    pelos pelas para com sem sobre entre até ate desde a ao aos à às e ou mas
    porém porem que quem qual quais cujo cuja onde quando como porque pois se
    não nao sim já ja mais menos muito pouco bem mal eu tu você voce ele ela nós
    nos vós vos eles elas me te se lhe lhes nos vos meu minha meus minhas teu
    tua seu sua seus suas nosso nossa nossos nossas este esta isto estes estas
    esse essa isso esses essas aquele aquela aquilo aqueles aquelas""".split()
)

_PT_FUNCTION_WORDS = _PT_CORE_STOP | frozenset(
    """ser sou é somos são era eram foi fui foram estar estou está estão estava
    ter tenho tem temos tinham teve fazer faz fazem fez ir vou vai vamos vão vir
    vem poder pode podem querer quer saber sabe dizer diz ver dar também tambem
    ainda sempre nunca agora antes depois logo aqui ali lá la assim tão tao todo
    toda todos todas outro outra outros outras mesmo mesma cada algum alguma
    nenhum nenhuma nada ninguém ninguem algo alguém alguem só so apenas porém
    todavia embora enquanto portanto então entao quase talvez""".split()
)

_PT_DERIVED_SUFFIX_FAMILIES: tuple[tuple[str, ...], ...] = (
    ("mente",),
    ("idade", "idades"),
    ("dade", "dades"),
    ("cao", "coes"),
    ("sao", "soes"),
    ("mento", "mentos"),
    ("oso", "osa", "osos", "osas"),
    ("ivo", "iva", "ivos", "ivas"),
    ("avel", "aveis"),
    ("ivel", "iveis"),
    ("ancia", "ancias"),
    ("encia", "encias"),
    ("eza", "ezas"),
    ("ura", "uras", "uro", "uros"),
    ("ismo", "ismos"),
    ("ista", "istas"),
    ("issimo", "issima", "issimos", "issimas"),
    ("inho", "inha", "inhos", "inhas"),
    ("ador", "adora", "adores", "adoras"),
    ("edor", "edora", "edores", "edoras"),
    ("ante", "antes"),
    ("ente", "entes"),
    ("aria", "arias"),
)

PT_HMM_WORDS = _PT_FUNCTION_WORDS | frozenset(
    """
    cidade rua casa casas janela porta mesa cadeira livro livros tempo ano anos
    dia dias noite semana mês mes manhã manha tarde primavera verão verao outono
    inverno água agua café cafe pão pao mercado estação estacao trem ponte praça
    praca jardim árvore arvore trabalho escola universidade língua lingua idioma
    palavra palavras texto história historia cultura arte música musica mundo
    pessoa pessoas gente família familia amigo amigos criança crianca vida mente
    pensamento ideia ideias pergunta resposta forma maneira modo parte coisa
    coisas caso exemplo mudança mudanca processo sistema modelo dados informação
    informacao tecnologia máquina maquina ferramenta desenvolvimento futuro
    passado presente realidade verdade sentido significado valor força forca
    razão razao efeito causa resultado problema solução solucao tema ponto lugar
    grupo sociedade nome número numero novo nova velho velha grande pequeno
    melhor pior primeiro último ultimo próprio proprio possível possivel
    impossível impossivel importante diferente geral comum simples complexo
    difícil dificil fácil facil claro escuro entender compreender aprender
    ensinar mostrar falar escrever ler pensar acreditar criar produzir mudar
    seguir conseguir parecer ficar
    """.split()
)

PT_HMM_SUFFIXES = (
    "ção", "ções", "dade", "dades", "mente", "íssimo", "íssima", "avam", "iam", "nho", "nha", "lh",
)

_PT_CEFR_GUIDANCE: dict[str, dict[str, str]] = {
    "A1": {
        "grammar": "present indicative, ser vs estar, contracted prepositions (no, na, do, da, ao), basic connectors.",
        "vocabulary": "everyday nouns, greetings, food, family, places, and core verbs (ser, estar, ter, fazer, ir).",
        "gloss_rate": "almost every {target} phrase",
    },
    "A2": {
        "grammar": "pretérito perfeito and imperfeito, ir + infinitive future, possessive pronouns, reflexives.",
        "vocabulary": "daily activities, travel, work, weather, and common expressions.",
        "gloss_rate": "most {target} phrases",
    },
    "B1": {
        "grammar": "present and imperfect subjunctive, personal infinitive, object pronouns, conditional.",
        "vocabulary": "discourse connectors (embora, portanto, enquanto), abstract nouns, and phrasal verbs.",
        "gloss_rate": "about a third of them",
    },
    "B2": {
        "grammar": "future subjunctive (quando for, se puder), passive voice, complex relative clauses.",
        "vocabulary": "journalistic, cultural, and academic vocabulary; idiomatic collocations.",
        "gloss_rate": "only where the meaning is not obvious",
    },
    "C1": {
        "grammar": "full literary and formal register, compound subjunctives, nuanced aspectual distinctions.",
        "vocabulary": "idiomatic, technical, and figurative expressions.",
        "gloss_rate": "rarely, and only for true idioms",
    },
}

_PT_WEAVE_EXAMPLES: dict[str, str] = {
    "chunk": (
        "  Weave natural {target} phrases or clauses into {base} sentences, adding concise "
        "{base} glosses in (*...*) right after phrases whose meaning is not obvious "
        "(e.g. **dar-se conta** or **no entanto**)."
    ),
    "sentence": (
        "  Alternate whole {target} sentences with untouched {base} sentences so every "
        "sentence stays cleanly in a single language."
    ),
}

PT_PROFILE = LanguageProfile(
    code="pt",
    name="Portuguese",
    native_name="Português",
    script="latin",
    direction="ltr",
    word_spaced=True,
    cased=True,
    proficiency_scale="CEFR",
    cefr_guidance=_PT_CEFR_GUIDANCE,
    weave_examples=_PT_WEAVE_EXAMPLES,
    word_pattern=PT_WORD_PATTERN,
    accent_chars=PT_ACCENTS,
    stopwords=_PT_FUNCTION_WORDS,
    function_words=_PT_FUNCTION_WORDS,
    derived_suffix_families=_PT_DERIVED_SUFFIX_FAMILIES,
    hmm_words=PT_HMM_WORDS,
    hmm_suffixes=PT_HMM_SUFFIXES,
    sentence_punct=".!?…\"'“‘«»-–—(",
    abbreviations=("Sr", "Sra", "Dr", "Dra", "Prof", "etc", "p. ex", "aprox", "núm", "pág"),
    tts_locales=("pt-BR", "pt-PT", "pt"),
    tts_rate=0.94,
    reading_aids=(
        ReadingAid(
            id="ipa",
            label="IPA",
            kind="phonetic",
            default_mode="off",
            applies_to="target",
            modes=("off", "on"),
            prompt_hint="Portuguese broad IPA in slashes; mark stressed syllable, nasal vowels (ã/õ/ão), and lh/nh/rr",
            card_field="ipa",
            card_label="IPA",
            card_placeholder="/.../",
        ),
    ),
    stemmer=None,
    stem_rules=_PT_STEM_RULES,
    lexicon_rules=LexiconMorphologyRules(
        plural_rules=(
            *DEFAULT_LATIN_PLURAL_RULES,
            PluralRule(suffix="oes", replacement="ao"),
            PluralRule(suffix="aes", replacement="ao"),
            PluralRule(suffix="is", replacement="l"),
        ),
        non_verb_single_char_tails="",
        non_verb_tail_pairs=(
            StemTailPair(head_tail="l", form_tail="is", prefix_match=False),
            StemTailPair(head_tail="ao", form_tail="oes", prefix_match=False),
            StemTailPair(head_tail="ao", form_tail="aes", prefix_match=False),
            StemTailPair(head_tail="o", form_tail="a", prefix_match=True),
            StemTailPair(head_tail="o", form_tail="os", prefix_match=False),
            StemTailPair(head_tail="a", form_tail="o", prefix_match=True),
            StemTailPair(head_tail="a", form_tail="as", prefix_match=False),
            StemTailPair(head_tail="e", form_tail="es", prefix_match=False),
            StemTailPair(head_tail="z", form_tail="c", prefix_match=True),
            StemTailPair(head_tail="f", form_tail="v", prefix_match=True),
        ),
    ),
    explain_headings=("Significado", "Gramática", "Atenção"),
    byline_prefix="Por ",
    fallback_vocab_example="Procure **{term}** na lição e leia no contexto.",
    kokoro_default_voice="pf_dora",
    kokoro_voice_prefixes=("pf_", "pm_"),
    tts_sample_sentence="Olá, esta é uma amostra de voz para a sua leitura bilíngue.",
    detect_strong_words=frozenset({
        "os", "as", "dos", "das", "uma", "uns", "umas", "não", "mais", "mas",
        "foi", "foram", "são", "está", "estão", "também", "até", "sem", "muito",
        "muita", "muitos", "muitas", "pode", "podem", "tem", "têm", "tinha",
        "fazer", "feito", "embora", "enquanto", "depois", "anos", "isso", "isto",
        "tudo", "outro", "outros", "outra", "outras", "pelo", "pela", "pelos",
        "pelas", "num", "numa", "aos", "às", "ao", "à", "nos", "nas", "do", "da",
        "em", "um", "você", "eles", "elas", "seu", "sua", "seus", "suas", "já",
        "ainda", "só", "bem", "essa", "esse", "essas", "esses", "esta", "este",
    }),
    detect_common_words=frozenset({
        "de", "a", "o", "e", "ou", "que", "em", "no", "na", "para", "com", "por",
        "como", "se", "sobre", "entre", "quando", "onde", "desde", "antes", "porque",
        "todo", "todos", "toda", "todas", "ser", "era", "é",
    }),
    detect_diacritic_weights={
        "ã": 2.4, "õ": 2.4, "ç": 0.7, "ê": 0.5, "ô": 0.5, "á": 0.25, "é": 0.25,
        "í": 0.25, "ó": 0.25, "ú": 0.25, "à": 0.35,
    },
    ipa_transcriber=portuguese_to_ipa,
    pronunciation_noter=portuguese_pronunciation_note,
    starter_presets=(
        {
            "id": "pt-a1-padaria",
            "level": "A1",
            "title": "Pão quente na padaria da esquina",
            "summary": "A simple morning visit to the corner bakery in Portuguese.",
            "text": (
                "Todas as manhãs caminho pela rua tranquila até à pequena padaria da esquina antes de o bairro acordar. "
                "A porta abre às sete e o cheiro a pão quente espalha-se logo pelo passeio.\n\n"
                "Peço um café e dois pães frescos, cumprimento o padeiro e sento-me alguns minutos perto da janela. "
                "É um hábito simples que traz calma ao início do dia."
            ),
        },
        {
            "id": "pt-a2-eletrico",
            "level": "A2",
            "title": "O elétrico da tarde sob a chuva",
            "summary": "Riding the tram home through a rainy neighborhood.",
            "text": (
                "Quando a chuva começou a cair ao fim da tarde, a paragem encheu-se depressa de guarda-chuvas escuros. "
                "Entrei no elétrico antigo e encontrei um lugar livre junto à janela embaciada.\n\n"
                "Lá fora, as luzes das lojas brilhavam nas pedras molhadas da calçada. "
                "Enquanto o elétrico subia devagar a colina, o som constante dos carris ajudou-me a deixar o cansaço para trás."
            ),
        },
        {
            "id": "pt-b1-mercado",
            "level": "B1",
            "title": "Porque os mercados locais continuam essenciais",
            "summary": "A short essay on why local neighborhood markets endure.",
            "text": (
                "Mesmo numa época em que é possível encomendar quase tudo através do telemóvel, os mercados de bairro mantêm um valor que vai além da conveniência. "
                "Quem visita as bancas procura produtos frescos da estação, mas encontra também conversas breves e recomendações de confiança.\n\n"
                "Os vendedores conhecem os gostos habituais dos vizinhos e partilham receitas simples para cada ingrediente. "
                "Esse contacto diário transforma uma compra rotineira num ponto de encontro vivo da cidade."
            ),
        },
    ),
)
