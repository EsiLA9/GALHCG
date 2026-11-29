"""Local, read-only health summaries for the progressive graph interface."""

from __future__ import annotations

import sqlite3
import time
from typing import Any


MAX_HEALTH_SQL_SECONDS = 2.0


class ProgressiveHealth:
    """Dispatch explicit, scoped health checks over existing index services."""

    CHECKS = {
        "summary", "changed", "quality", "density", "inventory",
        "migration", "disk", "refresh_history",
    }

    def __init__(self, index: Any) -> None:
        self.index = index

    def health(
        self,
        project_id: str,
        check: str = "summary",
        *,
        directory: str | None = None,
        path: str | None = None,
        scope_name: str | None = None,
        selection: str | None = None,
        concept_id: str | None = None,
        node_id: str | None = None,
        target_path: str | None = None,
        roles: list[str] | None = None,
        moves: list[dict[str, Any]] | None = None,
        include: list[str] | None = None,
        exclude: list[str] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        owner_limit: int | None = None,
        owner_offset: int | None = None,
        owner_cursor: str | None = None,
        evidence_cursor: str | None = None,
        evidence_limit: int | None = None,
        include_unchanged: bool | None = None,
    ) -> dict[str, Any]:
        if not isinstance(check, str) or check not in self.CHECKS:
            return self._failure(
                project_id, "invalid_check",
                "check 必须是 summary、changed、quality、density、inventory、migration、disk 或 refresh_history。",
                allowed_checks=sorted(self.CHECKS),
            )
        if project_id not in self.index.projects:
            return self._failure(project_id, "unknown_project", f"未配置 project_id：{project_id}")
        if check == "migration" and moves is None:
            return self._failure(project_id, "missing_required_option", "migration 检查必须提供 moves。")

        if owner_cursor is not None:
            cursor_target = {
                "quality": "evidence_cursor",
                "migration": "evidence_cursor",
                "inventory": "cursor",
                "disk": "cursor",
            }.get(check)
            if cursor_target is None:
                return self._failure(project_id, "invalid_input", f"{check} 不支持 owner_cursor。")
            if (cursor_target == "cursor" and cursor is not None) or (
                cursor_target == "evidence_cursor" and evidence_cursor is not None
            ):
                return self._failure(project_id, "invalid_input", "owner_cursor 不能与同一续读游标参数同时提供。")
            if cursor_target == "cursor":
                cursor = owner_cursor
            else:
                evidence_cursor = owner_cursor
            owner_cursor = None

        supplied = {
            "directory": directory, "path": path, "scope_name": scope_name,
            "selection": selection, "concept_id": concept_id, "node_id": node_id,
            "target_path": target_path, "roles": roles, "moves": moves,
            "include": include, "exclude": exclude, "limit": limit, "offset": offset,
            "cursor": cursor, "owner_limit": owner_limit, "owner_offset": owner_offset,
            "owner_cursor": owner_cursor, "evidence_cursor": evidence_cursor,
            "evidence_limit": evidence_limit, "include_unchanged": include_unchanged,
        }
        allowed = self._allowed_options(check)
        unsupported = sorted(key for key, value in supplied.items() if value is not None and key not in allowed)
        if unsupported:
            return self._failure(
                project_id, "invalid_input", f"{check} 不接受这些参数：{', '.join(unsupported)}。",
                unsupported_options=unsupported,
            )

        if check == "summary":
            return self._summary(project_id)
        if check == "density":
            if node_id is not None and not isinstance(node_id, str):
                return self._failure(project_id, "invalid_input", "node_id 必须是字符串。")
            return self._density(project_id, node_id=node_id)

        options = {key: value for key, value in supplied.items() if value is not None and key in allowed}
        if check == "changed":
            result = self.index.review_changes(project_id, **options)
            cost = "bounded_current_content_check"
            source = "current_file_content"
        elif check == "quality":
            result = self.index.audit_map_quality(project_id, **options)
            cost = "saved_graph_and_evidence_metadata"
            source = "saved_semantic_graph_and_evidence"
        elif check == "inventory":
            result = self.index.map_inventory(project_id, **options)
            cost = "bounded_saved_manifest_scan"
            source = "saved_manifest_and_graph"
        elif check == "migration":
            result = self.index.plan_path_migration(project_id, **options)
            cost = "bounded_saved_graph_and_path_observation"
            source = "saved_graph_and_current_path_metadata"
        elif check == "disk":
            result = self.index.audit_manifest_disk(project_id, **options)
            cost = "bounded_current_filesystem_metadata_scan"
            source = "saved_manifest_and_current_disk_metadata"
        else:
            result = self.index.refresh_history(project_id, **options)
            cost = "saved_history_read"
            source = "saved_refresh_history"

        if not isinstance(result, dict):
            return self._failure(project_id, "health_service_error", f"{check} 未返回对象。")
        return {
            **result,
            "health_check": check,
            "read_only": True,
            "source": source,
            "cost_profile": cost,
            "freshness_written": False,
        }

    @staticmethod
    def _allowed_options(check: str) -> set[str]:
        if check == "changed":
            return {"directory", "path", "limit", "offset", "cursor", "owner_limit",
                    "owner_offset", "include_unchanged"}
        if check == "quality":
            return {"directory", "scope_name", "concept_id", "target_path", "limit", "cursor",
                    "evidence_cursor", "evidence_limit"}
        if check == "inventory":
            return {"directory", "scope_name", "selection", "concept_id", "roles", "limit",
                    "owner_limit", "cursor"}
        if check == "migration":
            return {"moves", "limit", "cursor", "evidence_cursor", "evidence_limit"}
        if check == "disk":
            return {"directory", "scope_name", "include", "exclude", "limit", "owner_limit", "cursor"}
        if check == "refresh_history":
            return {"limit", "offset"}
        if check == "density":
            return {"node_id"}
        return set()

    def _summary(self, project_id: str) -> dict[str, Any]:
        """Aggregate only persisted values; do not sync registration or touch files."""
        try:
            with self.index.store._connection() as connection:
                connection.execute("PRAGMA query_only = ON")
                deadline = time.monotonic() + MAX_HEALTH_SQL_SECONDS
                connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1_000)
                connection.execute("BEGIN")
                project = connection.execute(
                    "SELECT project_id, root, display_name, map_revision FROM projects WHERE project_id = ?",
                    (project_id,),
                ).fetchone()
                if project is None:
                    return self._failure(project_id, "unknown_project", f"未配置 project_id：{project_id}")
                manifest = {
                    row["type"]: int(row["count"])
                    for row in connection.execute(
                        "SELECT type, COUNT(*) AS count FROM files WHERE project_id = ? GROUP BY type",
                        (project_id,),
                    )
                }
                nodes = {
                    row["type"]: int(row["count"])
                    for row in connection.execute(
                        "SELECT type, COUNT(*) AS count FROM map_nodes WHERE project_id = ? GROUP BY type",
                        (project_id,),
                    )
                }
                edges = {
                    row["relation"]: int(row["count"])
                    for row in connection.execute(
                        "SELECT relation, COUNT(*) AS count FROM map_edges WHERE project_id = ? GROUP BY relation",
                        (project_id,),
                    )
                }
                freshness: dict[str, dict[str, int]] = {}
                for table, owner in (("node_freshness", "node"), ("edge_freshness", "edge")):
                    freshness[owner] = {
                        row["status"]: int(row["count"])
                        for row in connection.execute(
                            f"SELECT status, COUNT(*) AS count FROM {table} WHERE project_id = ? GROUP BY status",
                            (project_id,),
                        )
                    }
                evidence_path_count = int(connection.execute(
                    "SELECT COUNT(DISTINCT file_path) FROM ("
                    "SELECT file_path FROM node_evidence WHERE project_id = ? UNION "
                    "SELECT file_path FROM edge_evidence WHERE project_id = ?)",
                    (project_id, project_id),
                ).fetchone()[0])
                latest_refresh = connection.execute(
                    "SELECT refresh_id, scope, status, started_at, finished_at, file_count, directory_count, "
                    "removed_entry_count, error_code FROM refresh_runs WHERE project_id = ? "
                    "ORDER BY started_at DESC, refresh_id DESC LIMIT 1",
                    (project_id,),
                ).fetchone()
                total_nodes = sum(count for node_type, count in nodes.items() if node_type in {"Module", "Concept"})
                total_edges = sum(edges.values())
                return {
                    "ok": True,
                    "project_id": project_id,
                    "health_check": "summary",
                    "read_only": True,
                    "source": "saved_database_snapshot",
                    "cost_profile": "saved_snapshot_summary",
                    "snapshot": {
                        "map_revision": int(project["map_revision"]),
                        "display_name": project["display_name"],
                        "root_path": project["root"],
                        "manifest_entries": manifest,
                        "semantic_nodes": {key: nodes.get(key, 0) for key in ("Module", "Concept")},
                        "semantic_node_count": total_nodes,
                        "relations": edges,
                        "edge_count": total_edges,
                        "managed_edge_count": int(connection.execute(
                            "SELECT COUNT(*) FROM map_edges WHERE project_id = ? AND managed = 1",
                            (project_id,),
                        ).fetchone()[0]),
                        "evidence_unique_path_count": evidence_path_count,
                        "saved_freshness": freshness,
                        "latest_refresh": dict(latest_refresh) if latest_refresh else None,
                    },
                    "observation": {
                        "current_disk_checked": False,
                        "current_file_content_checked": False,
                        "freshness_checked": False,
                        "freshness_written": False,
                    },
                    "scope": {"kind": "whole_saved_project_snapshot", "project_id": project_id},
                }
        except sqlite3.Error as exc:
            code = "health_budget" if "interrupt" in str(exc).casefold() else "health_store_error"
            return self._failure(
                project_id, code, f"读取保存的项目摘要未完成：{exc}",
                read_only=True, complete=False,
            )

    def _density(self, project_id: str, *, node_id: str | None) -> dict[str, Any]:
        """Read graph degree aggregates from SQLite without traversing the filesystem."""
        try:
            with self.index.store._connection() as connection:
                connection.execute("PRAGMA query_only = ON")
                deadline = time.monotonic() + MAX_HEALTH_SQL_SECONDS
                connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1_000)
                connection.execute("BEGIN")
                revision_row = connection.execute(
                    "SELECT map_revision FROM projects WHERE project_id = ?", (project_id,)
                ).fetchone()
                if revision_row is None:
                    return self._failure(project_id, "unknown_project", f"未配置 project_id：{project_id}")
                revision = int(revision_row["map_revision"])
                if node_id is not None:
                    node = connection.execute(
                        "SELECT node_id, type, name FROM map_nodes WHERE project_id = ? AND node_id = ?",
                        (project_id, node_id),
                    ).fetchone()
                    if node is None or node["type"] not in {"Module", "Concept"}:
                        return self._failure(project_id, "node_not_found", f"未找到语义节点：{node_id}")
                    incident = int(connection.execute(
                        "SELECT COUNT(*) FROM map_edges WHERE project_id = ? AND (source_id = ? OR target_id = ?)",
                        (project_id, node_id, node_id),
                    ).fetchone()[0])
                    return {
                        "ok": True, "project_id": project_id, "health_check": "density",
                        "read_only": True, "source": "saved_semantic_graph",
                        "cost_profile": "saved_graph_aggregate",
                        "map_revision": revision,
                        "scope": {"node_id": node_id, "type": node["type"], "name": node["name"]},
                        "incident_edge_count": incident,
                        "observation": {"current_disk_checked": False, "freshness_checked": False,
                                        "freshness_written": False},
                    }

                totals = connection.execute(
                    "SELECT (SELECT COUNT(*) FROM map_nodes WHERE project_id = ? AND type IN ('Module','Concept')) "
                    "AS semantic_nodes, (SELECT COUNT(*) FROM map_edges e "
                    "JOIN map_nodes s ON s.project_id=e.project_id AND s.node_id=e.source_id "
                    "JOIN map_nodes t ON t.project_id=e.project_id AND t.node_id=e.target_id "
                    "WHERE e.project_id=? AND s.type IN ('Module','Concept') "
                    "AND t.type IN ('Module','Concept')) AS edges",
                    (project_id, project_id),
                ).fetchone()
                degree_rows = connection.execute(
                    "WITH incident AS ("
                    " SELECT e.source_id AS node_id FROM map_edges e"
                    " JOIN map_nodes s ON s.project_id=e.project_id AND s.node_id=e.source_id"
                    " JOIN map_nodes t ON t.project_id=e.project_id AND t.node_id=e.target_id"
                    " WHERE e.project_id=? AND s.type IN ('Module','Concept') AND t.type IN ('Module','Concept')"
                    " UNION ALL SELECT e.target_id AS node_id FROM map_edges e"
                    " JOIN map_nodes s ON s.project_id=e.project_id AND s.node_id=e.source_id"
                    " JOIN map_nodes t ON t.project_id=e.project_id AND t.node_id=e.target_id"
                    " WHERE e.project_id=? AND s.type IN ('Module','Concept') AND t.type IN ('Module','Concept')"
                    "), degree AS ("
                    " SELECT n.node_id, COUNT(i.node_id) AS degree FROM map_nodes n"
                    " LEFT JOIN incident i ON i.node_id = n.node_id"
                    " WHERE n.project_id = ? AND n.type IN ('Module','Concept') GROUP BY n.node_id"
                    ") SELECT CASE WHEN degree = 0 THEN '0' WHEN degree <= 4 THEN '1-4'"
                    " WHEN degree <= 8 THEN '5-8' ELSE '9+' END AS band, COUNT(*) AS count"
                    " FROM degree GROUP BY band ORDER BY CASE band WHEN '0' THEN 0 WHEN '1-4' THEN 1"
                    " WHEN '5-8' THEN 2 ELSE 3 END",
                    (project_id, project_id, project_id),
                ).fetchall()
                top = connection.execute(
                    "WITH incident AS ("
                    " SELECT e.source_id AS node_id FROM map_edges e"
                    " JOIN map_nodes s ON s.project_id=e.project_id AND s.node_id=e.source_id"
                    " JOIN map_nodes t ON t.project_id=e.project_id AND t.node_id=e.target_id"
                    " WHERE e.project_id=? AND s.type IN ('Module','Concept') AND t.type IN ('Module','Concept')"
                    " UNION ALL SELECT e.target_id AS node_id FROM map_edges e"
                    " JOIN map_nodes s ON s.project_id=e.project_id AND s.node_id=e.source_id"
                    " JOIN map_nodes t ON t.project_id=e.project_id AND t.node_id=e.target_id"
                    " WHERE e.project_id=? AND s.type IN ('Module','Concept') AND t.type IN ('Module','Concept')"
                    ") SELECT n.node_id, n.type, n.name, COUNT(i.node_id) AS incident_edge_count"
                    " FROM map_nodes n LEFT JOIN incident i ON i.node_id = n.node_id"
                    " WHERE n.project_id = ? AND n.type IN ('Module','Concept')"
                    " GROUP BY n.node_id ORDER BY incident_edge_count DESC, n.name_fold, n.node_id LIMIT 10",
                    (project_id, project_id, project_id),
                ).fetchall()
                node_count = int(totals["semantic_nodes"])
                edge_count = int(totals["edges"])
                return {
                    "ok": True,
                    "project_id": project_id,
                    "health_check": "density",
                    "read_only": True,
                    "source": "saved_semantic_graph",
                    "cost_profile": "saved_graph_aggregate",
                    "map_revision": revision,
                    "scope": {"kind": "whole_semantic_graph"},
                    "semantic_node_count": node_count,
                    "semantic_edge_count": edge_count,
                    "directed_density": (edge_count / (node_count * (node_count - 1))) if node_count > 1 else 0.0,
                    "incident_degree_bands": {row["band"]: int(row["count"]) for row in degree_rows},
                    "highest_degree_nodes": [dict(row) for row in top],
                    "top_nodes_limit": 10,
                    "observation": {"current_disk_checked": False, "freshness_checked": False,
                                    "freshness_written": False},
                }
        except sqlite3.Error as exc:
            code = "health_budget" if "interrupt" in str(exc).casefold() else "health_store_error"
            return self._failure(
                project_id, code, f"读取图密度摘要未完成：{exc}",
                read_only=True, complete=False,
            )

    @staticmethod
    def _failure(project_id: str, code: str, message: str, **details: Any) -> dict[str, Any]:
        return {"ok": False, "project_id": project_id, "error": code, "message": message, **details}
