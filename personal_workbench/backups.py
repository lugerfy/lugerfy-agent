from datetime import datetime
from pathlib import Path
import shutil
import sqlite3
import tempfile
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from starlette.background import BackgroundTask

from .store import Store, skill_files, write_skills
from .dispatch import TABLES as DISPATCH_TABLES, files_under, member
from .sync import TABLES as SYNC_TABLES
from .orbit import TABLES as ORBIT_TABLES

DB_FILENAME = "workbench.sqlite3"
DB_LIMIT = 1024 * 1024 * 1024
REQUIRED_TABLES = {
    "tasks", "documents", "sources", "messages", "drafts", "events",
    "archives", "jobs", "memories", "skills", "skill_versions",
}


class BackupError(ValueError):
    pass


def cleanup_task(path):
    return BackgroundTask(shutil.rmtree, path.parent, ignore_errors=True)


def create(store):
    root = Path(tempfile.mkdtemp(prefix=".backup-", dir=store.directory))
    snapshot = root / DB_FILENAME
    archive = root / "workbench-backup.zip"
    try:
        source = sqlite3.connect(store.path)
        try:
            target = sqlite3.connect(snapshot)
            try:
                source.backup(target)
            finally:
                target.close()
        finally:
            source.close()
        if snapshot.stat().st_size > DB_LIMIT:
            raise BackupError("数据库已超过网页备份上限 1 GiB，请先停止应用再手动复制数据目录。")
        with ZipFile(archive, "w", ZIP_DEFLATED) as bundle, Store(root).connect() as db:
            bundle.write(snapshot, DB_FILENAME)
            for filename, content in skill_files(db).items():
                bundle.writestr(filename, content)
            tables = {name for name, in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            if "dispatch_workspaces" in tables:
                total = snapshot.stat().st_size
                for task_id, in db.execute("SELECT task_id FROM dispatch_workspaces"):
                    for name, path in files_under(store.directory / "workspaces" / f"WK-{task_id}"):
                        total += path.stat().st_size
                        if total > DB_LIMIT:
                            raise BackupError("工作台和工作区文件超过网页备份上限 1 GiB。")
                        bundle.write(path, f"workspaces/WK-{task_id}/{name}")
        snapshot.unlink()
        return archive
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise


def verify_database(path):
    uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
    db = sqlite3.connect(uri, uri=True)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        tables = {name for name, in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        executable_objects = db.execute("SELECT 1 FROM sqlite_schema WHERE type IN ('trigger','view')").fetchone()
        if version not in (1, 2) or tables not in (REQUIRED_TABLES, REQUIRED_TABLES | SYNC_TABLES, REQUIRED_TABLES | SYNC_TABLES | DISPATCH_TABLES,
                                                    REQUIRED_TABLES | SYNC_TABLES | DISPATCH_TABLES | ORBIT_TABLES) or executable_objects:
            raise BackupError("备份不是兼容的工作台数据库。")
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise BackupError("备份数据库校验失败。")
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise BackupError("备份数据库包含无效的资料关联。")
    finally:
        db.close()


def restore(store, upload):
    upload.seek(0, 2)
    if upload.tell() > DB_LIMIT:
        raise BackupError("网页恢复支持的备份包上限为 1 GiB。")
    upload.seek(0)
    label = datetime.now().strftime("restore-%Y%m%d-%H%M%S-")
    workspace = store.directory.parent / "workbench-restores"
    workspace.mkdir(parents=True, exist_ok=True)
    target = Path(tempfile.mkdtemp(prefix=label, dir=workspace))
    try:
        with ZipFile(upload) as bundle:
            matches = [member for member in bundle.infolist() if member.filename == DB_FILENAME]
            if len(matches) != 1 or not 0 < matches[0].file_size <= DB_LIMIT:
                raise BackupError("备份包需要包含一份有效的工作台数据库。")
            with bundle.open(matches[0]) as source, (target / DB_FILENAME).open("wb") as destination:
                shutil.copyfileobj(source, destination, 1024 * 1024)
        verify_database(target / DB_FILENAME)
        restored = Store(target)
        with restored.connect() as db, ZipFile(upload) as bundle:
            if db.execute("SELECT 1 FROM sqlite_schema WHERE name='dispatch_workspaces'").fetchone():
                tasks = {f"WK-{task_id}" for task_id, in db.execute("SELECT task_id FROM dispatch_workspaces")}
                total = (target / DB_FILENAME).stat().st_size
                unique = set()
                for entry in bundle.infolist():
                    if not entry.filename.startswith("workspaces/"):
                        continue
                    parts = entry.filename.split("/", 2)
                    mode = entry.external_attr >> 16
                    if (len(parts) != 3 or parts[1] not in tasks or entry.is_dir() or
                        (mode & 0o170000) == 0o120000 or entry.filename.casefold() in unique):
                        raise BackupError("备份中的工作区路径无效。")
                    unique.add(entry.filename.casefold())
                    total += entry.file_size
                    if total > DB_LIMIT:
                        raise BackupError("备份工作区文件超过上限。")
                    destination = member(target / "workspaces" / parts[1], parts[2])
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(entry) as source, destination.open("wb") as output:
                        shutil.copyfileobj(source, output, 1024 * 1024)
        write_skills(restored)
    except (BadZipFile, RuntimeError, sqlite3.Error, OSError, ValueError) as exc:
        shutil.rmtree(target, ignore_errors=True)
        if isinstance(exc, BackupError):
            raise
        raise BackupError("备份无法读取或校验，请选择有效的工作台备份 ZIP。") from exc
    return target
