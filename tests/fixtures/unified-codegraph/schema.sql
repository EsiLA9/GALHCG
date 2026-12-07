PRAGMA foreign_keys=ON;
CREATE TABLE projects (
  project_id TEXT PRIMARY KEY,
  root TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  excludes_json TEXT NOT NULL DEFAULT '[]',
  revision INTEGER NOT NULL DEFAULT 0 CHECK(revision>=0)
);
CREATE TABLE nodes (
  node_id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
  type TEXT NOT NULL CHECK(type IN ('Module','Concept')),
  name TEXT NOT NULL,
  name_key TEXT NOT NULL,
  parent_id INTEGER,
  summary TEXT NOT NULL,
  aliases_json TEXT NOT NULL DEFAULT '[]',
  reviewed_at TEXT,
  UNIQUE(project_id,node_id), UNIQUE(project_id,name_key),
  CHECK(parent_id IS NOT node_id),
  CHECK(type='Module' OR parent_id IS NOT NULL),
  CHECK(type='Concept' OR reviewed_at IS NULL),
  FOREIGN KEY(project_id,parent_id) REFERENCES nodes(project_id,node_id) ON DELETE CASCADE
);
CREATE INDEX nodes_parent ON nodes(project_id,parent_id,name_key);
CREATE TABLE relations (
  project_id TEXT NOT NULL,
  source_id INTEGER NOT NULL,
  relation TEXT NOT NULL CHECK(relation IN ('depends_on','related_to')),
  target_id INTEGER NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(project_id,source_id,relation,target_id),
  CHECK(source_id<>target_id),
  CHECK(relation<>'related_to' OR source_id<target_id),
  FOREIGN KEY(project_id,source_id) REFERENCES nodes(project_id,node_id) ON DELETE CASCADE,
  FOREIGN KEY(project_id,target_id) REFERENCES nodes(project_id,node_id) ON DELETE CASCADE
);
CREATE INDEX relations_target ON relations(project_id,target_id,relation);
CREATE TABLE sources (
  project_id TEXT NOT NULL,
  node_id INTEGER NOT NULL,
  path TEXT NOT NULL,
  roles_json TEXT NOT NULL,
  symbols_json TEXT NOT NULL DEFAULT '[]',
  note TEXT NOT NULL DEFAULT '',
  review_digest TEXT,
  PRIMARY KEY(project_id,node_id,path),
  FOREIGN KEY(project_id,node_id) REFERENCES nodes(project_id,node_id) ON DELETE CASCADE
);
CREATE INDEX sources_path ON sources(project_id,path,node_id);
PRAGMA user_version=1;
