"""Canonical concept-ID pivot graph, English synonym clusters, and POS-aware reading aids.

Aligns equivalent entries across the six core ``en-*`` seed tables so pivoted
lexicon synthesis matches on canonical ``(concept_id, pos)`` rather than fragile
exact English gloss strings.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from lexicon_seed_new_langs import NEW_LANG_BACKBONE_BY_KEY

# (pos, canonical_en, *synonyms) — strictly scoped by canonical POS tag.
EN_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    # Nouns
    ("noun", "square", "plaza"),
    ("noun", "shadow", "shade"),
    ("noun", "rest", "break", "pause"),
    ("noun", "road", "path", "route", "trail", "lane", "avenue"),
    ("noun", "ground", "earth", "soil", "land"),
    ("noun", "shape", "form"),
    ("noun", "strength", "power", "force"),
    ("noun", "smell", "scent", "aroma", "odor", "fragrance"),
    ("noun", "taste", "flavor", "flavour"),
    ("noun", "boat", "ship", "vessel"),
    ("noun", "shop", "store", "boutique"),
    ("noun", "forest", "woods", "woodland"),
    ("noun", "autumn", "fall"),
    ("noun", "picture", "image", "painting", "drawing"),
    ("noun", "movie", "film", "cinema"),
    ("noun", "house", "home", "residence", "housing"),
    ("noun", "center", "centre", "middle"),
    ("noun", "coast", "shore", "beach", "seaside"),
    ("noun", "city", "town"),
    ("noun", "country", "nation"),
    ("noun", "sea", "ocean"),
    ("noun", "meal", "food", "dish"),
    ("noun", "drink", "beverage"),
    ("noun", "photo", "photograph"),
    ("noun", "phone", "telephone"),
    ("noun", "bag", "suitcase", "luggage"),
    ("noun", "child", "kid"),
    ("noun", "work", "job", "labor", "labour", "task"),
    ("noun", "trip", "journey", "travel", "voyage"),
    ("noun", "way", "manner", "method"),
    ("noun", "answer", "response", "reply"),
    ("noun", "result", "outcome"),
    ("noun", "place", "site", "spot", "location"),
    ("noun", "beginning", "start"),
    ("noun", "end", "finish", "final"),
    ("noun", "cafe", "coffeehouse", "coffee shop"),
    ("noun", "bookstore", "bookshop"),
    ("noun", "seat", "chair"),
    ("noun", "opinion", "view", "viewpoint"),
    ("noun", "money", "cash"),
    ("noun", "price", "cost"),
    ("noun", "wind", "breeze"),
    ("noun", "mist", "fog"),
    ("noun", "evening", "dusk"),
    ("noun", "morning", "dawn"),
    ("noun", "building", "structure"),
    ("noun", "gift", "present"),
    ("noun", "mistake", "error"),
    ("noun", "goal", "aim", "purpose", "objective"),
    ("noun", "habit", "custom", "routine"),
    ("noun", "neighborhood", "neighbourhood", "district", "quarter"),
    ("noun", "sidewalk", "pavement", "footpath", "walkway"),
    ("noun", "harbor", "harbour", "port"),
    ("noun", "roof", "ceiling"),
    ("noun", "sign", "signal"),
    ("noun", "speech", "talk"),
    # Verbs
    ("verb", "begin", "start", "commence"),
    ("verb", "end", "finish", "conclude"),
    ("verb", "speak", "talk"),
    ("verb", "look", "watch", "gaze"),
    ("verb", "see", "view"),
    ("verb", "search", "look for", "seek"),
    ("verb", "stay", "remain"),
    ("verb", "live", "dwell", "reside"),
    ("verb", "carry", "bring", "bear"),
    ("verb", "keep", "maintain", "preserve", "retain"),
    ("verb", "choose", "select", "pick"),
    ("verb", "find", "discover", "locate"),
    ("verb", "buy", "purchase"),
    ("verb", "answer", "reply", "respond"),
    ("verb", "help", "assist", "aid"),
    ("verb", "remember", "recall"),
    ("verb", "learn", "study"),
    ("verb", "understand", "comprehend", "grasp"),
    ("verb", "make", "create", "produce"),
    ("verb", "use", "utilize", "employ"),
    ("verb", "change", "alter", "modify", "transform"),
    ("verb", "increase", "grow", "rise", "expand"),
    ("verb", "decrease", "reduce", "lower", "drop"),
    ("verb", "show", "display", "indicate", "demonstrate"),
    ("verb", "leave", "depart", "go out", "exit"),
    ("verb", "arrive", "reach"),
    ("verb", "return", "go back", "come back"),
    ("verb", "need", "require"),
    ("verb", "want", "wish", "desire"),
    ("verb", "seem", "appear"),
    ("verb", "hold", "grasp", "grip"),
    ("verb", "follow", "continue"),
    ("verb", "hit", "strike", "knock"),
    ("verb", "walk", "stroll"),
    ("verb", "support", "sustain"),
    ("verb", "allow", "permit"),
    ("verb", "try", "attempt"),
    ("verb", "watch", "observe"),
    ("verb", "share", "divide"),
    ("verb", "wait", "await"),
    ("verb", "happen", "occur"),
    # Adjectives
    ("adj", "fast", "quick", "rapid", "swift"),
    ("adj", "big", "large", "great", "huge"),
    ("adj", "small", "little", "tiny"),
    ("adj", "quiet", "calm", "peaceful", "silent", "tranquil", "still"),
    ("adj", "happy", "glad", "joyful", "cheerful"),
    ("adj", "old", "ancient", "aged"),
    ("adj", "near", "close", "nearby"),
    ("adj", "far", "distant", "remote"),
    ("adj", "difficult", "hard", "tough"),
    ("adj", "easy", "simple", "plain"),
    ("adj", "sure", "certain"),
    ("adj", "true", "real", "genuine"),
    ("adj", "clear", "bright", "distinct", "explicit"),
    ("adj", "different", "various", "diverse", "varied"),
    ("adj", "important", "significant", "essential"),
    ("adj", "wet", "damp", "humid", "moist"),
    ("adj", "light", "lightweight"),
    ("adj", "right", "correct"),
    ("adj", "same", "identical"),
    ("adj", "cool", "chilly", "refreshing"),
    ("adj", "clean", "tidy", "neat"),
    ("adj", "rich", "wealthy"),
    ("adj", "poor", "needy"),
    ("adj", "famous", "well-known"),
    ("adj", "safe", "secure"),
    ("adj", "dark", "dim"),
    # Adverbs & function words
    ("adv", "almost", "nearly"),
    ("adv", "often", "frequently"),
    ("adv", "sometimes", "occasionally"),
    ("adv", "now", "currently", "presently"),
    ("adv", "soon", "shortly"),
    ("adv", "maybe", "perhaps", "possibly"),
    ("adv", "however", "nevertheless", "nonetheless"),
    ("adv", "therefore", "thus", "hence"),
    ("adv", "really", "truly", "actually"),
    ("adv", "inside", "within", "indoors"),
    ("adv", "outside", "outdoors"),
    ("adv", "quietly", "calmly", "silently"),
    ("adv", "quickly", "fast", "rapidly"),
    ("adv", "slowly", "gradually"),
    ("adv", "together", "jointly"),
    ("adv", "especially", "particularly"),
    ("adv", "only", "just", "merely"),
    ("adv", "still", "yet"),
    ("prep", "toward", "towards"),
    ("prep", "beside", "next to"),
    ("prep", "under", "below", "beneath"),
    ("prep", "above", "over"),
    ("conj", "although", "though"),
    ("conj", "because", "since"),
    ("conj", "while", "whereas"),
)

_EN_SYNONYM_MAP: dict[tuple[str, str], str] = {}
for _group in EN_SYNONYM_GROUPS:
    _g_pos, _canon, *_syns = _group
    _EN_SYNONYM_MAP[(_canon, _g_pos)] = _canon
    for _syn in _syns:
        _EN_SYNONYM_MAP[(_syn, _g_pos)] = _canon

_EN_IRREGULAR_LEMMAS: dict[str, str] = {
    "am": "be", "is": "be", "are": "be", "was": "be", "were": "be", "been": "be",
    "has": "have", "had": "have", "does": "do", "did": "do", "done": "do",
    "goes": "go", "went": "go", "gone": "go",
    "came": "come", "saw": "see", "seen": "see", "took": "take", "taken": "take",
    "made": "make", "gave": "give", "given": "give", "said": "say",
    "knew": "know", "known": "know", "found": "find", "thought": "think",
    "told": "tell", "became": "become", "left": "leave", "felt": "feel",
    "brought": "bring", "began": "begin", "begun": "begin", "kept": "keep",
    "held": "hold", "wrote": "write", "written": "write", "stood": "stand",
    "heard": "hear", "meant": "mean", "met": "meet", "ran": "run",
    "paid": "pay", "sat": "sit", "spoke": "speak", "spoken": "speak",
    "grew": "grow", "grown": "grow", "lost": "lose", "fell": "fall",
    "fallen": "fall", "sent": "send", "built": "build", "understood": "understand",
    "drew": "draw", "drawn": "draw", "broke": "break", "broken": "break",
    "spent": "spend", "rose": "rise", "risen": "rise", "drove": "drive",
    "driven": "drive", "bought": "buy", "wore": "wear", "worn": "wear",
    "chose": "choose", "chosen": "choose", "ate": "eat", "eaten": "eat",
    "drank": "drink", "drunk": "drink", "slept": "sleep",
    "children": "child", "people": "person", "men": "man", "women": "woman",
    "feet": "foot", "teeth": "tooth", "lives": "life", "leaves": "leaf",
}

_EN_PRONOUN_PREFIXES = ("i ", "you ", "he ", "she ", "it ", "we ", "they ")
_EN_ARTICLE_PREFIXES = ("the ", "a ", "an ")


def normalize_en_concept_key(en_key: str, pos: str) -> str:
    """Normalize an English gloss key to its canonical lemma & synonym group key."""
    key = " ".join((en_key or "").strip().lower().split())
    if not key:
        return ""
    if pos == "verb":
        for pref in _EN_PRONOUN_PREFIXES:
            if key.startswith(pref) and len(key) > len(pref):
                key = key[len(pref) :].strip()
                break
        if key.startswith("to ") and len(key) > 3:
            key = key[3:].strip()
        if key.startswith(("will ", "would ", "can ", "must ", "should ")) and len(key.split()) == 2:
            key = key.split()[1]
    elif pos in ("noun", "adj"):
        for pref in _EN_ARTICLE_PREFIXES:
            if key.startswith(pref) and len(key) > len(pref):
                key = key[len(pref) :].strip()
                break

    if key in _EN_IRREGULAR_LEMMAS:
        key = _EN_IRREGULAR_LEMMAS[key]
    elif " " not in key and len(key) > 3:
        if pos == "noun":
            if key.endswith("ies") and len(key) > 4:
                key = key[:-3] + "y"
            elif key.endswith(("ches", "shes", "xes", "zes", "sses")) and len(key) > 4:
                key = key[:-2]
            elif key.endswith("s") and not key.endswith(("ss", "us", "is")):
                key = key[:-1]
        elif pos == "verb":
            if key.endswith("ies") and len(key) > 4:
                key = key[:-3] + "y"
            elif key.endswith("es") and len(key) > 4 and key[-3] in ("s", "x", "z", "h", "o"):
                key = key[:-2]
            elif key.endswith("s") and not key.endswith(("ss", "us", "is")):
                key = key[:-1]
            elif key.endswith("ied") and len(key) > 4:
                key = key[:-3] + "y"
            elif key.endswith("ed") and len(key) > 4:
                key = key[:-2]
            elif key.endswith("ing") and len(key) > 5:
                key = key[:-3]

    return _EN_SYNONYM_MAP.get((key, pos), key)


# POS-aware reading overrides checked before global TERM_READING_AIDS.
TERM_READING_AIDS_BY_POS: dict[str, dict[tuple[str, str], str]] = {
    "zh": {
        ("地", "part"): "de",
        ("地", "noun"): "dì",
    },
}

# Curated high-frequency starter concepts missing from CONCEPT_BACKBONE.
# Each tuple is (en_gloss, pos, es, fr, de, ja, ko, zh).
EXTRA_CONCEPT_ALIGNMENTS: tuple[tuple[str, str, str, str, str, str, str, str], ...] = (
    # Everyday scenes, places, objects, food
    ("desk", "noun", "escritorio", "bureau", "Schreibtisch", "机", "책상", "书桌"),
    ("coat", "noun", "abrigo", "manteau", "Mantel", "コート", "코트", "外套"),
    ("counter", "noun", "mostrador", "comptoir", "Theke", "カウンター", "카운터", "柜台"),
    ("tray", "noun", "bandeja", "plateau", "Tablett", "トレー", "쟁반", "托盘"),
    ("rooftop", "noun", "azotea", "toit", "Dach", "屋上", "옥상", "屋顶"),
    ("bakery", "noun", "panadería", "boulangerie", "Bäckerei", "パン屋", "빵집", "面包店"),
    ("teahouse", "noun", "tetería", "salon de thé", "Teehaus", "茶館", "찻집", "茶馆"),
    ("black tea", "noun", "té negro", "thé noir", "Schwarztee", "紅茶", "홍차", "红茶"),
    ("green tea", "noun", "té verde", "thé vert", "Grüntee", "緑茶", "녹차", "绿茶"),
    ("cake", "noun", "pastel", "gâteau", "Kuchen", "ケーキ", "케이크", "蛋糕"),
    ("backpack", "noun", "mochila", "sac à dos", "Rucksack", "リュック", "배낭", "背包"),
    ("step", "noun", "paso", "pas", "Schritt", "一歩", "걸음", "脚步"),
    ("greeting", "noun", "saludo", "salutation", "Gruß", "挨拶", "인사", "问候"),
    ("uncle", "noun", "tío", "oncle", "Onkel", "おじ", "삼촌", "叔叔"),
    ("aunt", "noun", "tía", "tante", "Tante", "おば", "이모", "阿姨"),
    ("adult", "noun", "adulto", "adulte", "Erwachsene", "大人", "어른", "成年人"),
    ("reader", "noun", "lector", "lecteur", "Leser", "読者", "독자", "读者"),
    ("planner", "noun", "planificador", "planificateur", "Planer", "計画者", "기획자", "规划者"),
    ("designer", "noun", "diseñador", "concepteur", "Designer", "デザイナー", "디자이너", "设计师"),
    ("curriculum", "noun", "currículo", "programme", "Lehrplan", "教育課程", "교육과정", "课程"),
    ("argument", "noun", "argumento", "argument", "Argument", "議論", "논거", "论点"),
    ("analysis", "noun", "análisis", "analyse", "Analyse", "分析", "분석", "分析"),
    ("evaluation", "noun", "evaluación", "évaluation", "Bewertung", "評価", "평가", "评估"),
    ("comprehension", "noun", "comprensión", "compréhension", "Verständnis", "理解", "이해", "理解"),
    ("acquisition", "noun", "adquisición", "acquisition", "Erwerb", "習得", "습득", "习得"),
    ("psychology", "noun", "psicología", "psychologie", "Psychologie", "心理学", "심리학", "心理学"),
    ("concept", "noun", "concepto", "concept", "Begriff", "概念", "개념", "概念"),
    ("vocabulary", "noun", "vocabulario", "vocabulaire", "Wortschatz", "語彙", "어휘", "词汇"),
    ("context", "noun", "contexto", "contexte", "Zusammenhang", "文脈", "맥락", "语境"),
    ("session", "noun", "sesión", "séance", "Sitzung", "会議", "세션", "会议"),
    ("risk", "noun", "riesgo", "risque", "Risiko", "危険", "위험", "风险"),
    ("care", "noun", "cuidado", "soin", "Sorge", "配慮", "배려", "照顾"),
    ("notice", "noun", "aviso", "avis", "Mitteilung", "通知", "알림", "通知"),
    ("nightfall", "noun", "anochecer", "tombée de la nuit", "Einbruch der Nacht", "夜色", "밤빛", "夜色"),
    ("ripple", "noun", "onda", "ondulation", "Welle", "波紋", "물결", "波纹"),
    ("walkway", "noun", "paseo", "promenade", "Gehweg", "散歩道", "산책로", "散步道"),
    ("pier", "noun", "muelle", "quai", "Kai", "桟橋", "부두", "码头"),
    ("tide", "noun", "marea", "marée", "Gezeiten", "潮", "조수", "潮汐"),
    ("council", "noun", "ayuntamiento", "mairie", "Stadtrat", "市議会", "시의회", "议会"),
    ("degree", "noun", "grado", "degré", "Grad", "度", "도", "度"),
    ("block", "noun", "cuadra", "pâté de maisons", "Block", "街区", "블록", "街区"),
    ("cover", "noun", "cubierta", "couverture", "Umschlag", "表紙", "표지", "封面"),
    ("instant", "noun", "instante", "instant", "Augenblick", "瞬間", "순간", "瞬间"),
    ("curtain", "noun", "cortina", "rideau", "Vorhang", "暖簾", "커튼", "窗帘"),
    ("chimney", "noun", "chimenea", "cheminée", "Schornstein", "煙突", "굴뚝", "烟囱"),
    ("smoke", "noun", "humo", "fumée", "Rauch", "煙", "연기", "烟"),
    ("bathhouse", "noun", "baño público", "bain public", "Badehaus", "銭湯", "목욕탕", "澡堂"),
    ("shutter", "noun", "persiana", "volet", "Fensterladen", "雨戸", "셔터", "百叶窗"),
    ("murmur", "noun", "rumor", "murmure", "Murmeln", "ざわめき", "웅성거림", "低语"),
    ("river", "noun", "río", "rivière", "Fluss", "川", "강물", "河水"),
    ("surface", "noun", "superficie", "surface", "Oberfläche", "水面", "수면", "水面"),
    ("lighting", "noun", "iluminación", "éclairage", "Beleuchtung", "照明", "조명", "灯光"),
    ("orange", "noun", "naranja", "orange", "Orange", "オレンジ", "주황색", "橙色"),
    ("saturday", "noun", "sábado", "samedi", "Samstag", "土曜日", "토요일", "星期六"),
    ("friday", "noun", "viernes", "vendredi", "Freitag", "金曜日", "금요일", "星期五"),
    ("sunday", "noun", "domingo", "dimanche", "Sonntag", "日曜日", "일요일", "星期日"),
    ("monday", "noun", "lunes", "lundi", "Montag", "月曜日", "월요일", "星期一"),
    ("tuesday", "noun", "martes", "mardi", "Dienstag", "火曜日", "화요일", "星期二"),
    ("wednesday", "noun", "miércoles", "mercredi", "Mittwoch", "水曜日", "수요일", "星期三"),
    ("thursday", "noun", "jueves", "jeudi", "Donnerstag", "木曜日", "목요일", "星期四"),
    ("overload", "noun", "sobrecarga", "surcharge", "Überlastung", "過負荷", "과부하", "过载"),
    ("inference", "noun", "inferencia", "inférence", "Schlussfolgerung", "推論", "추론", "推断"),
    ("test", "noun", "prueba", "test", "Test", "試験", "시험", "测试"),
    # Verbs
    ("nod", "verb", "asentir", "hocher la tête", "nicken", "うなずく", "끄덕이다", "点头"),
    ("laugh", "verb", "reír", "rire", "lachen", "笑う", "웃다", "笑"),
    ("sigh", "verb", "suspirar", "soupirer", "seufzen", "ため息をつく", "한숨쉬다", "叹气"),
    ("fill", "verb", "llenar", "remplir", "füllen", "満たす", "채우다", "装满"),
    ("fade", "verb", "desvanecerse", "s'estomper", "verblassen", "薄れる", "희미해지다", "消退"),
    ("drift", "verb", "flotar", "dériver", "treiben", "漂う", "떠다니다", "飘荡"),
    ("replace", "verb", "reemplazar", "remplacer", "ersetzen", "置き換える", "대체하다", "替代"),
    ("depend", "verb", "depender", "dépendre", "abhängen", "依存する", "의존하다", "依赖"),
    ("transform", "verb", "transformar", "transformer", "verwandeln", "変える", "변화시키다", "改变"),
    ("suffice", "verb", "bastar", "suffire", "genügen", "足りる", "충분하다", "足够"),
    ("emphasize", "verb", "destacar", "souligner", "betonen", "強調する", "강조하다", "强调"),
    ("connect", "verb", "conectar", "relier", "verknüpfen", "結ぶ", "연결하다", "连接"),
    ("debate", "verb", "debatir", "débattre", "debattieren", "議論する", "토론하다", "讨论"),
    ("charge", "verb", "cobrar", "facturer", "berechnen", "請求する", "청구하다", "收费"),
    ("welcome", "verb", "recibir", "accueillir", "begrüßen", "迎える", "맞이하다", "欢迎"),
    ("stroll", "verb", "pasear", "se promener", "spazieren", "散歩する", "산책하다", "散步"),
    ("come out", "verb", "salir", "sortir", "herauskommen", "出る", "나오다", "出来"),
    ("step", "verb", "pisar", "marcher", "treten", "踏む", "걷다", "迈步"),
    ("glow", "verb", "brillar", "briller", "leuchten", "輝く", "빛나다", "发光"),
    ("document", "verb", "documentar", "documenter", "dokumentieren", "記録する", "기록하다", "记录"),
    # Adjectives
    ("wooden", "adj", "de madera", "en bois", "hölzern", "木製の", "나무로 된", "木制的"),
    ("steady", "adj", "constante", "stable", "stetig", "安定した", "꾸준한", "稳定的"),
    ("golden", "adj", "dorado", "doré", "golden", "金色の", "황금빛의", "金色的"),
    ("fresh", "adj", "fresco", "frais", "frisch", "新鮮な", "신선한", "新鲜的"),
    ("extra", "adj", "adicional", "supplémentaire", "zusätzlich", "余分な", "추가의", "额外的"),
    ("modest", "adj", "modesto", "modeste", "bescheiden", "控えめな", "겸손한", "谦虚的"),
    ("independent", "adj", "independiente", "indépendant", "unabhängig", "独立した", "독립적인", "独立的"),
    ("delayed", "adj", "retrasado", "retardé", "verzögert", "遅れた", "지연된", "延迟的"),
    ("controlled", "adj", "controlado", "contrôlé", "kontrolliert", "統制された", "통제된", "受控的"),
    ("cognitive", "adj", "cognitivo", "cognitif", "kognitiv", "認知の", "인지적인", "认知的"),
    ("critical", "adj", "crítico", "critique", "kritisch", "批判的な", "비판적인", "批判性的"),
    ("european", "adj", "europeo", "européen", "europäisch", "ヨーロッパの", "유럽의", "欧洲的"),
    ("bilingual", "adj", "bilingüe", "bilingue", "zweisprachig", "二言語の", "이중언어의", "双语的"),
    ("empirical", "adj", "empírico", "empirique", "empirisch", "実証的な", "실증적인", "实证的"),
    ("isolated", "adj", "aislado", "isolé", "isoliert", "孤立した", "고립된", "孤立的"),
    ("visible", "adj", "visible", "visible", "sichtbar", "見える", "보이는", "可见的"),
    ("recent", "adj", "reciente", "récent", "kürzlich", "最近の", "최근의", "最近的"),
    ("convenient", "adj", "conveniente", "pratique", "bequem", "便利な", "편리한", "方便的"),
    ("modern", "adj", "moderno", "moderne", "modern", "現代の", "현대의", "现代的"),
    ("windy", "adj", "ventoso", "venteux", "windig", "風の強い", "바람이 부는", "有风的"),
    ("underground", "adj", "subterráneo", "souterrain", "unterirdisch", "地下の", "지하의", "地下的"),
    ("spectacular", "adj", "espectacular", "spectaculaire", "spektakulär", "壮観な", "장관인", "壮观的"),
    ("printed", "adj", "impreso", "imprimé", "gedruckt", "印刷された", "인쇄된", "印刷的"),
    ("semantic", "adj", "semántico", "sémantique", "semantisch", "意味の", "의미의", "语义的"),
    ("syntactic", "adj", "sintáctico", "syntaxique", "syntaktisch", "統語の", "통사적인", "句法的"),
    # Adverbs, prepositions, interjections
    ("rarely", "adv", "raramente", "rarement", "selten", "めったに", "드물게", "很少"),
    ("slightly", "adv", "ligeramente", "légèrement", "leicht", "わずかに", "약간", "稍微"),
    ("overnight", "adv", "durante la noche", "du jour au lendemain", "über Nacht", "一晩で", "하룻밤 사이에", "一夜之间"),
    ("alike", "adv", "igualmente", "pareillement", "gleichermaßen", "同様に", "마찬가지로", "同样"),
    ("back", "adv", "atrás", "en arrière", "zurück", "後ろに", "뒤로", "回去"),
    ("beside", "prep", "junto a", "à côté de", "neben", "隣に", "옆에", "在旁边"),
    ("until", "prep", "hasta", "jusqu'à", "bis", "まで", "까지", "直到"),
    ("goodbye", "intj", "adiós", "au revoir", "auf Wiedersehen", "さようなら", "안녕히 가세요", "再见"),
    # High-frequency polysemous concepts disambiguated at tier 0
    ("occasion", "noun", "vez", "fois", "Mal", "回", "번", "次"),
    ("storey", "noun", "piso", "étage", "Stockwerk", "階", "층", "楼层"),
    ("change (money)", "noun", "cambio", "monnaie", "Wechselgeld", "お釣り", "거스름돈", "零钱"),
)

# Additional CJK readings for split ko-ja headwords, EXTRA_CONCEPT_ALIGNMENTS, and
# recoverable Sino-Korean 2+ syllable -하다 noun roots.
EXTRA_TERM_READING_AIDS: dict[str, dict[str, str]] = {
    "ja": {
        # Split ko-ja headwords from ja-ko fullwidth semicolons
        "少なくて": "すくなくて",
        "時が": "ときが",
        "詩が": "しが",
        "注いで": "そそいで",
        "従って": "したがって",
        "個": "こ",
        "閉じて": "とじて",
        "巻いて": "まいて",
        # New EXTRA_CONCEPT_ALIGNMENTS kanji terms
        "机": "つくえ",
        "屋上": "おくじょう",
        "パン屋": "ぱんや",
        "茶館": "ちゃかん",
        "紅茶": "こうちゃ",
        "緑茶": "りょくちゃ",
        "一歩": "いっぽ",
        "挨拶": "あいさつ",
        "大人": "おとな",
        "読者": "どくしゃ",
        "計画者": "けいかくしゃ",
        "教育課程": "きょういくかてい",
        "議論": "ぎろん",
        "分析": "ぶんせき",
        "評価": "ひょうか",
        "理解": "りかい",
        "習得": "しゅうとく",
        "心理学": "しんりがく",
        "回": "かい",
        "階": "かい",
        "お釣り": "おつり",
        "概念": "がいねん",
        "語彙": "ごい",
        "文脈": "ぶんみゃく",
        "会議": "かいぎ",
        "危険": "きけん",
        "配慮": "はいりょ",
        "通知": "つうち",
        "夜色": "やしょく",
        "波紋": "はもん",
        "散歩道": "さんぽみち",
        "桟橋": "さんばし",
        "潮": "しお",
        "市議会": "しぎかい",
        "度": "ど",
        "街区": "がいく",
        "表紙": "ひょうし",
        "瞬間": "しゅんかん",
        "暖簾": "のれん",
        "煙突": "えんとつ",
        "煙": "けむり",
        "銭湯": "せんとう",
        "雨戸": "あまど",
        "川": "かわ",
        "水面": "すいめん",
        "照明": "しょうめい",
        "土曜日": "どようび",
        "金曜日": "きんようび",
        "日曜日": "にちようび",
        "月曜日": "げつようび",
        "火曜日": "かようび",
        "水曜日": "すいようび",
        "木曜日": "もくようび",
        "過負荷": "かふか",
        "推論": "すいろん",
        "試験": "しけん",
        "笑う": "わらう",
        "ため息をつく": "ためいきをつく",
        "満たす": "みたす",
        "薄れる": "うすれる",
        "漂う": "ただよう",
        "置き換える": "おきかえる",
        "依存する": "いぞんする",
        "変える": "かえる",
        "足りる": "たりる",
        "強調する": "きょうちょうする",
        "結ぶ": "むすぶ",
        "議論する": "ぎろんする",
        "請求する": "せいきゅうする",
        "迎える": "むかえる",
        "散歩する": "さんぽする",
        "出る": "でる",
        "踏む": "ふむ",
        "輝く": "かがやく",
        "記録する": "きろくする",
        "木製の": "もくせいの",
        "安定した": "あんていした",
        "金色の": "きんいろの",
        "新鮮な": "しんせんな",
        "余分な": "よぶんな",
        "控えめな": "ひかえめな",
        "独立した": "どくりつした",
        "遅れた": "おくれた",
        "統制された": "とうせいされた",
        "認知の": "にんちの",
        "批判的な": "ひはんてきな",
        "二言語の": "にげんごの",
        "実証的な": "じっしょうてきな",
        "孤立した": "こりつした",
        "見える": "みえる",
        "最近の": "さいきんの",
        "便利な": "べんりな",
        "現代の": "げんだいの",
        "風の強い": "かぜのつよい",
        "地下の": "ちかの",
        "壮観な": "そうかんな",
        "印刷された": "いんさつされた",
        "意味の": "いみの",
        "統語の": "とうごの",
        "一晩で": "ひとばんで",
        "同様に": "どうように",
        "後ろに": "うしろに",
        "隣に": "となりに",
    },
    "zh": {
        "书桌": "shūzhuō",
        "外套": "wàitào",
        "柜台": "guìtái",
        "托盘": "tuōpán",
        "屋顶": "wūdǐng",
        "面包店": "miànbāodiàn",
        "茶馆": "cháguǎn",
        "红茶": "hóngchá",
        "绿茶": "lǜchá",
        "蛋糕": "dàngāo",
        "背包": "bēibāo",
        "脚步": "jiǎobù",
        "问候": "wènhòu",
        "叔叔": "shūshu",
        "阿姨": "āyí",
        "成年人": "chéngniánrén",
        "读者": "dúzhě",
        "规划者": "guīhuàzhě",
        "设计师": "shèjìshī",
        "课程": "kèchéng",
        "论点": "lùndiǎn",
        "分析": "fēnxī",
        "评估": "pínggū",
        "理解": "lǐjiě",
        "习得": "xídé",
        "心理学": "xīnlǐxué",
        "概念": "gàiniàn",
        "词汇": "cíhuì",
        "语境": "yǔjìng",
        "会议": "huìyì",
        "风险": "fēngxiǎn",
        "照顾": "zhàogù",
        "通知": "tōngzhī",
        "夜色": "yèsè",
        "波纹": "bōwén",
        "散步道": "sànbùdào",
        "码头": "mǎtóu",
        "潮汐": "cháoxī",
        "议会": "yìhuì",
        "度": "dù",
        "街区": "jiēqū",
        "封面": "fēngmiàn",
        "瞬间": "shùnjiān",
        "窗帘": "chuānglián",
        "烟囱": "yāncōng",
        "烟": "yān",
        "澡堂": "zǎotáng",
        "百叶窗": "bǎiyèchuāng",
        "低语": "dīyǔ",
        "河水": "héshuǐ",
        "水面": "shuǐmiàn",
        "灯光": "dēngguāng",
        "橙色": "chéngsè",
        "星期六": "xīngqīliù",
        "星期五": "xīngqīwǔ",
        "星期日": "xīngqīrì",
        "星期一": "xīngqīyī",
        "星期二": "xīngqī'èr",
        "星期三": "xīngqīsān",
        "星期四": "xīngqīsì",
        "过载": "guòzài",
        "推断": "tuīduàn",
        "测试": "cèshì",
        "点头": "diǎntóu",
        "笑": "xiào",
        "叹气": "tànqì",
        "装满": "zhuāngmǎn",
        "消退": "xiāotuì",
        "飘荡": "piāodàng",
        "替代": "tìdài",
        "依赖": "yīlài",
        "改变": "gǎibiàn",
        "足够": "zúgòu",
        "强调": "qiángdiào",
        "连接": "liánjiē",
        "讨论": "tǎolùn",
        "收费": "shōufèi",
        "欢迎": "huānyíng",
        "散步": "sànbù",
        "出来": "chūlái",
        "迈步": "màibù",
        "发光": "fāguāng",
        "记录": "jìlù",
        "木制的": "mùzhì de",
        "稳定的": "wěndìng de",
        "金色的": "jīnsè de",
        "新鲜的": "xīnxiān de",
        "额外的": "éwài de",
        "谦虚的": "qiānxū de",
        "独立的": "dúlì de",
        "延迟的": "yánchí de",
        "受控的": "shòukòng de",
        "认知的": "rènzhī de",
        "批判性的": "pīpànxìng de",
        "欧洲的": "Ōuzhōu de",
        "双语的": "shuāngyǔ de",
        "实证的": "shízhèng de",
        "孤立的": "gūlì de",
        "可见的": "kějiàn de",
        "最近的": "zuìjìn de",
        "方便的": "fāngbiàn de",
        "现代的": "xiàndài de",
        "有风的": "yǒufēng de",
        "地下的": "dìxià de",
        "壮观的": "zhuàngguān de",
        "印刷的": "yìnshuā de",
        "语义的": "yǔyì de",
        "句法的": "jùfǎ de",
        "很少": "hěnshǎo",
        "稍微": "shāowēi",
        "一夜之间": "yīyè zhījiān",
        "次": "cì",
        "楼层": "lóucéng",
        "零钱": "língqián",
        "同样": "tóngyàng",
        "回去": "huíqù",
        "在旁边": "zài pángbiān",
        "直到": "zhídào",
        "再见": "zàijiàn",
    },
    "ko": {
        # Sino-Korean 2+ syllable -하다 noun roots for Hanja resolution
        "계속": "繼續",
        "관찰": "觀察",
        "동일": "同一",
        "발견": "發見",
        "병행": "並行",
        "부족": "不足",
        "불구": "不拘",
        "사용": "使用",
        "시도": "試圖",
        "애매": "曖昧",
        "여전": "如前",
        "요구": "要求",
        "재생": "再生",
        "절약": "節約",
        "존재": "存在",
        "지지": "支持",
        "지탱": "支撐",
        "창조": "創造",
        "체감": "體感",
        "측정": "測定",
        "허용": "許容",
        "확실": "確實",
        "대체": "代替",
        "의존": "依存",
        "강조": "強調",
        "연결": "連結",
        "토론": "討論",
        "청구": "請求",
        "산책": "散策",
        "충분": "充分",
    },
    "ar": {
        "مرة": "مَرَّة",
        "طابق": "طَابِق",
        "باقي النقود": "بَاقِي النُّقُود",
    },
}


def build_extra_concept_seed_additions() -> dict[str, list[tuple[str, str, str, str]]]:
    """Build seed additions from ``EXTRA_CONCEPT_ALIGNMENTS`` for all 7 core pairs."""
    additions: dict[str, list[tuple[str, str, str, str]]] = {
        "en-es": [],
        "en-fr": [],
        "en-de": [],
        "en-ja": [],
        "en-ko": [],
        "en-zh": [],
        "ja-ko": [],
    }
    for en_gloss, pos, es, fr, de, ja, ko, zh in EXTRA_CONCEPT_ALIGNMENTS:
        additions["en-es"].append((es, es, pos, en_gloss))
        additions["en-fr"].append((fr, fr, pos, en_gloss))
        additions["en-de"].append((de, de, pos, en_gloss))
        additions["en-ja"].append((ja, ja, pos, en_gloss))
        additions["en-ko"].append((ko, ko, pos, en_gloss))
        additions["en-zh"].append((zh, zh, pos, en_gloss))
        additions["ja-ko"].append((ko, ko, pos, ja))
    return additions


_BACKBONE_LANG_INDEX: dict[str, int] = {
    "en": 0,
    "es": 2,
    "fr": 3,
    "de": 4,
    "ja": 5,
    "ko": 6,
    "zh": 7,
}
_NEW_LANG_CODES: tuple[str, ...] = ("it", "pt", "ru", "ar")
_ALL_BACKBONE_LANGS: frozenset[str] = frozenset(_BACKBONE_LANG_INDEX) | frozenset(_NEW_LANG_CODES)


def iter_aligned_backbone_concepts(
    backbone_rows: Sequence[tuple[str, str, str, str, str, str, str, str]],
) -> Iterable[tuple[str, str, dict[str, str]]]:
    """Yield ``(concept_id, pos, {lang: term})`` for every aligned backbone concept."""
    all_rows = (*backbone_rows, *EXTRA_CONCEPT_ALIGNMENTS)
    for idx, row in enumerate(all_rows, start=1):
        en_gloss = row[0]
        pos = row[1]
        terms = {lang: row[col] for lang, col in _BACKBONE_LANG_INDEX.items()}
        new_terms = NEW_LANG_BACKBONE_BY_KEY.get((en_gloss, pos))
        if new_terms is not None:
            for code, term in zip(_NEW_LANG_CODES, new_terms, strict=True):
                if term:
                    terms[code] = term
        yield f"c:{idx:04d}", pos, terms


def build_backbone_term_concepts(
    backbone_rows: Sequence[tuple[str, str, str, str, str, str, str, str]],
    lang_code: str,
    allowed_terms: Mapping[tuple[str, str], object] | None = None,
) -> tuple[dict[tuple[str, str], list[str]], dict[tuple[str, str], list[str]]]:
    """Return ``(term_to_cids, cid_to_terms)`` for ``lang_code`` scoped to ``allowed_terms``."""
    term_to_cids: dict[tuple[str, str], list[str]] = {}
    cid_to_terms: dict[tuple[str, str], list[str]] = {}
    if lang_code not in _ALL_BACKBONE_LANGS:
        return term_to_cids, cid_to_terms
    for cid, pos, terms in iter_aligned_backbone_concepts(backbone_rows):
        term = terms.get(lang_code, "").strip()
        if not term:
            continue
        t_key = (term.lower(), pos)
        if allowed_terms is not None and t_key not in allowed_terms:
            continue
        term_to_cids.setdefault(t_key, []).append(cid)
        bucket = cid_to_terms.setdefault((cid, pos), [])
        if term not in bucket:
            bucket.append(term)
    return term_to_cids, cid_to_terms
