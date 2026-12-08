from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3
import unicodedata

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, brief TEXT NOT NULL,
    business_type TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
    filename TEXT NOT NULL, data BLOB NOT NULL, status TEXT NOT NULL,
    error TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
    locator TEXT NOT NULL, text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
    role TEXT NOT NULL, content TEXT NOT NULL, sources TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS drafts (
    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
    version INTEGER NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL,
    created_at TEXT NOT NULL, source_message_id INTEGER REFERENCES messages(id), UNIQUE(task_id, version)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
    kind TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS archives (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(id), draft_id INTEGER REFERENCES drafts(id),
    summary TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
    kind TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL, error TEXT,
    created_at TEXT NOT NULL, finished_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_job ON jobs(task_id)
WHERE status IN ('queued', 'running');
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL,
    business_type TEXT NOT NULL, content TEXT NOT NULL, status TEXT NOT NULL,
    source_task_id INTEGER REFERENCES tasks(id), created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS skills (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL,
    business_type TEXT NOT NULL, content TEXT NOT NULL, enabled INTEGER NOT NULL,
    version INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS skill_versions (
    skill_id INTEGER NOT NULL REFERENCES skills(id), version INTEGER NOT NULL,
    title TEXT NOT NULL, description TEXT NOT NULL, business_type TEXT NOT NULL,
    content TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (skill_id, version)
);
CREATE INDEX IF NOT EXISTS documents_for_task ON documents(task_id, id);
CREATE INDEX IF NOT EXISTS sources_for_document ON sources(document_id, id);
CREATE INDEX IF NOT EXISTS messages_for_task ON messages(task_id, id);
CREATE INDEX IF NOT EXISTS events_for_task ON events(task_id, id);
CREATE INDEX IF NOT EXISTS jobs_for_task ON jobs(task_id, id);
"""

SKILL_FIELDS = ("title", "description", "business_type", "content")
SOURCES_SELECT = """
SELECT s.id, s.document_id, d.filename, s.locator, s.text FROM sources s
JOIN documents d ON d.id = s.document_id
"""


def now():
    return datetime.now(timezone.utc).isoformat()


def row(db, query, args=()):
    result = db.execute(query, args).fetchone()
    return dict(result) if result is not None else None


def rows(db, query, args=()):
    return [dict(result) for result in db.execute(query, args)]


class Store:
    def __init__(self, directory: Path):
        self.directory = directory
        self.path = directory / "workbench.sqlite3"

    @contextmanager
    def connect(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def initialize(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, 2):
                raise RuntimeError("工作台数据库版本不兼容。")
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            columns = {column["name"] for column in db.execute("PRAGMA table_info(drafts)")}
            if "source_message_id" not in columns:
                db.execute("ALTER TABLE drafts ADD COLUMN source_message_id INTEGER REFERENCES messages(id)")
            db.execute("PRAGMA user_version=2")
            if not db.execute("SELECT 1 FROM skills LIMIT 1").fetchone():
                add_skill(db, {
                    "title": "业务方向梳理",
                    "description": "让业务要求和零散材料快速形成一份方向稿。",
                    "business_type": "通用",
                    "content": (
                        "先用一句话明确业务目标和预期交付。"
                        "\n\n按「关键事实、建议方向、待确认事项、下一步」组织内容。"
                        "\n\n事实附材料出处，遇到互相矛盾的材料时列出差异及待核实点。"
                    ),
                    "enabled": True,
                })
            for job_id, task_id in db.execute(
                "SELECT id, task_id FROM jobs WHERE status='running'"
            ).fetchall():
                db.execute(
                    "UPDATE jobs SET status='failed', error=?, finished_at=? WHERE id=?",
                    ("上次生成因服务停止而中断，可以重试。", now(), job_id),
                )
                event(db, task_id, "run_failed", "上次生成因服务停止而中断。")
            db.commit()
        finally:
            db.close()


def event(db, task_id, kind, detail):
    db.execute(
        "INSERT INTO events(task_id,kind,detail,created_at) VALUES(?,?,?,?)",
        (task_id, kind, detail, now()),
    )
    db.execute("UPDATE tasks SET updated_at=? WHERE id=?", (now(), task_id))


def save_draft(db, task_id, title, content, source_message_id=None):
    version = db.execute(
        "SELECT COALESCE(MAX(version), 0) + 1 FROM drafts WHERE task_id=?", (task_id,)
    ).fetchone()[0]
    draft_id = db.execute(
        """INSERT INTO drafts(task_id,version,title,content,created_at,source_message_id)
        VALUES(?,?,?,?,?,?)""",
        (task_id, version, title, content, now(), source_message_id),
    ).lastrowid
    event(db, task_id, "draft_saved", f"保存方向稿第 {version} 版")
    return row(db, "SELECT * FROM drafts WHERE id=?", (draft_id,))


def add_skill(db, fields):
    skill_id = db.execute(
        """INSERT INTO skills(title,description,business_type,content,enabled,version,created_at)
        VALUES(?,?,?,?,?,1,?)""",
        (*(fields[key] for key in SKILL_FIELDS), fields["enabled"], now()),
    ).lastrowid
    save_skill_version(db, skill_id)
    return skill_view(db, skill_id)


def save_skill_version(db, skill_id):
    db.execute(
        """INSERT INTO skill_versions(skill_id,version,title,description,business_type,content,created_at)
        SELECT id,version,title,description,business_type,content,? FROM skills WHERE id=?""",
        (now(), skill_id),
    )


def skill_view(db, skill_id):
    skill = row(db, "SELECT * FROM skills WHERE id=?", (skill_id,))
    if skill is not None:
        skill["enabled"] = bool(skill["enabled"])
        skill["versions"] = rows(
            db, "SELECT * FROM skill_versions WHERE skill_id=? ORDER BY version DESC", (skill_id,)
        )
    return skill


def terms(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    result = set(re.findall(r"[a-z0-9_]+", normalized))
    for segment in re.findall(r"[\u3400-\u9fff]+", normalized):
        result.update(segment[index:index + 2] for index in range(len(segment) - 1))
        if len(segment) == 1:
            result.add(segment)
    return result


def document_sources(db, task_id):
    return rows(db, SOURCES_SELECT + " WHERE d.task_id=? AND d.status='ready' ORDER BY s.id", (task_id,))


def select_sources(doc_sources, query, limit=12):
    if not doc_sources:
        return []
    query_terms = terms(query)
    ranked = sorted(
        doc_sources,
        key=lambda source: (-len(query_terms & terms(source["text"] + " " + source["filename"])), source["id"]),
    )
    best_per_document = {}
    for source in ranked:
        best_per_document.setdefault(source["document_id"], source)
    selected = list(best_per_document.values())[: min(limit // 2, len(best_per_document))]
    selected_ids = {item["id"] for item in selected}
    selected.extend(source for source in ranked if source["id"] not in selected_ids)
    return selected[:limit]


def suggestions(db, task):
    scope = task["business_type"]
    query_terms = terms(task["title"] + " " + task["brief"])

    def weight(item):
        overlap = len(query_terms & terms(item["title"] + " " + item["content"][:600]))
        if item["business_type"] == scope and scope != "通用":
            return 1000 + overlap
        if item["business_type"] == "通用":
            if item.get("kind") == "preference" and item.get("source_task_id") is None:
                return 1 + overlap
            return overlap
        return -1

    memories = rows(db, "SELECT * FROM memories WHERE status='approved' ORDER BY id DESC")
    skills = rows(db, "SELECT * FROM skills WHERE enabled=1 ORDER BY id DESC")
    valid_memories = [item for item in memories if weight(item) > 0]
    valid_skills = [item for item in skills if weight(item) >= 0]
    for skill in valid_skills:
        skill["enabled"] = True
        skill["versions"] = []
    return {
        "memories": sorted(valid_memories, key=weight, reverse=True)[:3],
        "skills": sorted(valid_skills, key=weight, reverse=True)[:3],
    }


def skill_markdown(skill):
    enabled = "启用" if skill["enabled"] else "停用"
    return (
        f'# {skill["title"]}\n\n'
        f'- 适用业务：{skill["business_type"]}\n'
        f'- 版本：{skill["version"]}\n'
        f'- 状态：{enabled}\n\n'
        f'{skill["description"]}\n\n## 步骤与输出\n\n{skill["content"]}\n'
    )


def skill_files(db):
    index = ["# 技能库", "", "通过工作台的「技能」页面编辑、启停和导出技能。", ""]
    files = {}
    for skill in rows(db, "SELECT * FROM skills ORDER BY id"):
        skill_id = skill["id"]
        if type(skill_id) is not int or skill_id <= 0:
            raise ValueError("技能编号无效。")
        name = f"skills/skill-{skill_id}/SKILL.md"
        index.append(f'- [{skill["title"].replace("[", "［").replace("]", "］")}]({name}) · 第 {skill["version"]} 版')
        files[name] = skill_markdown(skill)
    return {"SKILL.md": "\n".join(index) + "\n", **files}


def write_skills(store):
    with store.connect(write=True) as db:
        for name, content in skill_files(db).items():
            path = store.directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(content, encoding="utf-8")
            temp.replace(path)
