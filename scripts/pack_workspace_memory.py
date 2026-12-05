#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打包工作区记忆补充包（参数化通用版）。

背景：社区快照脚本硬编码扫描 ~/WorkBuddy 与 ~/WorkBuddy AI 下的
.workbuddy/memory（国内版命名）。若工作区在自定义根目录、且使用国际版
.workbuddy-ai/memory 命名，快照会漏掉全部工作区记忆。本脚本只读源目录，
产出独立 zip，供导入脚本的 --workspace-memory 参数使用。

用法:
    python pack_workspace_memory.py <workspace-root> [output.zip]

环境变量:
    WB_MEMORY_DIR   记忆目录名，默认 .workbuddy-ai（国际版）；
                    国内版请设为 .workbuddy

输出 zip 内路径形如 <workspace-name>/<memory-dir>/memory/<file>.md，
导入端会据此还原到对应工作区的 .workbuddy/memory/ 下。
"""
import os
import sys
import time
import zipfile
from pathlib import Path


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: pack_workspace_memory.py <workspace-root> [output.zip]")
        return 2

    ws_root = Path(sys.argv[1]).resolve()
    if not ws_root.is_dir():
        print("[FATAL] workspace root not found: %s" % ws_root)
        return 2

    if len(sys.argv) > 2:
        out = Path(sys.argv[2]).resolve()
    else:
        out = (Path.home() / "WorkBuddy-Backups" /
               "workspace-memory-%s.zip" % time.strftime("%Y%m%d-%H%M%S"))

    mem_dir_name = os.environ.get("WB_MEMORY_DIR", ".workbuddy-ai")
    items = []
    for ws in sorted(p for p in ws_root.iterdir() if p.is_dir()):
        memdir = ws / mem_dir_name / "memory"
        if memdir.is_dir():
            for f in sorted(memdir.glob("*.md")):
                arc = "%s/%s/memory/%s" % (ws.name, mem_dir_name, f.name)
                items.append((f, arc))
        top = ws / "MEMORY.md"
        if top.is_file():
            items.append((top, "%s/MEMORY.md" % ws.name))

    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for src, arc in items:
            z.write(src, arc)

    with zipfile.ZipFile(out) as z:
        bad = z.testzip()

    print("output : %s" % out)
    print("files  : %d | memory-dir: %s | self-check: %s" %
          (len(items), mem_dir_name, "BAD:" + bad if bad else "PASS"))
    for _, arc in items:
        print("  ", arc)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
