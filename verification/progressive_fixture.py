from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp import StdioServerParameters

from project_preview.filesystem import ProjectFiles
from project_preview.index import ProjectIndex
from project_preview.map_ids import project_node_id
from project_preview.store import IndexStore


PROJECT_ID = "progressive-fixture"


@dataclass
class ProgressiveFixture:
    """A temporary project and isolated SQLite graph for stdio acceptance."""

    base: Path
    root: Path
    data_dir: Path
    store: IndexStore
    index: ProjectIndex
    mapped_paths: dict[str, str]
    evidence_edge_id: str
    unindexed_path: str

    def stdio_params(self, *, profile: str | None = "legacy", enable_admin: bool = False) -> StdioServerParameters:
        args = [
            "-m",
            "project_preview",
            "--project",
            f"{PROJECT_ID}={self.root.resolve()}",
            "--data-dir",
            str(self.data_dir.resolve()),
        ]
        if profile is not None:
            args.extend(["--tool-profile", profile])
        if enable_admin:
            args.append("--enable-admin")
        source_root = str(Path(__file__).resolve().parents[1] / "src")
        environment = dict(os.environ)
        previous_path = environment.get("PYTHONPATH")
        environment["PYTHONPATH"] = (
            source_root + os.pathsep + previous_path if previous_path else source_root
        )
        return StdioServerParameters(
            command=str(Path(sys.executable).resolve()),
            args=args,
            cwd=str(self.base.resolve()),
            env=environment,
        )

    def state_snapshot(self) -> dict[str, int]:
        """Read persisted counters without invoking any service mutation path."""
        with self.store._connection() as connection:
            project = connection.execute(
                "SELECT map_revision FROM projects WHERE project_id = ?", (PROJECT_ID,)
            ).fetchone()
            if project is None:
                raise AssertionError(f"fixture project disappeared: {PROJECT_ID}")
            snapshot = {"map_revision": int(project["map_revision"])}
            for key, table in (
                ("files", "files"),
                ("nodes", "map_nodes"),
                ("edges", "map_edges"),
                ("node_evidence", "node_evidence"),
                ("edge_evidence", "edge_evidence"),
                ("node_freshness", "node_freshness"),
                ("edge_freshness", "edge_freshness"),
                ("refresh_runs", "refresh_runs"),
            ):
                row = connection.execute(
                    f"SELECT COUNT(*) AS total FROM {table} WHERE project_id = ?",
                    (PROJECT_ID,),
                ).fetchone()
                snapshot[key] = int(row["total"])
            return snapshot


def create_progressive_fixture(base: Path) -> ProgressiveFixture:
    base = base.resolve()
    root = base / "workspace"
    data_dir = base / "service-data"
    source_dir = root / "src"
    dependency_dir = source_dir / "dependencies"
    dependency_dir.mkdir(parents=True, exist_ok=True)

    files: dict[str, str] = {
        "src/core.py": (
            'class CipherEngine:\n'
            '    """Coordinates encryption with its key schedule."""\n'
            "    def encrypt(self, payload: bytes) -> bytes:\n"
            "        return payload\n"
        ),
        "src/key_schedule.py": (
            'class KeySchedule:\n'
            '    """Builds the keys consumed by CipherEngine."""\n'
            "    def derive(self, seed: bytes) -> bytes:\n"
            "        return seed\n"
        ),
        "src/unmapped.py": (
            "def hidden_fallback_marker() -> str:\n"
            '    return "UnmappedFallbackMarker"\n'
        ),
    }
    for position in range(10):
        files[f"src/dependencies/dep_{position:02}.py"] = (
            f"class Dependency{position:02}:\n"
            f'    """Fixture dependency number {position}."""\n'
            "    pass\n"
        )
    for relative_path, content in files.items():
        target = root / Path(relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    store = IndexStore(data_dir.resolve())
    store.register_project(PROJECT_ID, root.resolve(), name="Progressive Fixture")
    index = ProjectIndex({PROJECT_ID: ProjectFiles(root.resolve())}, store)
    refreshed = index.refresh(PROJECT_ID)
    if refreshed.get("ok") is not True:
        raise AssertionError(f"fixture refresh failed: {refreshed}")

    unindexed_path = "src/unindexed_after_refresh.py"
    (root / Path(unindexed_path)).write_text(
        'def unindexed_but_readable() -> str:\n'
        '    return "This file was created after the fixture refresh."\n',
        encoding="utf-8",
    )

    requested_paths = ["src/core.py", "src/key_schedule.py"]
    resolved = index.resolve_paths(PROJECT_ID, requested_paths)
    if resolved.get("ok") is not True:
        raise AssertionError(f"fixture path resolution failed: {resolved}")
    file_ids = {
        str(item["path"]): str(item["node_id"])
        for item in resolved.get("results", [])
        if item.get("node_id")
    }
    if set(file_ids) != set(requested_paths):
        raise AssertionError(f"fixture paths were not indexed: {resolved}")

    core_preview = index.preview(PROJECT_ID, "src/core.py")
    schedule_preview = index.preview(PROJECT_ID, "src/key_schedule.py")
    core_token = core_preview.get("version_token")
    schedule_token = schedule_preview.get("version_token")
    if not core_token or not schedule_token:
        raise AssertionError("fixture preview did not return version tokens")

    nodes: list[dict[str, Any]] = [
        {
            "id": "module:runtime",
            "type": "Module",
            "name": "Core Runtime",
            "summary": "Runtime components used by the cipher engine.",
            "state": "tentative",
        },
        {
            "id": "concept:cipher-engine",
            "type": "Concept",
            "name": "CipherEngine",
            "summary": "Coordinates encryption and delegates key derivation.",
            "aliases": ["cipher engine"],
            "state": "confirmed",
            "lifecycle": "implemented",
            "evidence": [{"path": "src/core.py", "version_token": core_token}],
        },
        {
            "id": "concept:key-schedule",
            "type": "Concept",
            "name": "KeySchedule",
            "summary": "Derives keys consumed by CipherEngine.",
            "state": "confirmed",
            "lifecycle": "implemented",
            "evidence": [{"path": "src/key_schedule.py", "version_token": schedule_token}],
        },
    ]
    for position in range(8):
        nodes.append(
            {
                "id": f"module:auxiliary-{position:02}",
                "type": "Module",
                "name": f"Auxiliary Module {position:02}",
                "summary": "Pagination fixture module.",
                "state": "tentative",
            }
        )
    dependency_ids = ["concept:key-schedule"]
    for position in range(10):
        node_id = f"concept:dependency-{position:02}"
        dependency_ids.append(node_id)
        nodes.append(
            {
                "id": node_id,
                "type": "Concept",
                "name": f"Dependency{position:02}",
                "summary": f"Fixture dependency number {position}.",
                "state": "tentative",
                "lifecycle": "implemented",
            }
        )

    edges: list[dict[str, Any]] = [
        {
            "source_id": project_node_id(PROJECT_ID),
            "relation": "contains",
            "target_id": "module:runtime",
        },
        {
            "source_id": "module:runtime",
            "relation": "contains",
            "target_id": "concept:cipher-engine",
        },
        {
            "source_id": "concept:cipher-engine",
            "relation": "maps_to",
            "target_id": file_ids["src/core.py"],
            "roles": ["implementation"],
            "evidence": [{"path": "src/core.py", "version_token": core_token}],
        },
        {
            "source_id": "concept:key-schedule",
            "relation": "maps_to",
            "target_id": file_ids["src/key_schedule.py"],
            "roles": ["implementation"],
            "evidence": [{"path": "src/key_schedule.py", "version_token": schedule_token}],
        },
    ]
    for position in range(8):
        edges.append(
            {
                "source_id": project_node_id(PROJECT_ID),
                "relation": "contains",
                "target_id": f"module:auxiliary-{position:02}",
            }
        )
    for position, node_id in enumerate(dependency_ids):
        dependency_edge: dict[str, Any] = {
            "source_id": "concept:cipher-engine",
            "relation": "depends_on",
            "target_id": node_id,
        }
        if node_id == "concept:key-schedule":
            dependency_edge["evidence"] = [
                {"path": "src/core.py", "version_token": core_token},
                {"path": "src/key_schedule.py", "version_token": schedule_token},
            ]
        edges.append(dependency_edge)
        if position > 0:
            helper_path = f"src/dependencies/dep_{position - 1:02}.py"
            resolved_helper = index.resolve_paths(PROJECT_ID, [helper_path])
            helper_items = resolved_helper.get("results", [])
            if not helper_items or not helper_items[0].get("node_id"):
                raise AssertionError(f"fixture helper path was not indexed: {resolved_helper}")
            edges.append(
                {
                    "source_id": node_id,
                    "relation": "maps_to",
                    "target_id": helper_items[0]["node_id"],
                    "roles": ["implementation"],
                }
            )
        edges.append(
            {
                "source_id": "module:runtime",
                "relation": "contains",
                "target_id": node_id,
            }
        )

    update = index.update_map(
        PROJECT_ID,
        upsert_nodes=nodes,
        upsert_edges=edges,
        dry_run=False,
    )
    if update.get("ok") is not True:
        raise AssertionError(f"fixture semantic map update failed: {update}")

    context = index.context(
        PROJECT_ID,
        "concept:cipher-engine",
        neighbor_limit=20,
        evidence_limit=1,
        check_freshness=False,
    )
    evidence_edge = next(
        (
            edge
            for edge in context.get("neighbors", [])
            if edge.get("relation") == "depends_on"
            and edge.get("source_id") == "concept:cipher-engine"
            and edge.get("target_id") == "concept:key-schedule"
        ),
        None,
    )
    if evidence_edge is None or not evidence_edge.get("edge_id"):
        raise AssertionError(f"fixture Evidence edge was not found: {context}")

    return ProgressiveFixture(
        base=base,
        root=root.resolve(),
        data_dir=data_dir.resolve(),
        store=store,
        index=index,
        mapped_paths={
            "concept:cipher-engine": "src/core.py",
            "concept:key-schedule": "src/key_schedule.py",
        },
        evidence_edge_id=str(evidence_edge["edge_id"]),
        unindexed_path=unindexed_path,
    )
