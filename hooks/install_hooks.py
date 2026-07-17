#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一次性安装器：把 context-checkpoint 的 hook 注册到全局 settings.json。
可重复运行（幂等）：已存在相同 hook 则跳过，不会重复添加。
运行：python install_hooks.py
"""
import json
import os
import shutil
import datetime
import sys

SETTINGS = os.path.join(os.path.expanduser("~"), ".claude", "settings.json")
HOOK_SCRIPT = os.path.join(
    os.path.expanduser("~"), ".claude", "skills",
    "context-checkpoint", "hooks", "context_guard.py"
)
# 用正斜杠，bash / cmd / Windows Python 都能接受
HOOK_SCRIPT_FWD = HOOK_SCRIPT.replace("\\", "/")
COMMAND = f'python "{HOOK_SCRIPT_FWD}"'

EVENTS = ["UserPromptSubmit", "PreToolUse"]


def main():
    if not os.path.isfile(HOOK_SCRIPT):
        print(f"ERROR: hook 脚本不存在: {HOOK_SCRIPT}", file=sys.stderr)
        sys.exit(1)

    # 读现有 settings（没有则建空）
    if os.path.isfile(SETTINGS):
        with open(SETTINGS, "r", encoding="utf-8") as f:
            data = json.load(f)
        # 时间戳备份
        ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        bak = f"{SETTINGS}.bak-{ts}"
        shutil.copyfile(SETTINGS, bak)
        print(f"备份: {bak}")
    else:
        data = {}
        os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)

    hooks = data.setdefault("hooks", {})
    added = []
    for event in EVENTS:
        entries = hooks.setdefault(event, [])
        # 幂等：若已有指向本脚本的 command，则跳过
        already = any(
            any(h.get("command", "").endswith("context_guard.py") for h in entry.get("hooks", []))
            for entry in entries
        )
        if already:
            print(f"已存在: {event}（跳过）")
            continue
        entries.append({"matcher": "", "hooks": [{"type": "command", "command": COMMAND}]})
        added.append(event)

    with open(SETTINGS, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print(f"已注册事件: {added if added else '无新增（均已存在）'}")
    print(f"hook 命令: {COMMAND}")
    print(f"settings: {SETTINGS}")


if __name__ == "__main__":
    main()
