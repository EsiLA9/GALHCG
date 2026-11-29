"""Bounded, explainable lexical helpers for semantic-map discovery.

This module intentionally supports one small Chinese phrase family instead of
claiming general semantic or full-text search.  Search results still expose
which fields and terms produced a match.
"""

from __future__ import annotations

import re
from collections import deque
from typing import Any


REGIONAL_GOAL_FAMILIES: tuple[tuple[str, ...], ...] = (
    ("区域", "地区", "地域"),
    ("目标",),
    ("成就", "达成", "完成"),
)
REGIONAL_GOAL_MAX_SPAN = 14
_HARMLESS_QUERY_SEPARATOR_RE = re.compile(r"[\s的，,、。；;：:！？!?（）()【】\[\]{}《》<>·/\\_\-]+")


def regional_goal_terms(query: str, *, case_sensitive: bool) -> tuple[tuple[str, ...], ...] | None:
    """Return the bounded phrase family only when query expresses all parts."""
    value = query if case_sensitive else query.casefold()
    families = tuple(
        family if case_sensitive else tuple(term.casefold() for term in family)
        for family in REGIONAL_GOAL_FAMILIES
    )
    selected = tuple(
        tuple(term for term in family if term in value)
        for family in families
    )
    if any(not terms for terms in selected):
        return None
    if _best_phrase_terms(value, selected) is None:
        return None
    residual = value
    for term in sorted({term for family in families for term in family}, key=len, reverse=True):
        residual = residual.replace(term, "")
    if _HARMLESS_QUERY_SEPARATOR_RE.sub("", residual):
        return None
    return families


def phrase_sql_clause(column: str, families: tuple[tuple[str, ...], ...]) -> tuple[str, list[str]]:
    """Build a broad same-field SQL candidate condition; Python checks span."""
    clauses: list[str] = []
    parameters: list[str] = []
    for family in families:
        clauses.append("(" + " OR ".join(f"instr({column}, ?) > 0" for _ in family) + ")")
        parameters.extend(family)
    return " AND ".join(clauses), parameters


def match_fields(
    query: str,
    fields: dict[str, list[str] | str],
    *,
    case_sensitive: bool,
    variant_families: tuple[tuple[str, ...], ...] | None,
) -> dict[str, Any] | None:
    """Classify one node's best lexical match and explain the evidence."""
    query_value = query if case_sensitive else query.casefold()
    normalized: dict[str, list[str]] = {}
    for field_name, raw_values in fields.items():
        values = raw_values if isinstance(raw_values, list) else [raw_values]
        normalized[field_name] = [
            value if case_sensitive else value.casefold()
            for value in values
            if isinstance(value, str)
        ]

    exact_fields = [
        field_name for field_name, values in normalized.items()
        if any(value == query_value for value in values)
    ]
    if exact_fields:
        return {"match_mode": "exact", "matched_fields": exact_fields, "matched_terms": [query]}

    direct_fields = [
        field_name for field_name, values in normalized.items()
        if any(query_value in value for value in values)
    ]
    if direct_fields:
        return {"match_mode": "direct", "matched_fields": direct_fields, "matched_terms": [query]}

    if variant_families is None:
        return None
    variant_fields: list[str] = []
    matched_terms: list[str] | None = None
    for field_name, values in normalized.items():
        for value in values:
            terms = _best_phrase_terms(value, variant_families)
            if terms is not None:
                variant_fields.append(field_name)
                if matched_terms is None:
                    matched_terms = terms
                break
    if not variant_fields:
        return None
    return {
        "match_mode": "curated_variant",
        "matched_fields": variant_fields,
        "matched_terms": matched_terms or [],
    }


def _best_phrase_terms(
    value: str,
    families: tuple[tuple[str, ...], ...],
) -> list[str] | None:
    events: list[tuple[int, int, int, str]] = []
    for family_index, family in enumerate(families):
        for term in family:
            start = value.find(term)
            while start >= 0:
                events.append((start, start + len(term), family_index, term))
                start = value.find(term, start + 1)
    if not events or len({event[2] for event in events}) != len(families):
        return None

    events.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    windows = [deque() for _ in families]
    counts = [0 for _ in families]
    best: tuple[int, int, list[str]] | None = None
    left = 0
    for right, event in enumerate(events):
        windows[event[2]].append(event)
        counts[event[2]] += 1
        while all(counts):
            selected = [window[0] for window in windows]
            start = min(item[0] for item in selected)
            end = max(item[1] for item in selected)
            span = end - start
            if span <= REGIONAL_GOAL_MAX_SPAN:
                terms = [item[3] for item in sorted(selected, key=lambda item: item[0])]
                score = (span, start, terms)
                if best is None or score[:2] < best[:2]:
                    best = score
            removed = events[left]
            left += 1
            windows[removed[2]].popleft()
            counts[removed[2]] -= 1
    return best[2] if best is not None else None
