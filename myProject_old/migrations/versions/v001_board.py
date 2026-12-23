"""Initial schema for independently addressable board entities."""

from alembic import op

revision = "0001_board"
down_revision = None
branch_labels = None
depends_on = None

# Execute separately to preserve the surrounding BEGIN IMMEDIATE (not executescript).
DDL = """
CREATE TABLE projects (
 id INTEGER PRIMARY KEY CHECK(id=1), name TEXT NOT NULL, description TEXT, status TEXT,
 start_date TEXT,end_date TEXT, timezone TEXT NOT NULL,board_revision INTEGER NOT NULL,
 shape TEXT NOT NULL, legacy_extra TEXT NOT NULL, envelope TEXT NOT NULL
);
CREATE TABLE modules(
 project_id INTEGER NOT NULL REFERENCES projects(id), legacy_id INTEGER NOT NULL,
 position INTEGER NOT NULL, order_no INTEGER, name TEXT NOT NULL, note TEXT,code TEXT, source TEXT,func_count INTEGER,
 shape TEXT NOT NULL, legacy_extra TEXT NOT NULL, PRIMARY KEY(project_id,legacy_id)
);
CREATE TABLE stages(
 project_id INTEGER NOT NULL REFERENCES projects(id),legacy_id INTEGER NOT NULL,position INTEGER NOT NULL,
 module_id INTEGER NOT NULL,stage_key TEXT NOT NULL,name TEXT, seq INTEGER,plan_start TEXT,plan_end TEXT,
 actual_start TEXT,actual_end TEXT, status TEXT NOT NULL,progress NUMERIC CHECK(progress BETWEEN 0 AND 100),
 is_estimated INTEGER,next_action TEXT,note TEXT, shape TEXT NOT NULL,legacy_extra TEXT NOT NULL,
 PRIMARY KEY(project_id,legacy_id), FOREIGN KEY(project_id,module_id) REFERENCES modules(project_id,legacy_id)
);
CREATE TABLE records(
 project_id INTEGER NOT NULL REFERENCES projects(id),kind TEXT NOT NULL CHECK(kind IN ('task','risk','agenda')),
 legacy_id INTEGER NOT NULL,title TEXT,revision INTEGER NOT NULL,modified_at TEXT NOT NULL,
 PRIMARY KEY(project_id,kind,legacy_id)
);
CREATE TABLE tasks(
 project_id INTEGER NOT NULL,legacy_id INTEGER NOT NULL,kind TEXT NOT NULL DEFAULT 'task' CHECK(kind='task'),
 position INTEGER NOT NULL,stage_id INTEGER, detail TEXT, owner TEXT, plan_start TEXT,due_date TEXT,actual_date TEXT,
 result TEXT,status TEXT NOT NULL,order_no INTEGER, need_info INTEGER,shape TEXT NOT NULL,legacy_extra TEXT NOT NULL,
 PRIMARY KEY(project_id,legacy_id), FOREIGN KEY(project_id,kind,legacy_id) REFERENCES records(project_id,kind,legacy_id),
 FOREIGN KEY(project_id,stage_id) REFERENCES stages(project_id,legacy_id)
);
CREATE TABLE risks(
 project_id INTEGER NOT NULL,legacy_id INTEGER NOT NULL,kind TEXT NOT NULL DEFAULT 'risk' CHECK(kind='risk'),
 position INTEGER NOT NULL,module_id INTEGER,stage_id INTEGER,task_id INTEGER,description TEXT,action TEXT,owner TEXT,
 due TEXT,status TEXT NOT NULL,note TEXT,created_at TEXT,resolved_at TEXT,shape TEXT NOT NULL,legacy_extra TEXT NOT NULL,
 PRIMARY KEY(project_id,legacy_id),FOREIGN KEY(project_id,kind,legacy_id) REFERENCES records(project_id,kind,legacy_id),
 FOREIGN KEY(project_id,module_id) REFERENCES modules(project_id,legacy_id),
 FOREIGN KEY(project_id,stage_id) REFERENCES stages(project_id,legacy_id),
 FOREIGN KEY(project_id,task_id) REFERENCES tasks(project_id,legacy_id)
);
CREATE TABLE agenda(
 project_id INTEGER NOT NULL,legacy_id INTEGER NOT NULL,kind TEXT NOT NULL DEFAULT 'agenda' CHECK(kind='agenda'),
 position INTEGER NOT NULL,type TEXT NOT NULL,detail TEXT,status TEXT NOT NULL,owner TEXT,created_at TEXT,done_date TEXT,
 conclusion TEXT,completion_task_id INTEGER,completion_task_pending INTEGER,
 shape TEXT NOT NULL,legacy_extra TEXT NOT NULL,
 PRIMARY KEY(project_id,legacy_id), FOREIGN KEY(project_id,kind,legacy_id) REFERENCES records(project_id,kind,legacy_id),
 FOREIGN KEY(project_id,completion_task_id) REFERENCES tasks(project_id,legacy_id)
);
CREATE TABLE agenda_tasks(
 project_id INTEGER NOT NULL,agenda_id INTEGER NOT NULL,task_id INTEGER NOT NULL,position INTEGER NOT NULL,
 PRIMARY KEY(project_id,agenda_id,task_id),FOREIGN KEY(project_id,agenda_id) REFERENCES agenda(project_id,legacy_id),
 FOREIGN KEY(project_id,task_id) REFERENCES tasks(project_id,legacy_id)
);
CREATE TABLE agenda_risks(
 project_id INTEGER NOT NULL,agenda_id INTEGER NOT NULL,risk_id INTEGER NOT NULL,position INTEGER NOT NULL,
 PRIMARY KEY(project_id,agenda_id,risk_id),FOREIGN KEY(project_id,agenda_id) REFERENCES agenda(project_id,legacy_id),
 FOREIGN KEY(project_id,risk_id) REFERENCES risks(project_id,legacy_id)
);
CREATE TABLE progress_entries(
 project_id INTEGER NOT NULL,kind TEXT NOT NULL,owner_id INTEGER NOT NULL,progress_id TEXT NOT NULL,
 position INTEGER NOT NULL,date TEXT,body TEXT NOT NULL,created_seq INTEGER,
 shape TEXT NOT NULL,legacy_extra TEXT NOT NULL,PRIMARY KEY(project_id,kind,owner_id,progress_id),
 FOREIGN KEY(project_id,kind,owner_id) REFERENCES records(project_id,kind,legacy_id)
);
CREATE TABLE progress_record_links(
 project_id INTEGER NOT NULL,kind TEXT NOT NULL,legacy_id INTEGER NOT NULL,
 source_kind TEXT NOT NULL,source_id INTEGER NOT NULL,progress_id TEXT NOT NULL,legacy_extra TEXT NOT NULL,
 PRIMARY KEY(project_id,kind,legacy_id), FOREIGN KEY(project_id,kind,legacy_id) REFERENCES records(project_id,kind,legacy_id),
 FOREIGN KEY(project_id,source_kind,source_id,progress_id) REFERENCES progress_entries(project_id,kind,owner_id,progress_id)
);
CREATE TABLE record_links(
 project_id INTEGER NOT NULL,from_kind TEXT NOT NULL,from_id INTEGER NOT NULL,to_kind TEXT NOT NULL,to_id INTEGER NOT NULL,
 position INTEGER NOT NULL,type TEXT NOT NULL CHECK(type IN ('next','depends','progress','related')),
 progress_id TEXT,signature TEXT NOT NULL,legacy_extra TEXT NOT NULL,PRIMARY KEY(project_id,signature),
 CHECK (from_kind<>to_kind OR from_id<>to_id),CHECK ((type='progress')=(progress_id IS NOT NULL)),
 FOREIGN KEY(project_id,from_kind,from_id) REFERENCES records(project_id,kind,legacy_id),
 FOREIGN KEY(project_id,to_kind,to_id) REFERENCES records(project_id,kind,legacy_id),
 FOREIGN KEY(project_id,from_kind,from_id,progress_id) REFERENCES progress_entries(project_id,kind,owner_id,progress_id)
);
CREATE TABLE audit_events(
 project_id INTEGER NOT NULL REFERENCES projects(id),revision INTEGER NOT NULL,at_utc TEXT NOT NULL,
 actor TEXT NOT NULL,action TEXT NOT NULL,changes TEXT NOT NULL,PRIMARY KEY(project_id,revision)
);
CREATE TABLE import_runs(
 project_id INTEGER NOT NULL REFERENCES projects(id),revision INTEGER NOT NULL,source_sha256 TEXT NOT NULL,
 normalized_sha256 TEXT NOT NULL,source_exported_at TEXT,adapter TEXT NOT NULL,counts TEXT NOT NULL,
 PRIMARY KEY(project_id,revision)
);
CREATE TABLE idempotency_keys(
 project_id INTEGER NOT NULL REFERENCES projects(id),request_key TEXT NOT NULL,request_digest TEXT NOT NULL,
 committed_revision INTEGER NOT NULL,id_map TEXT NOT NULL,created_utc TEXT NOT NULL,PRIMARY KEY(project_id,request_key)
);
CREATE TABLE sequences(
 kind TEXT PRIMARY KEY,next_id INTEGER NOT NULL
);
CREATE INDEX stages_order ON stages(project_id,module_id,seq);
CREATE INDEX stages_due ON stages(project_id,status,plan_end);
CREATE INDEX tasks_due ON tasks(project_id,status,due_date);
CREATE INDEX tasks_start ON tasks(project_id,status,plan_start);
CREATE INDEX risks_due ON risks(project_id,status,due);
CREATE INDEX agenda_done ON agenda(project_id,status,done_date);
CREATE INDEX record_sources ON record_links(project_id,from_kind,from_id);
CREATE INDEX record_targets ON record_links(project_id,to_kind,to_id);
CREATE INDEX progress_dates ON progress_entries(project_id,kind,owner_id,date);
CREATE INDEX import_digest ON import_runs(project_id,normalized_sha256);
"""


def upgrade():
    for statement in DDL.split(";"):
        if statement.strip():
            op.get_bind().exec_driver_sql(statement)


def downgrade():
    raise RuntimeError("为保护项目数据，请使用已验证的备份恢复到旧版。")
