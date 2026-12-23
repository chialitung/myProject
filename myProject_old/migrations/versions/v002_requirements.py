"""Independent product requirements, progress and directed relationships."""

from alembic import op

revision = "0002_requirements"
down_revision = "0001_board"


def upgrade():
    op.execute("""CREATE TABLE requirements(
      id TEXT PRIMARY KEY, project_id INTEGER NOT NULL DEFAULT 1 CHECK(project_id=1),
      module_id INTEGER NOT NULL, title TEXT NOT NULL, requester TEXT NOT NULL,
      proposed_at TEXT NOT NULL, description TEXT NOT NULL, status TEXT NOT NULL,
      target_version TEXT NOT NULL, reason TEXT NOT NULL,
      FOREIGN KEY(project_id,module_id) REFERENCES modules(project_id,legacy_id))""")
    op.execute("CREATE INDEX requirement_module ON requirements(module_id,status)")
    op.execute("""CREATE TABLE requirement_progress(
      owner TEXT NOT NULL REFERENCES requirements(id), id TEXT NOT NULL,
      date TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(owner,id))""")
    op.execute("""CREATE TABLE requirement_links(
      source TEXT NOT NULL REFERENCES requirements(id), target TEXT NOT NULL REFERENCES requirements(id),
      type TEXT NOT NULL, CHECK(source<>target), PRIMARY KEY(source,target,type))""")
