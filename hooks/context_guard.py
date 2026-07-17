#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
context-checkpoint 配套 hook（context_guard.py）

作用：在上下文真实占用达到阈值（默认 150000 tokens）时，向 Claude 注入一条
系统提醒，触发 /context-checkpoint 协议（先收尾子任务 -> 三件套落盘 -> 压缩
-> 自动续跑）。

为什么需要它：模型无法精确读取自己的 token 计数，自估可能不准。本脚本直接
解析 Claude Code 的 transcript（.jsonl），从最近一条 assistant 消息的 `usage`
块计算真实上下文占用（input + cache_read + cache_creation），最准确；找不到
usage 时退化为按文件大小 chars/4 估算。

可挂在两种事件上：
  - UserPromptSubmit：每次用户提交时检查（回合边界）。
  - PreToolUse：每次工具调用前检查（覆盖"执行过程中"上下文增长）。带 20s 时间
    限流，避免每个工具调用都读整个 transcript。

Stdin（Claude Code hooks 标准输入）示例：
  {"session_id":"...","transcript_path":"...jsonl","cwd":"...",
   "hook_event_name":"UserPromptSubmit","prompt":"..."}

环境变量：
  CONTEXT_CHECKPOINT_THRESHOLD  触发阈值，默认 150000
  CONTEXT_CHECKPOINT_RATE       PreToolUse 限流秒数，默认 20
  CONTEXT_CHECKPOINT_DEBUG      设为 1 时，低于阈值也输出调试行
"""

import sys
import os
import json
import time

THRESHOLD = int(os.environ.get("CONTEXT_CHECKPOINT_THRESHOLD", "150000"))
RATE_SECONDS = int(os.environ.get("CONTEXT_CHECKPOINT_RATE", "20"))
RATE_FILE = os.path.join(os.path.expanduser("~"), ".claude", ".context-checkpoint-lastcheck")


def estimate_from_usage(transcript_path):
    """从 transcript 最近一条 assistant 消息的 usage 计算真实上下文 token 数。"""
    last_total = None
    try:
        with open(transcript_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                msg = obj.get("message") or {}
                usage = msg.get("usage")
                if usage:
                    total = (
                        usage.get("input_tokens", 0)
                        + usage.get("cache_read_input_tokens", 0)
                        + usage.get("cache_creation_input_tokens", 0)
                    )
                    if total:
                        last_total = total
    except Exception:
        return None
    return last_total


def estimate_from_size(transcript_path):
    """退化方案：按 transcript 文件大小 chars/4 估算。"""
    try:
        return os.path.getsize(transcript_path) // 4
    except Exception:
        return None


def rate_limited():
    """PreToolUse 限流：距上次检查不足 RATE_SECONDS 秒则跳过。"""
    try:
        if os.path.exists(RATE_FILE):
            if time.time() - os.path.getmtime(RATE_FILE) < RATE_SECONDS:
                return True
    except Exception:
        pass
    try:
        os.makedirs(os.path.dirname(RATE_FILE), exist_ok=True)
        with open(RATE_FILE, "w") as f:
            f.write(str(time.time()))
    except Exception:
        pass
    return False


def emit(context):
    # ensure_ascii=True -> 纯 ASCII 输出（\uXXXX 转义），在任何 Windows 控制台
    # 编码下都不会乱码；Claude Code 的 JSON 解析器会还原成正常中文。
    print(json.dumps(
        {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}},
        ensure_ascii=True,
    ))


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        data = {}

    event = data.get("hook_event_name") or ""
    transcript = data.get("transcript_path") or ""
    cwd = data.get("cwd") or ""

    # PreToolUse 限流，避免频繁读 transcript。
    if event == "PreToolUse" and rate_limited():
        return

    tokens = estimate_from_usage(transcript) if transcript else None
    source = "usage"
    if not tokens:
        tokens = estimate_from_size(transcript) if transcript else None
        source = "size-heuristic"

    if os.environ.get("CONTEXT_CHECKPOINT_DEBUG"):
        emit(f"[context-checkpoint debug] ~{tokens} tokens ({source}), 阈值 {THRESHOLD}, event={event}.")
        return

    if not tokens or tokens < THRESHOLD:
        return  # 低于阈值：不注入任何内容，正常继续。

    handoff = os.path.join(cwd, ".claude", "context-handoff.md") if cwd else "<cwd>/.claude/context-handoff.md"
    reminder = (
        f"[context-checkpoint] 上下文已达到约 {tokens} tokens（阈值 {THRESHOLD}，来源 {source}）。"
        f"请立即执行 /context-checkpoint 协议，不要结束当前回合：\n"
        f"1) 先把当前正在执行的小任务做完到一个可交接的一致状态（不要打断半截改动）；\n"
        f"2) 写交接文档 {handoff}（status: in_progress），含已完成/中断点/下一步/关键上下文；\n"
        f"3) 写一条 project 类型持久记忆 + MEMORY.md 指针，作为压缩后自动召回的续跑锚点；\n"
        f"4) 若当前为 git 仓库，提交本次有意改动：git commit -m 'checkpoint: ... (context compaction @ ~150k)'；\n"
        f"5) 触发 /compact（用面向续跑的摘要），或继续工作等待自动压缩；\n"
        f"6) 压缩后第一个动作：读 {handoff}，从'下一步'继续，不要等用户说'继续'。"
    )
    emit(reminder)


if __name__ == "__main__":
    main()
