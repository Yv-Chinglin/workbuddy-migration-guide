#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy 导入脚本 v1.0 —— 把前期准备产出的快照包导入目标端 WorkBuddy。

设计纪律（与 references/migration-playbook.md 一致）:
  * 默认只出计划（dry-run）,必须显式 --apply 才写入;
  * 写入前强制备份目标 db（在线备份接口）,失败即停;
  * 不整库覆盖,只按表 insert or replace,改写 user_id / device_id;
  * 不导入属于目标环境自身状态的表;
  * 不碰 deleted_at,不擅自造用户 ID;
  * 每一步打印可核对数字。

用法:
  # 1. 计划（只读,默认）
  python import_workbuddy.py --snapshot <zip> --workspace-memory <zip> --dry-run

  # 2. 执行（目标端 WorkBuddy 必须完全退出,含托盘）
  python import_workbuddy.py --snapshot <zip> --workspace-memory <zip> --apply \
      --source-uid <SOURCE_UID>

  # 3. 路径映射（目标端工作区根不同才用）:
  #    --cwd-old "<SOURCE_WS_ROOT>" --cwd-new "C:/Users/me/WorkBuddy"

环境变量:
  WORKBUDDY_CONFIG_DIR  覆盖目标数据根（默认 ~/.workbuddy,国内版）

退出码: 0 成功 / 1 有失败 / 2 前置条件不满足（未 apply 时计划输出也算 0）
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile
from pathlib import Path

# 源端实测数字（来自 2026-12-02 前期准备报告,用于 before/after 核对）
EXPECTED = {
    "sessions": 56,
    "sessions_visible": 51,
    "workspaces": 56,
    "session_usage": 50,
    "spaces": 0,
    "space_folders": 0,
}

# 只导入这些表;其余属于目标环境自身状态,禁止覆盖
IMPORT_TABLES = ("sessions", "workspaces", "session_usage", "spaces", "space_folders")
FORBIDDEN_TABLES = (
    "__workbuddy_drizzle_migrations", "migration_meta",
    "local_skills", "skill_sync_meta", "cloud_sync_ledger",
)


def log(msg: str) -> None:
    print(msg, flush=True)


def die(msg: str, code: int = 2) -> None:
    print(f"[FATAL] {msg}", file=sys.stderr, flush=True)
    raise SystemExit(code)


def compress_workspace_path(cwd: str) -> str:
    """按 app 内 normalizeWorkspacePathBase + compressWorkspacePathName 复刻。
    源文件: @genie/agent-harness 与 cli,两处实现一致。
    """
    s = re.sub(r"[/\\:]", "-", cwd)
    s = s.strip("-")
    s = re.sub(r"-+", "-", s)
    if len(s.encode("utf-8")) <= 255:
        return s
    # 超长截断至 180 字节（按码点边界）+ djb2 base36 后缀
    cut, n = "", 0
    for ch in s:
        b = len(ch.encode("utf-8"))
        if n + b > 180:
            break
        cut += ch
        n += b
    h = 5381
    for ch in s:
        h = (h * 33 + ord(ch)) & 0xFFFFFFFFFFFFFFFF
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    suffix = ""
    while h:
        h, r = divmod(h, 36)
        suffix = digits[r] + suffix
    return f"{cut}-{suffix or '0'}"


def target_root() -> Path:
    env = os.environ.get("WORKBUDDY_CONFIG_DIR")
    return Path(env).expanduser() if env else Path.home() / ".workbuddy"


def detect_user_id(root: Path, db: Path) -> tuple[str, str]:
    """返回 (目标 user_id, 目标 device_id)"""
    uid = None
    m = re.match(r"user-([0-9a-fA-F-]{36})-personal", " ".join(
        p.name for p in root.glob("user-*-personal") if p.is_dir()))
    if m:
        uid = m.group(1)
    for p in root.glob("memory/*_memory.md"):
        m = re.match(r"(.+)_memory\.md$", p.name)
        if m:
            uid = m.group(1)
            break
    dev_file = root / "device-id"
    dev = dev_file.read_text(encoding="utf-8").strip() if dev_file.is_file() else ""
    if not uid and db.is_file():
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            uid = con.execute(
                "select user_id from sessions where user_id is not null limit 1"
            ).fetchone()[0]
        finally:
            con.close()
    return uid or "", dev


def table_columns(con: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]


def db_counts(db: Path) -> dict:
    if not db.is_file():
        return {}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    out = {}
    try:
        for t in IMPORT_TABLES:
            try:
                out[t] = con.execute(f'select count(*) from "{t}"').fetchone()[0]
            except sqlite3.Error:
                out[t] = None
        try:
            out["sessions_visible"] = con.execute(
                "select count(*) from sessions where deleted_at is null"
            ).fetchone()[0]
        except sqlite3.Error:
            pass
    finally:
        con.close()
    return out


def assert_no_writer(db: Path) -> None:
    """独占锁测试:拿不到锁说明 WorkBuddy 仍在运行,必须退出。"""
    if not db.is_file():
        return
    con = sqlite3.connect(str(db), timeout=1)
    try:
        con.execute("BEGIN EXCLUSIVE")
        con.rollback()
    except sqlite3.Error:
        die("目标 db 被占用 —— 完全退出 WorkBuddy（含托盘进程）后重试")
    finally:
        con.close()


def backup_db(db: Path, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dst = out_dir / f"workbuddy.db.bak-before-import-{stamp}"
    src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    tgt = sqlite3.connect(dst)
    try:
        src.backup(tgt)
    finally:
        tgt.close()
        src.close()
    return dst


def copy_zip_prefix(z: zipfile.ZipFile, prefix: str, dst_root: Path,
                    rewrite: callable | None = None) -> int:
    """解压 zip 中 prefix 下的文件到 dst_root,返回文件数。
    rewrite 接收完整相对路径（而非仅第一段）,返回改写后的相对路径。
    """
    n = 0
    for info in z.infolist():
        if info.is_dir() or not info.filename.startswith(prefix):
            continue
        rel = info.filename[len(prefix):].lstrip("/")
        if not rel or ".." in rel.split("/"):
            continue
        if rewrite:
            rel = rewrite(rel)
        out = dst_root / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        with z.open(info) as src, open(out, "wb") as tgt:
            shutil.copyfileobj(src, tgt)
        n += 1
    return n


def main() -> int:
    ap = argparse.ArgumentParser(description="WorkBuddy 快照导入(默认只出计划)")
    ap.add_argument("--snapshot", required=True, help="workbuddy-state-*.zip")
    ap.add_argument("--workspace-memory", help="workspace-memory-*.zip（可选但强烈建议）")
    ap.add_argument("--source-uid", help="源 user_id;省略则从快照 MANIFEST/包内推断")
    ap.add_argument("--cwd-old", help="源工作区根前缀,如 <SOURCE_WS_ROOT>")
    ap.add_argument("--cwd-new", help="目标工作区根前缀,如 C:/Users/me/WorkBuddy")
    ap.add_argument("--dry-run", action="store_true", help="只出计划(默认行为)")
    ap.add_argument("--apply", action="store_true", help="真正写入;会强制备份")
    ap.add_argument("--backup-dir", help="备份目录,默认 <root>/migrator-backups-wb")
    args = ap.parse_args()

    if args.apply and args.dry_run:
        die("--apply 与 --dry-run 互斥")

    snap = Path(args.snapshot).expanduser().resolve()
    if not snap.is_file():
        die(f"快照不存在: {snap}")
    root = target_root()
    db = root / "workbuddy.db"
    log(f"目标数据根 : {root}")
    log(f"目标 db     : {db if db.is_file() else '(不存在)'}")

    # --- 快照自检 + MANIFEST ---
    with zipfile.ZipFile(snap) as z:
        bad = z.testzip()
        if bad:
            die(f"快照损坏: {bad}")
        names = z.namelist()
        if "MANIFEST.json" not in names:
            die("快照缺少 MANIFEST.json,不是本工具产物")
        manifest = json.loads(z.read("MANIFEST.json"))
        db_stats = manifest.get("database", {})
        log(f"快照自检   : {len(names)} 条目,损坏无")
        log(f"快照 db    : {db_stats}")
        if db_stats.get("sessions") != EXPECTED["sessions"]:
            log(f"[警告] 快照 sessions={db_stats.get('sessions')} != 预期 {EXPECTED['sessions']},请人工确认后继续")
        if "workbuddy.db" not in names:
            die("快照缺少 workbuddy.db")

    src_uid = args.source_uid or ""
    if not src_uid:
        m = re.search(r"user-([0-9a-fA-F-]{36})-personal", " ".join(n for n in names))
        if m:
            src_uid = m.group(1)
    if not src_uid:
        die("无法推断源 user_id,请显式传 --source-uid")

    tgt_uid, tgt_dev = detect_user_id(root, db)
    if not tgt_uid:
        die("目标端未找到 user_id —— 先启动一次 WorkBuddy 完成登录,再退出")
    log(f"用户 ID    : {src_uid} -> {tgt_uid}")
    log(f"目标设备 ID: {tgt_dev or '(空)'}")
    if src_uid == tgt_uid:
        log("[提示] 源/目标 UID 相同,若是同一账号可省去 ID 改写,但仍会按表导入")

    # --- cwd 映射 ---
    old_prefix = args.cwd_old
    new_prefix = args.cwd_new
    if bool(old_prefix) != bool(new_prefix):
        die("--cwd-old 与 --cwd-new 必须同时给或同时不给")
    if not old_prefix:
        old_prefix = "<SOURCE_WS_ROOT>"
        new_prefix = old_prefix
        log("cwd 映射   : 保持原路径(推荐,正文目录名不变)")
    else:
        old_prefix = old_prefix.replace("\\", "/").rstrip("/")
        new_prefix = new_prefix.replace("\\", "/").rstrip("/")
        log(f"cwd 映射   : {old_prefix} -> {new_prefix}")

    def rewrite_project_dir(rel: str) -> str:
        head, sep, tail = rel.partition("/")
        if old_prefix == new_prefix:
            return rel
        # projects 目录名由压缩后的 cwd 生成:按压缩前缀替换
        old_h = compress_workspace_path(old_prefix)
        new_h = compress_workspace_path(new_prefix)
        if head.startswith(old_h):
            return new_h + head[len(old_h):] + sep + tail
        return rel

    before = db_counts(db)
    log(f"目标 db 现状: {before}")

    # --- 计划输出 ---
    log("-" * 62)
    log("执行计划:")
    log(f"  1. 备份目标 db -> {args.backup_dir or root / 'migrator-backups-wb'}")
    log("  2. 解包 projects/ 正文到 <root>/projects/（按 cwd 映射改名）")
    log(f"  3. 按表导入: {', '.join(IMPORT_TABLES)}")
    log(f"  4. 禁止导入: {', '.join(FORBIDDEN_TABLES)}")
    log("  5. 恢复记忆: 全局改名 / personal 目录 / 工作区 .workbuddy/memory")
    log("  6. 重建 spaces 提到的目录")
    log("-" * 62)

    if not args.apply:
        log("[DRY-RUN] 未写入任何数据。确认无误后加 --apply 执行。")
        return 0

    assert_no_writer(db)
    backup = backup_db(db, Path(args.backup_dir) if args.backup_dir else root / "migrator-backups-wb")
    log(f"[备份完成] {backup}")

    stage = Path(tempfile.mkdtemp(prefix="wb-import-"))
    try:
        # 1. 正文
        with zipfile.ZipFile(snap) as z:
            n_proj = copy_zip_prefix(z, "projects/", root / "projects", rewrite_project_dir)
        log(f"[正文] 写入 {n_proj} 个文件到 {root / 'projects'}")

        # 2. 按表导入
        # 快照内 workbuddy.db 既可能是裸 SQLite 文件, 也可能是内层 ZIP 封装;
        # 两种格式统一展开为 stage/workbuddy.db。
        src_db = stage / "workbuddy.db"
        with zipfile.ZipFile(snap) as z:
            raw = z.read("workbuddy.db")
        if raw[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(raw)) as iz:
                cand = [n for n in iz.namelist()
                        if n.lower().endswith(".db") and not n.lower().endswith("-wal")]
                if not cand:
                    die("内层 ZIP 中未找到 .db 文件")
                raw = iz.read(cand[0])
        if not raw.startswith(b"SQLite format 3"):
            die("快照内 workbuddy.db 不是有效 SQLite 文件")
        src_db.write_bytes(raw)
        log(f"[db] 源库展开: {len(raw)} 字节")
        scon = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
        tcon = sqlite3.connect(str(db))
        try:
            # 记录源会话 ID,用于导入后按 ID 核对（目标库可能已有会话,不能只看总数）
            src_ids = [r[0] for r in scon.execute("select id from sessions")]
            for t in IMPORT_TABLES:
                cols = table_columns(scon, t)
                tcols = table_columns(tcon, t)
                if not cols:
                    log(f"  [跳过] {t}: 源库无此表")
                    continue
                missing = [c for c in cols if c not in tcols]
                if missing:
                    die(f"目标库 {t} 缺列: {missing} —— schema 不兼容,停止")
                sql = (f'insert or replace into "{t}" '
                       f'({",".join(chr(34) + c + chr(34) for c in cols)}) '
                       f'values ({",".join("?" * len(cols))})')
                n = 0
                for row in scon.execute(f'select {",".join(chr(34) + c + chr(34) for c in cols)} from "{t}"'):
                    d = dict(zip(cols, row))
                    if "user_id" in d and d["user_id"] is not None:
                        d["user_id"] = tgt_uid
                    if t == "spaces" and "device_id" in d:
                        d["device_id"] = tgt_dev
                    tcon.execute(sql, [d[c] for c in cols])
                    n += 1
                tcon.commit()
                log(f"  [导入] {t}: {n} 行")
        finally:
            scon.close()
            tcon.close()

        # 3. 记忆
        with zipfile.ZipFile(snap) as z:
            old_mem = f"memory/{src_uid}_memory.md"
            if old_mem in names:
                out = root / "memory" / f"{tgt_uid}_memory.md"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(z.read(old_mem))
                log(f"[记忆] 全局 -> {out}")
            old_pers = f"user-{src_uid}-personal/"
            n_pers = copy_zip_prefix(z, old_pers, root / f"user-{tgt_uid}-personal")
            log(f"[记忆] personal {n_pers} 文件")

        if args.workspace_memory:
            wm = Path(args.workspace_memory).expanduser().resolve()
            ws_root = Path(new_prefix)
            wm_bad = zipfile.ZipFile(wm).testzip()
            if wm_bad:
                die(f"工作区记忆包损坏: {wm_bad}")
            def ws_rewrite(rel: str) -> str:
                # 国内版不认 .workbuddy-ai,必须改成 .workbuddy
                return rel.replace("/.workbuddy-ai/", "/.workbuddy/")
            with zipfile.ZipFile(wm) as z:
                n_ws = copy_zip_prefix(z, "", ws_root, ws_rewrite)
            log(f"[记忆] 工作区 {n_ws} 文件 -> {ws_root}/<ws>/.workbuddy/memory/")

        # 4. spaces 目录
        con = sqlite3.connect(str(db))
        made = 0
        try:
            if table_columns(con, "spaces"):
                for (p,) in con.execute("select create_folder_path from spaces where create_folder_path is not null"):
                    if p:
                        Path(p).mkdir(parents=True, exist_ok=True)
                        made += 1
        finally:
            con.close()
        log(f"[目录] 重建 spaces 路径 {made} 个")
    finally:
        shutil.rmtree(stage, ignore_errors=True)

    after = db_counts(db)
    log("-" * 62)
    log(f"导入后 db: {after}")
    # 按源会话 ID 核对命中数（目标库可已有数据,不能只看总数）
    hit = 0
    if src_ids:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            for i in range(0, len(src_ids), 400):
                chunk = src_ids[i:i + 400]
                ph = ",".join("?" * len(chunk))
                hit += con.execute(f"select count(*) from sessions where id in ({ph})", chunk).fetchone()[0]
        finally:
            con.close()
    exp_sessions = manifest["database"].get("sessions", 0)
    log(f"核对: 源会话 {exp_sessions} 条,目标命中 {hit} 条")
    ok = hit == exp_sessions
    log("结果: " + ("通过 —— 重启 WorkBuddy 后按指南做界面验证" if ok else "不通过 —— 用备份回滚,看上面数字"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
