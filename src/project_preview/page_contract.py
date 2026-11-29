from __future__ import annotations

from typing import Any


def page_status(
    has_more: bool,
    *,
    truncation_reason: str | None = None,
) -> dict[str, bool | str | None]:
    """Return shared completeness semantics for one bounded result page."""
    if truncation_reason:
        return {
            "complete": False,
            "truncated": True,
            "stop_reason": truncation_reason,
        }
    if has_more:
        return {
            "complete": False,
            "truncated": False,
            "stop_reason": "page_limit",
        }
    return {"complete": True, "truncated": False, "stop_reason": None}


def read_guidance(
    result: dict[str, object],
    *,
    continuation_field: str = "next_cursor",
    scope_note: str | None = None,
    freshness_note: str | None = None,
    continuation_arguments: dict[str, object] | None = None,
    continuation_note: str | None = None,
) -> dict[str, object]:
    """Explain page completion without implying completeness beyond the query scope."""
    continuation_value: object = result
    for part in continuation_field.split("."):
        continuation_value = (
            continuation_value.get(part)
            if isinstance(continuation_value, dict) else None
        )
    has_continuation = continuation_value is not None
    truncated = bool(result.get("truncated"))
    reported_complete = result.get("complete")
    if not isinstance(reported_complete, bool):
        reported_complete = result.get("outcome") in {"complete", "no_results"}
    complete = reported_complete and not truncated and not has_continuation
    stop_reason = result.get("stop_reason")
    if stop_reason is None and truncated:
        stop_reason = result.get("reason")

    required_arguments = ""
    if has_continuation and continuation_arguments:
        required = "、".join(
            f"{name}={value!r}" for name, value in continuation_arguments.items()
        )
        required_arguments = f"，并同时提供 {required}"
    resume_note = continuation_note or ""

    if truncated:
        page_state = "budget_limited"
        next_action = (
            f"继续使用响应中的 {continuation_field}（若提供）{required_arguments}{resume_note}，"
            "并保留 stop_reason/reason；"
            "没有续读令牌时缩小范围后重试。"
        )
    elif has_continuation:
        page_state = "more_pages"
        if required_arguments:
            next_action = f"将响应中的 {continuation_field} 原样传回{required_arguments}{resume_note}。"
        else:
            next_action = f"将响应中的 {continuation_field} 原样传回以继续本次查询。"
    elif complete:
        page_state = "complete_within_effective_scope"
        next_action = None
    else:
        page_state = "incomplete"
        next_action = "检查 completeness、stop_reason 和各节的 continue_with 提示。"

    guidance: dict[str, object] = {
        "page_state": page_state,
        "complete_within_effective_scope": complete,
        "continuation_field": continuation_field if has_continuation else None,
        "continuation_value": continuation_value if has_continuation else None,
        "continuation_arguments": continuation_arguments if has_continuation else None,
        "stop_reason": stop_reason,
        "next_action": next_action,
    }
    if scope_note:
        guidance["scope_note"] = scope_note
    if freshness_note:
        guidance["freshness_checked_this_call"] = False
        guidance["freshness_note"] = freshness_note
    return guidance


def parameter_feedback(
    requested: dict[str, int | None],
    effective: dict[str, int],
    *,
    request_sources: dict[str, str],
    adjustment_reasons: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Report caller inputs separately from effective values and cursor recovery."""
    reasons = adjustment_reasons or {}
    adjustments = []
    for name, requested_value in requested.items():
        effective_value = effective.get(name)
        if requested_value is None or effective_value is None or requested_value == effective_value:
            continue
        adjustments.append({
            "parameter": name,
            "requested": requested_value,
            "effective": effective_value,
            "reason": reasons.get(name, "adjusted_to_service_limit"),
        })
    return {
        "requested": requested,
        "effective": effective,
        "request_sources": request_sources,
        "adjustments": adjustments,
    }


def context_read_guidance(result: dict[str, Any], node_id: str, project_id: str) -> dict[str, Any]:
    """Describe context's independent structural sections, evidence pages, and cached freshness."""
    completeness = result.get("completeness")
    completeness = completeness if isinstance(completeness, dict) else {}
    evidence_page = result.get("evidence_page")
    evidence_page = evidence_page if isinstance(evidence_page, dict) else {}
    freshness = result.get("node_freshness")
    freshness = freshness if isinstance(freshness, dict) else {}

    sections: dict[str, dict[str, Any]] = {}
    next_actions: list[dict[str, Any]] = []
    for name in ("neighbors", "parents", "children", "ancestors"):
        item = completeness.get(name)
        item = item if isinstance(item, dict) else {}
        sections[name] = {
            "complete": bool(item.get("complete")),
            "reason": item.get("reason"),
            "continue_with": item.get("continue_with"),
        }
        if not item.get("complete") and item.get("continue_with"):
            next_actions.append({
                "section": name,
                "tool": item["continue_with"],
                "reason": item.get("reason"),
                "note": "按需改用局部结构视图或 traverse；context 不返回结构分页游标。",
            })

    continuations: list[dict[str, Any]] = []
    if evidence_page.get("next_offset") is not None:
        continuations.append({
            "section": "node_evidence",
            "next_offset": evidence_page.get("next_offset"),
            "tool": "context",
            "argument_template": {
                "project_id": project_id,
                "node_id": node_id,
                "evidence_offset": evidence_page.get("next_offset"),
            },
        })
    for neighbor in result.get("neighbors", []) if isinstance(result.get("neighbors"), list) else []:
        if not isinstance(neighbor, dict):
            continue
        page = neighbor.get("evidence_page")
        if not isinstance(page, dict) or page.get("next_offset") is None:
            continue
        continuations.append({
            "section": f"edge_evidence:{neighbor.get('edge_id', '')}",
            "next_offset": page["next_offset"],
            "tool": "context",
            "argument_template": {
                "project_id": project_id,
                "node_id": node_id,
                "evidence_offset": page["next_offset"],
            },
        })
    if continuations:
        next_actions.append({
            "section": "evidence",
            "tool": "context",
            "continuations": continuations,
            "note": "只将响应里的 next_offset 用作 evidence_offset；不同 owner 可能需要分别续读。",
        })

    observation_status = freshness.get("status", "unknown")
    next_freshness_action = None
    if observation_status in {"unknown", "not_checked"} or not freshness.get("observed_at"):
        next_freshness_action = {
            "tool": "verify_freshness",
            "argument_template": {
                "project_id": project_id,
                "owner_type": "node",
                "owner_id": node_id,
            },
        }
    return {
        "page_state": (
            "budget_limited" if result.get("truncated") else
            "more_pages" if result.get("stop_reason") == "page_limit" else
            "complete_within_effective_scope" if result.get("complete") else
            "incomplete"
        ),
        "complete_within_effective_scope": bool(result.get("complete")),
        "stop_reason": result.get("stop_reason"),
        "scope_note": "context 只返回该节点的受限局部结构、已列出的依据页和直接邻接；结构不足时用 map_view 或 traverse 扩展指定范围。",
        "sections": sections,
        "evidence_continuations": continuations,
        "next_actions": next_actions,
        "freshness_checked_this_call": False,
        "freshness": {
            "status": observation_status,
            "observed_at": freshness.get("observed_at"),
            "observation_is_cached": True,
            "next_action": next_freshness_action,
            "note": "context 纯读；最近保存的观察不能证明此刻仍 fresh。",
        },
    }


def freshness_read_guidance(node_id: str, project_id: str, observation: dict[str, Any]) -> dict[str, Any]:
    """Compact advisory for an unknown or cached observation returned by context."""
    current_status = observation.get("status", "unknown")
    guidance: dict[str, Any] = {
        "checked_this_call": False,
        "status": current_status,
        "observed_at": observation.get("observed_at"),
        "observation_is_cached": True,
        "note": "context 是纯读；observed_at 是最近保存观察时刻，不是本次实时核验。",
    }
    if current_status in {"unknown", "not_checked"} or not observation.get("observed_at"):
        guidance["next_action"] = {
            "tool": "verify_freshness",
            "argument_template": {
                "project_id": project_id,
                "owner_type": "node",
                "owner_id": node_id,
            },
        }
    else:
        guidance["next_action"] = "需要当前判断时显式调用 verify_freshness。"
    return guidance
