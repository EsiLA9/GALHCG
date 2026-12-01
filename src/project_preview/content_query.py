"""Literal graph queries with project defaults, explanations and bounded pages."""
from __future__ import annotations

from project_preview.response_profile import output_json_size

import json
import sqlite3
import time
from typing import Any
from urllib.parse import quote

from project_preview.page_contract import page_status, read_guidance
from project_preview.project_metadata import LIFECYCLES, NODE_TYPES, MetadataError, load_project_info, validate_filter
from project_preview.store import StoreError

FIELDS = {"name", "summary", "aliases"}
MAX_QUERY_OUTPUT_BYTES = 44_000  # Leave space for MCP wrappers/read guidance.
MAX_QUERY_TERMS = 8  # Distinct terms per union query; matches the frontend phrase cap.


def normalize_query_terms(query: Any, *, max_chars: int, what: str = "query") -> list[str]:
    """Normalize a string-or-list literal query into canonical, order-insensitive terms.

    Terms are stripped, deduplicated exactly and sorted by (casefold, raw text), so
    swapping the input order cannot change any downstream result. Raises ValueError
    with a user-facing message on invalid input; callers convert to their own error type.
    """
    if isinstance(query, str):
        terms = [query]
    elif isinstance(query, list) and all(isinstance(item, str) for item in query):
        terms = query
    else:
        raise ValueError(f"{what} 必须是字符串，或最多 {MAX_QUERY_TERMS} 个字符串词组的列表。")
    cleaned: list[str] = []
    seen: set[str] = set()
    for term in terms:
        term = term.strip()
        if not term:
            raise ValueError(f"{what} 词组不能为空白，请检查每行输入。")
        if "\x00" in term:
            raise ValueError(f"{what} 词组不能包含 NUL 字符。")
        if term not in seen:
            seen.add(term)
            cleaned.append(term)
    if not cleaned:
        raise ValueError(f"{what} 至少需要一个词组。")
    if len(cleaned) > MAX_QUERY_TERMS:
        raise ValueError(f"{what} 去重后最多 {MAX_QUERY_TERMS} 个词组。")
    for term in cleaned:
        if len(term) > max_chars:
            raise ValueError(f"{what} 每个词组不能超过 {max_chars} 个字符。")
    return sorted(cleaned, key=lambda term: (term.casefold(), term))


def _snippet(value: str, query: str, sensitive: bool) -> dict[str, Any]:
    positions = []
    folded = value
    if not sensitive:
        parts = []
        for i, c in enumerate(value):
            part = c.casefold()
            parts.append(part)
            positions.extend([i] * len(part))
        folded = "".join(parts)
    needle = query if sensitive else query.casefold()
    start = folded.find(needle)
    end = start + len(needle)
    if not sensitive:
        start, end = positions[start], positions[end - 1] + 1
    left, right = max(0, start - 40), min(len(value), end + 80)
    return {"text": value[left:right], "match_start": start - left, "match_end": end - left, "text_start": left, "truncated": left > 0 or right < len(value)}


def query_nodes(index, project_id: str, query: str | list[str], *, mode: str = "lookup", fields: list[str] | None = None,
                scope_name: str | None = None, node_types: list[str] | None = None,
                lifecycles: list[str] | None = None, case_sensitive: bool | None = None,
                limit: int | None = None, offset: int = 0, with_aliases: bool = False) -> dict[str, Any]:
    info = load_project_info(index, project_id)
    if not info.get("ok"):
        return info
    try:
        if mode not in {"lookup", "grep"}:
            raise MetadataError("invalid_input", "查询模式必须为 lookup 或 grep。")
        try:
            terms = normalize_query_terms(query, max_chars=256)
        except ValueError as exc:
            raise MetadataError("invalid_input", str(exc)) from exc
        if type(offset) is not int or not 0 <= offset <= (1 << 63) - 1:
            raise MetadataError("invalid_input", "offset 必须是合法非负整数。")
        selected_fields = validate_filter(fields, FIELDS, "fields") if fields is not None else ["name", "summary", "aliases"]
        defaults = dict(info["defaults"])
        origins = dict(info["default_sources"])
        if mode == "grep" and origins["node_types"] == "service_default":
            defaults["node_types"] = sorted(NODE_TYPES)
        if scope_name is not None:
            if not isinstance(scope_name, str) or scope_name not in info["map_scopes"]:
                raise MetadataError("unknown_scope", "未定义该 map_scope；文件范围不能用于节点查询。")
            for key, value in info["map_scopes"][scope_name].items():
                if key != "description":
                    defaults[key] = value
                    origins[key] = "map_scope"
        options = {"limit": limit, "case_sensitive": case_sensitive, "node_types": node_types, "lifecycles": lifecycles}
        for key, value in options.items():
            if value is not None:
                defaults[key], origins[key] = value, "current_call"
        effective_limit = defaults["limit"]
        if type(effective_limit) is not int or effective_limit < 1:
            raise MetadataError("invalid_input", "limit 必须是正整数。")
        effective_limit = min(effective_limit, 100)
        sensitive = defaults["case_sensitive"]
        if type(sensitive) is not bool:
            raise MetadataError("invalid_input", "case_sensitive 必须是布尔值。")
        types = validate_filter(defaults["node_types"], NODE_TYPES, "node_types")
        stages = validate_filter(defaults["lifecycles"], LIFECYCLES, "lifecycles") if "lifecycles" in defaults else None
        needles = [term if sensitive else term.casefold() for term in terms]
        cols = {"name": "name" if sensitive else "name_fold", "summary": "summary" if sensitive else "summary_fold"}
        alias_col = "alias" if sensitive else "alias_fold"

        def clause(field: str, exact: bool = False) -> str:
            expr = f"a.{alias_col}" if field == "aliases" else f"n.{cols[field]}"
            match = f"{expr} = ?" if exact else f"instr({expr}, ?) > 0"
            if field == "aliases":
                return f"EXISTS (SELECT 1 FROM map_aliases a WHERE a.project_id=n.project_id AND a.node_id=n.node_id AND {match})"
            return match

        per_term = ["(" + " OR ".join(clause(f) for f in selected_fields) + ")" for _ in needles]
        where = "n.project_id=? AND n.type IN (" + ",".join("?" for _ in types) + ") AND (" + " OR ".join(per_term) + ")"
        params: list[Any] = [project_id, *types, *[needle for needle in needles for _ in selected_fields]]
        if stages:
            where += " AND (n.type NOT IN ('Module','Concept') OR n.lifecycle IN (" + ",".join("?" for _ in stages) + "))"
            params.extend(stages)
        term_fields = [f for f in selected_fields if f in {"name", "aliases"}]
        exact_params: list[Any] = []
        rank_params: list[Any] = []
        rank = "0"
        if mode == "lookup" and term_fields:
            exact = " OR ".join("(" + " OR ".join(clause(f, True) for f in term_fields) + ")" for _ in needles)
            direct = " OR ".join("(" + " OR ".join(clause(f) for f in term_fields) + ")" for _ in needles)
            rank = f"CASE WHEN ({exact}) THEN 0 WHEN ({direct}) THEN 1 ELSE 2 END"
            exact_params = [needle for needle in needles for _ in term_fields]
            rank_params = exact_params + [needle for needle in needles for _ in term_fields]
        # Multi-term ordering: best match quality first, then candidates hit by more
        # query terms; term order cannot influence either key. Single-term queries keep
        # the historical name/id order (hit_count is constant 1 across rows).
        order_by = "match_rank,n.name_fold,n.name,n.node_id"
        select_extra = f",{rank} AS match_rank"
        hit_params: list[Any] = []
        if mode == "lookup" and term_fields:
            hits = " + ".join(f"(CASE WHEN {disjunct} THEN 1 ELSE 0 END)" for disjunct in per_term)
            select_extra += f",{hits} AS hit_count"
            hit_params = [needle for needle in needles for _ in selected_fields]
            order_by = "match_rank,hit_count DESC,n.name_fold,n.name,n.node_id"
        deadline = time.monotonic() + 2.0
        with index.store._connection() as connection:
            connection.execute(f"PRAGMA busy_timeout = {max(0, int((deadline - time.monotonic()) * 1000))}")
            connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            try:
                connection.execute("BEGIN")
                revision = connection.execute("SELECT map_revision FROM projects WHERE project_id=?", (project_id,)).fetchone()[0]
                total = connection.execute(f"SELECT COUNT(*) FROM map_nodes n WHERE {where}", params).fetchone()[0]
                exact_total = 0
                if mode == "lookup" and term_fields:
                    exact_total = connection.execute(f"SELECT COUNT(*) FROM map_nodes n WHERE {where} AND ({exact})", [*params, *exact_params]).fetchone()[0]
                rows = connection.execute(
                    f"SELECT n.node_id,n.type,n.name,n.summary,n.aliases_json,n.state,n.lifecycle,n.path{select_extra} FROM map_nodes n WHERE {where} ORDER BY {order_by} LIMIT ? OFFSET ?",
                    [*rank_params, *hit_params, *params, effective_limit, offset],
                ).fetchall()
            finally:
                connection.set_progress_handler(None, 0)
        entries = []
        for row in rows:
            values = {"name": [row["name"]], "summary": [row["summary"]], "aliases": json.loads(row["aliases_json"])}
            matched = []
            matched_queries = []
            snippets = []
            matched_aliases = []
            for term, needle in zip(terms, needles):
                term_hit = False
                for f in selected_fields:
                    for value in values[f]:
                        if needle in (value if sensitive else value.casefold()):
                            term_hit = True
                            if f not in matched:
                                matched.append(f)
                            if mode == "grep":
                                snippets.append({"field": f, **_snippet(value, term, sensitive)})
                            elif f == "aliases" and value not in matched_aliases:
                                matched_aliases.append(value)
                            break
                if term_hit:
                    matched_queries.append(term)
            entry = {
                "id": row["node_id"], "project_id": project_id, "type": row["type"], "name": row["name"],
                "summary": row["summary"], "state": row["state"], "lifecycle": row["lifecycle"], "path": row["path"],
                "match_mode": "exact_term" if mode == "lookup" and row["match_rank"] == 0 and term_fields else "literal",
                "matched_queries": matched_queries,
                "matched_fields": matched,
                "resource_uri": f"galhcg://projects/{project_id}/nodes/{quote(row['node_id'], safe='')}",
            }
            if mode == "grep":
                entry["snippets"] = snippets
            elif matched_aliases:
                entry["matched_aliases"] = matched_aliases
            if with_aliases:
                entry["aliases"] = values["aliases"]
            if entry["path"] is None:
                entry.pop("path")
            entries.append(entry)
        effective = {"project_id": project_id, "query": terms, "fields": selected_fields, "scope_name": scope_name,
                     "node_types": types, "lifecycles": stages, "case_sensitive": sensitive, "limit": effective_limit,
                     "offset": offset, "matching": "exact_term_then_literal" if mode == "lookup" else "literal_only"}
        result = {"ok": True, "mode": mode, "project_id": project_id, "total": total, "results": entries,
                  "exact_term_count": exact_total if mode == "lookup" else None,
                  "ambiguous": exact_total > 1 if mode == "lookup" else None,
                  "selection": "candidates_only", "effective_query": effective, "parameter_sources": origins,
                  "limit_adjustment": "clamped_to_service_maximum" if defaults["limit"] > 100 else None,
                  "metadata_hash": info["metadata_hash"], "revision": revision, "snapshot": False,
                  "read_only": True, "freshness_checked_this_call": False,
                  "scope_note": "图内 name/summary/aliases 字段；多词组查询为并集去重，matched_queries 标注每个候选的命中词组。不展开源码、依据或子节点。lifecycles 仅限制 Module/Concept。"}
        limited = False
        while True:
            next_offset = offset + len(entries) if offset + len(entries) < total else None
            if not entries and limited:
                next_offset = None
            result.update(next_offset=next_offset, output_limited=limited, reason="output_budget" if limited else None)
            result.update(page_status(next_offset is not None, truncation_reason="output_budget" if limited else None))
            resume = {k: v for k, v in effective.items() if k not in {"offset", "matching"} and v is not None}
            if mode == "lookup":
                resume.pop("fields", None)
            result["read_guidance"] = read_guidance(result, continuation_field="next_offset", continuation_arguments=resume,
                continuation_note="；offset 使用响应 next_offset。分页非快照，metadata_hash/revision 改变时重新查询。")
            if output_json_size(result) <= MAX_QUERY_OUTPUT_BYTES or not entries:
                break
            entries.pop()
            limited = True
        return result
    except MetadataError as exc:
        return {"ok": False, "project_id": project_id, "error": exc.code, "message": str(exc), "request_executed": False}
    except (sqlite3.Error, StoreError) as exc:
        return {"ok": False, "project_id": project_id, "error": "query_timeout" if "interrupted" in str(exc) else "index_store_error", "message": str(exc), "request_executed": False}
