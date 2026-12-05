#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rollback for the WorkBuddy snapshot import.

Restores workbuddy.db from the newest backup produced by the import
script, and restores the 6 identity/memory files captured before the
import. Imported projects/ directories are intentionally left in
place (they are new, non-conflicting directories).
"""
import sys
import shutil
import sqlite3
import time
from pathlib import Path

ROOT = Path.home() / ".workbuddy"
DB = ROOT / "workbuddy.db"
BAK_DIR = ROOT / "migrator-backups-wb"


def log(msg):
    print(msg, flush=True)


def die(msg):
    print("[FATAL] " + msg, flush=True)
    raise SystemExit(2)


def main():
    if len(sys.argv) < 2:
        die("usage: rollback_import.py <pre-import-backup-dir>")
    snap = Path(sys.argv[1]).resolve()
    if not (snap / "files").is_dir():
        die("pre-import backup not found: " + str(snap))

    # 1. Exclusive lock check: the client must be fully closed.
    if DB.is_file():
        con = sqlite3.connect(str(DB), timeout=1)
        try:
            con.execute("BEGIN EXCLUSIVE")
            con.rollback()
        except sqlite3.Error as exc:
            die("database is locked - fully quit WorkBuddy (incl. tray): " + str(exc))
        finally:
            con.close()
        log("[lock] OK - no active writer")

    # 2. Locate the newest db backup written by the import script.
    baks = sorted(BAK_DIR.glob("workbuddy.db.bak-before-import-*"),
                  key=lambda p: p.stat().st_mtime) if BAK_DIR.is_dir() else []
    if not baks:
        die("no db backup found in " + str(BAK_DIR) + " - cannot roll back")
    bak = baks[-1]
    log("[db] using backup: %s (%d bytes)" % (bak.name, bak.stat().st_size))
    shutil.copy2(bak, DB)
    log("[db] restored workbuddy.db (%d bytes)" % DB.stat().st_size)

    # 3. Move stale WAL/SHM aside so SQLite reads the restored db file.
    for ext in ("-wal", "-shm"):
        p = Path(str(DB) + ext)
        if p.exists():
            dst = Path(str(DB) + ext + ".pre-rollback")
            if dst.exists():
                dst = Path(str(DB) + ext + ".pre-rollback-" + time.strftime("%H%M%S"))
            shutil.move(str(p), str(dst))
            log("[db] moved aside %s -> %s" % (p.name, dst.name))

    # 4. Restore the 6 overwritten identity/memory files.
    n = 0
    for src in sorted((snap / "files").rglob("*")):
        if not src.is_file():
            continue
        rel = src.relative_to(snap / "files")
        dst = ROOT / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        n += 1
        log("[file] restored " + str(rel))
    log("[file] restored %d files" % n)

    # 5. Verify the restored db is readable; report counts.
    try:
        con = sqlite3.connect("file:%s?mode=ro" % DB.as_posix(), uri=True)
        total = con.execute("select count(*) from sessions").fetchone()[0]
        visible = con.execute(
            "select count(*) from sessions where deleted_at is null").fetchone()[0]
        con.close()
        log("[verify] sessions=%d visible=%d (pre-import baseline: 2 / 1)" % (total, visible))
    except Exception as exc:
        log("[verify] db read check failed: " + str(exc))

    log("RESULT: rollback complete. Restart WorkBuddy.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
