"""Shared SQL builders for FSRS mastery stage classification.

All thresholds and state/stage names are sourced from :mod:`app.srs` so deck
filters, due sorting, covering-index counts, schema expression indexes, and
reading stats cannot drift from :func:`app.srs.stage`.
"""

from __future__ import annotations

from .. import srs


def _col(name: str, alias: str | None) -> str:
    return f"{alias}.{name}" if alias else name


def _learning_states_sql() -> str:
    return f"('{srs.STATE_LEARNING}', '{srs.STATE_RELEARNING}')"


def stage_case_sql(*, alias: str | None = None, coalesce: bool = False) -> str:
    """Return a four-stage SQL ``CASE`` expression matching :func:`app.srs.stage`."""
    interval_col = _col("interval_days", alias)
    reps_col = _col("reps", alias)
    state_col = _col("state", alias)
    if coalesce:
        interval_expr = f"COALESCE({interval_col}, 0.0)"
        reps_expr = f"COALESCE({reps_col}, 0)"
        state_expr = f"COALESCE({state_col}, '{srs.STATE_NEW}')"
    else:
        interval_expr = interval_col
        reps_expr = reps_col
        state_expr = state_col
    learning_states = _learning_states_sql()
    return (
        "CASE\n"
        f"    WHEN {interval_expr} >= {srs.MATURE_INTERVAL_DAYS} THEN '{srs.MATURE}'\n"
        f"    WHEN {reps_expr} >= 1 AND {interval_expr} >= {srs.YOUNG_INTERVAL_DAYS} THEN '{srs.YOUNG}'\n"
        f"    WHEN {reps_expr} >= 1 OR {state_expr} IN {learning_states} THEN '{srs.LEARNING}'\n"
        f"    ELSE '{srs.NEW}'\n"
        "END"
    )


def is_new_card_expr(*, alias: str | None = None) -> str:
    """Return the negated-new SQL expression matching ``idx_cards_pair_kind_due``.

    Evaluates to ``1`` for cards in the ``new`` stage and ``0`` otherwise. The
    parenthesized AST must match the expression index in :mod:`app.storage.schema_ddl`
    so SQLite uses ``idx_cards_pair_kind_due`` without a ``TEMP B-TREE`` sort.
    """
    interval_col = _col("interval_days", alias)
    reps_col = _col("reps", alias)
    state_col = _col("state", alias)
    learning_states = _learning_states_sql()
    return (
        f"(CASE WHEN {interval_col} < {srs.MATURE_INTERVAL_DAYS} AND {reps_col} = 0 "
        f"AND {state_col} NOT IN {learning_states} "
        "THEN 1 ELSE 0 END)"
    )


def stage_sum_columns_sql(*, alias: str | None = None) -> str:
    """Return four ``COALESCE(SUM(...), 0)`` columns for ``(mature, young, learning, new)``.

    References only ``interval_days``, ``reps``, and ``state`` so unfiltered
    stage count queries remain eligible for the covering index
    ``idx_cards_pair_kind_stage``.
    """
    interval_col = _col("interval_days", alias)
    reps_col = _col("reps", alias)
    state_col = _col("state", alias)
    learning_states = _learning_states_sql()
    return ",\n".join(
        (
            f"COALESCE(SUM(CASE WHEN {interval_col} >= {srs.MATURE_INTERVAL_DAYS} THEN 1 ELSE 0 END), 0)",
            (
                f"COALESCE(SUM(CASE WHEN {interval_col} < {srs.MATURE_INTERVAL_DAYS} "
                f"AND {reps_col} >= 1 AND {interval_col} >= {srs.YOUNG_INTERVAL_DAYS} "
                "THEN 1 ELSE 0 END), 0)"
            ),
            (
                f"COALESCE(SUM(CASE WHEN {interval_col} < {srs.MATURE_INTERVAL_DAYS} "
                f"AND NOT ({reps_col} >= 1 AND {interval_col} >= {srs.YOUNG_INTERVAL_DAYS}) "
                f"AND ({reps_col} >= 1 OR {state_col} IN {learning_states}) "
                "THEN 1 ELSE 0 END), 0)"
            ),
            (
                f"COALESCE(SUM(CASE WHEN {interval_col} < {srs.MATURE_INTERVAL_DAYS} "
                f"AND {reps_col} = 0 AND {state_col} NOT IN {learning_states} "
                "THEN 1 ELSE 0 END), 0)"
            ),
        )
    )


__all__ = [
    "is_new_card_expr",
    "stage_case_sql",
    "stage_sum_columns_sql",
]
