from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..work_monitor import work_monitor
from .edit import edit
from .health import graph_health
from .inspect import graph_inspect, graph_project
from .observation import MAX_FOCUS, observe
from .projects import Projects
from .search import search_graph
from .source_read import graph_read
from .source_search import search_files


ProjectId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")]
Name = Annotated[str, Field(min_length=1, max_length=120)]
Term = Annotated[str, Field(min_length=1, max_length=256)]
PathValue = Annotated[str, Field(max_length=4096)]
Summary = Annotated[str, Field(min_length=1, max_length=500)]
Note = Annotated[str, Field(max_length=240)]
Limit = Annotated[int, Field(ge=1, le=50)]
Offset = Annotated[int, Field(ge=0)]
Line = Annotated[int, Field(ge=1)]
LineCount = Annotated[int, Field(ge=1, le=200)]
Symbol = Annotated[str, Field(min_length=1, max_length=160)]
NodeType = Literal["Module", "Concept"]
RelationType = Literal["depends_on", "related_to"]
Role = Literal["contract", "implementation", "consumer", "test", "documentation"]
Roles = Annotated[list[Role], Field(min_length=1)]
Symbols = Annotated[list[Symbol], Field(max_length=12)]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Alias(Closed):
    text: Name
    note: Annotated[str, Field(max_length=160)] = ""


Aliases = Annotated[list[Alias], Field(max_length=20)]


class Source(Closed):
    path: PathValue
    roles: Roles
    symbols: Symbols = None
    note: Note = None


class Create(Closed):
    op: Literal["create"]
    name: Name
    type: NodeType
    parent: Name | None = None
    summary: Summary
    aliases: Aliases = None
    sources: Annotated[list[Source], Field(max_length=12)] = None


class Update(Closed):
    op: Literal["update"]
    name: Name
    summary: Summary = None
    aliases: Aliases = None


class Rename(Closed):
    op: Literal["rename"]
    name: Name
    new_name: Name


class Move(Closed):
    op: Literal["move"]
    name: Name
    parent: Name | None


class Delete(Closed):
    op: Literal["delete"]
    name: Name
    recursive: bool = False


class Edge(Closed):
    source: Name = Field(alias="from")
    relation: RelationType
    to: Name


class Link(Edge):
    op: Literal["link"]
    note: Note = None


class Unlink(Edge):
    op: Literal["unlink"]


class Map(Closed):
    op: Literal["map"]
    name: Name
    path: PathValue
    roles: Roles = None
    symbols: Symbols = None
    note: Note = None


class Unmap(Closed):
    op: Literal["unmap"]
    name: Name
    path: PathValue


class Review(Closed):
    op: Literal["review"]
    name: Name


Change = Annotated[Create | Update | Rename | Move | Delete | Link | Unlink | Map | Unmap | Review,
                   Field(discriminator="op")]


class ProjectArgs(Closed):
    workspace_path: Annotated[str, Field(min_length=1)] = None
    project_id: ProjectId = None
    limit: Limit = 12
    offset: Offset = 0
    revision: Offset = None
    view: Literal["modules", "overview"] = "modules"


class PathPosition(Closed):
    path: PathValue


class LinePosition(PathPosition):
    line: Offset


class EndPosition(PathPosition):
    end: Literal[True]


class SearchArgs(Closed):
    project_id: ProjectId
    query: Term | Annotated[list[Term], Field(min_length=1, max_length=8)]
    target: Literal["graph", "path", "source"] = "graph"
    under: Name = None
    type: NodeType = None
    match: Literal["all", "names"] = "all"
    view: Literal["candidates", "observation"] = "candidates"
    hits: Literal["all", "exact", "weak"] = "all"
    limit: Limit = 20
    offset: Offset = 0
    revision: Offset = None
    directory: PathValue = None
    after: LinePosition | EndPosition | PathPosition = None
    case_sensitive: bool = None


class InspectArgs(Closed):
    project_id: ProjectId
    path: PathValue = None
    name: Name = None
    names: Annotated[list[Name], Field(min_length=1, max_length=MAX_FOCUS)] = None
    view: Literal["card", "children", "relations", "files", "observation"] = "card"
    limit: Limit = None
    offset: Offset = 0
    revision: Offset = None


class FileRequest(Closed):
    path: PathValue
    symbol: Symbol = None
    start_line: Line = None
    line_count: LineCount = None


class ReadArgs(Closed):
    project_id: ProjectId
    kind: Literal["file", "directory", "batch"] = "file"
    path: PathValue = None
    symbol: Symbol = None
    start_line: Line = None
    line_count: LineCount = None
    requests: Annotated[list[FileRequest], Field(min_length=1, max_length=12)] = None
    offset: Offset = 0
    limit: Limit = 50


class EditArgs(Closed):
    project_id: ProjectId
    changes: Annotated[list[Change], Field(min_length=1, max_length=32)]
    revision: Offset = None
    preview: bool = False


class HealthArgs(Closed):
    project_id: ProjectId
    check: Literal["attention", "summary", "quality", "changed"] = "summary"
    name: Name = None
    path: PathValue = None
    neighbors: bool = False
    limit: Limit = 20
    offset: Offset = 0
    revision: Offset = None


class WorkArgs(Closed):
    project_id: ProjectId
    view: Literal["overview", "initiative", "task", "diagnostics", "archive", "archive_task"] = "overview"
    id: PathValue = None
    offset: Offset = 0
    limit: Limit = 30
    snapshot: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] = None


def _inspect(projects: Projects, *, project_id: str, name=None, names=None, path=None, view="card",
             limit=None, offset=0, revision=None, browser_fields=False) -> dict:
    if view == "observation":
        if name is None and path is None and names is not None:
            return observe(projects, project_id, names, limit=32 if limit is None else limit,
                           offset=offset, revision=revision)
    elif names is None and (name is None) != (path is None):
        return graph_inspect(projects, project_id, name, path=path, view=view, limit=limit, offset=offset,
                             revision=revision, browser_fields=browser_fields)
    return {"ok": False, "error": "invalid_input", "message": "观察视图使用 names，文件视图可使用 path 反查，其他调用使用 name。"}


TOOLS = {
    "graph_project": (ProjectArgs, "Identify a project or read its overview.", graph_project),
    "graph_search": (SearchArgs, "Find graph candidates, begin reading with observation, or search current file paths or source.", None),
    "graph_inspect": (InspectArgs, "Open a node, read a merged observation, or inspect concept mappings for a file.", _inspect),
    "graph_read": (ReadArgs, "Read current files, locate a literal symbol, list a directory or read a batch.", graph_read),
    "graph_edit": (EditArgs, "Apply one graph batch at the current revision or preview its effects.", edit),
    "graph_health": (HealthArgs, "Read a short attention overview or run a targeted graph health check.", graph_health),
    "work_monitor": (WorkArgs, "Read Initiative and Task files, public Focus, diagnostics, or the opt-in task archive by project ID. "
                     "Use overview first, then initiative or task with a formal ID.", work_monitor),
}


def _search(projects: Projects, values: dict) -> dict:
    if values.get("target", "graph") == "graph":
        if values.keys() & {"directory", "after", "case_sensitive"}:
            return {"ok": False, "error": "invalid_input", "message": "图检索不接受文件域参数。"}
        return search_graph(projects, **values)
    match = values.pop("match", "all")
    offset = values.pop("offset", 0)
    view = values.pop("view", "candidates")
    hits = values.pop("hits", "all")
    if values.keys() & {"under", "type", "revision"} or match != "all" or offset or view != "candidates" or hits != "all":
        return {"ok": False, "error": "invalid_input", "message": "文件检索不接受图域参数。"}
    return search_files(projects, **values)


def invoke(projects: Projects, tool: str, arguments: dict, *, browser_fields: bool = False) -> dict:
    spec = TOOLS.get(tool)
    if spec is None:
        return {"ok": False, "error": "invalid_input", "message": "未知工具。"}
    model, _, function = spec
    try:
        values = model.model_validate(arguments).model_dump(by_alias=True, exclude_unset=True)
    except ValidationError as exc:
        error = exc.errors(include_input=False, include_url=False)[0]
        location = error["loc"]
        prefix = ".".join(str(part) for part in location)[:128]
        result = {"ok": False, "error": "invalid_input", "message": f"{prefix}: {error['msg']}"[:320]}
        if tool == "graph_edit":
            result["committed"] = False
            if len(location) > 1 and location[0] == "changes" and isinstance(location[1], int):
                result["operation"] = location[1]
        return result
    if browser_fields and tool == "graph_project":
        values["card_aliases"] = True
    if browser_fields and tool == "graph_inspect":
        values["browser_fields"] = True
    return _search(projects, values) if function is None else function(projects, **values)
