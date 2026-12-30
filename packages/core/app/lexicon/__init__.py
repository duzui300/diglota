"""Read-only SQLite offline lexicon reader per language pair.

Provides instant, zero-dependency offline dictionary lookups using Python's
standard library ``sqlite3`` module. By default all directed language pairs
resolve through the shared concept-pivot SQLite database
(``lexicons/pivot.db``), with optional per-pair override databases
(e.g. ``lexicons/en-es.db``) taking precedence when present. All databases are
opened in read-only URI mode (``?mode=ro``) so concurrent requests never lock
or mutate files inside PyInstaller's ``sys._MEIPASS`` extraction directory.

Lookup order inside a pair lexicon:
1. Exact folded surface form (``folded``)
2. Exact folded lemma (``lemma_folded``)
3. Inflection-guarded stem match (``stem`` + ``LanguageProfile.is_inflection``)

If no database file exists for a language pair, lookups gracefully return
``None`` without raising errors.
"""

from __future__ import annotations

from .han_vocab import _load_han_vocab_cached, load_han_vocab_set, make_han_vocab_provider
from .manager import PIVOT_DB_FILENAME, LexiconManager
from .morphology import _singular_candidates, _stem_pos_compatible
from .pivot import PivotLexicon, PivotPairView
from .reader import PairLexicon

__all__ = [
    "PIVOT_DB_FILENAME",
    "LexiconManager",
    "PairLexicon",
    "PivotLexicon",
    "PivotPairView",
    "_load_han_vocab_cached",
    "_singular_candidates",
    "_stem_pos_compatible",
    "load_han_vocab_set",
    "make_han_vocab_provider",
]
