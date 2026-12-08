"""Chinese tokenization for PostgreSQL full-text search.

We bypass PG's default text-search parser entirely: it would re-split mixed
CJK/digit tokens ("5万" -> 5 + 万), defeating matching. Instead:

- Index side stores an exact lexeme list (jieba segments + character bigrams)
  in a ``text[]`` column, and the tsvector is generated via
  ``array_to_tsvector(tokens)`` — no parser involved.
- Query side builds a quoted ``to_tsquery('simple', "'采购' | '金额'")`` so
  each lexeme is taken literally.

Robustness trick (same idea as Lucene's CJKAnalyzer): jieba segmentations of a
query and of a document often disagree (年假 vs 带薪+年假 vs 年+假). Indexing
character bigrams alongside jieba tokens guarantees lexical overlap, while the
query side matches with OR semantics so any shared token counts as a hit and
ts_rank orders the results.
"""

import jieba

_jieba_initialized = False


def _ensure_init() -> None:
    global _jieba_initialized
    if not _jieba_initialized:
        jieba.initialize()
        _jieba_initialized = True


def _char_bigrams(text: str) -> list[str]:
    compact = "".join(text.split())
    return [compact[i : i + 2] for i in range(len(compact) - 1) if compact[i : i + 2].strip()]


def _segments(text: str) -> list[str]:
    _ensure_init()
    return [seg.strip() for seg in jieba.cut_for_search(text) if seg.strip()]


def _sanitize(lexemes: list[str]) -> list[str]:
    return [lex.replace("'", "") for lex in lexemes if lex.strip()]


def index_lexemes(text: str) -> list[str]:
    """Exact lexeme list for indexing: jieba segments (incl. single chars) + bigrams."""
    return list(dict.fromkeys(_sanitize([*_segments(text), *_char_bigrams(text)])))


def query_lexemes(text: str) -> list[str]:
    """Lexemes for the query side. Single-char jieba segments (的/与/是...) are
    dropped: they match almost every chunk and defeat refusal gating; character
    bigrams already cover sub-word lexical overlap."""
    grams = _char_bigrams(text)
    multi = [seg for seg in _segments(text) if len(seg) >= 2]
    return list(dict.fromkeys(_sanitize([*multi, *grams])))


def build_tsquery(lexemes: list[str]) -> str:
    """Quoted OR-chain for to_tsquery('simple', ...): literal lexemes, no parsing."""
    return " | ".join(f"'{lex}'" for lex in lexemes)


# Backwards-compatible aliases used by service layer / tests.
def tokenize_for_search(text: str) -> list[str]:
    return index_lexemes(text)


def tokenize_query(text: str) -> str:
    return build_tsquery(query_lexemes(text))
