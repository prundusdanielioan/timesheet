import os
import sqlite3
from datetime import date
from db import DB_PATH

KEEP_DAILY_COPIES = 30
BACKUP_PREFIX = "timesheet-"


def get_backup_dir():
    explicit_dir = os.getenv("BACKUP_DIR")
    if explicit_dir:
        return explicit_dir
    export_dir = os.getenv("LOCAL_EXPORT_DIR")
    return os.path.join(export_dir, "timesheet-backups") if export_dir else None


def backup_database():
    """Write today's copy of the database; returns its path, or None when no backup folder is configured."""
    backup_dir = get_backup_dir()
    if not backup_dir:
        return None
    os.makedirs(backup_dir, exist_ok=True)

    target_path = os.path.join(backup_dir, f"{BACKUP_PREFIX}{date.today().isoformat()}.db")
    # Written beside the target and renamed, so OneDrive never uploads a half-written file.
    tmp_path = target_path + ".tmp"
    source = sqlite3.connect(DB_PATH)
    try:
        dest = sqlite3.connect(tmp_path)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()
    os.replace(tmp_path, target_path)

    _prune_old_copies(backup_dir)
    return target_path


def _prune_old_copies(backup_dir):
    copies = sorted(
        name for name in os.listdir(backup_dir)
        if name.startswith(BACKUP_PREFIX) and name.endswith(".db")
    )
    for name in copies[:-KEEP_DAILY_COPIES]:
        os.remove(os.path.join(backup_dir, name))
