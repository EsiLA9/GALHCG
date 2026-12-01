from __future__ import annotations

import json

from .store import CodeGraphError


MAX_OUTPUT_BYTES = 48 * 1024


def json_size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def validate_window(limit: int, offset: int, revision: int | None, *, max_limit: int = 50) -> None:
    if type(limit) is not int or not 1 <= limit <= max_limit or type(offset) is not int or offset < 0:
        raise CodeGraphError("invalid_input", "分页范围不合法。")
    if revision is not None and (type(revision) is not int or revision < 0):
        raise CodeGraphError("invalid_input", "revision 必须是非负整数。")


def query_terms(value: str | list[str]) -> list[str]:
    terms = [value] if isinstance(value, str) else value
    if not isinstance(terms, list) or not 1 <= len(terms) <= 8 or any(
        not isinstance(term, str) or not term.strip() or len(term) > 256 or "\x00" in term
        or any(0xD800 <= ord(char) <= 0xDFFF for char in term)
        for term in terms
    ):
        raise CodeGraphError("invalid_input", "query 必须提供 1–8 个非空词组，每项最多 256 字符。")
    return list(dict.fromkeys(term.strip() for term in terms))


def page(result: dict, field: str, records: list, *, offset: int, more: bool, budget: int) -> dict:
    items = list(records)
    budget_cut = False
    while True:
        complete = not more and not budget_cut
        response = {
            **result, field: items, "complete": complete,
            "next_offset": None if complete else offset + len(items),
        }
        if budget_cut:
            response["reason"] = "output_budget"
        if json_size(response) <= budget and (items or complete):
            return response
        if not items:
            raise CodeGraphError("output_budget", "输出上限不足以返回下一条完整记录。")
        items.pop()
        budget_cut = True
