#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
context-checkpoint 配套 hook（context_guard.py）— 自动落盘版

作用：上下文真实占用达到阈值（默认 150000 tokens）时，**直接在 hook 里落盘
checkpoint**（写 <cwd>/.claude/context-handoff.md + 可选 git commit），并向
Claude 注入提醒，提示用户手动 /compact。

为什么这么改：原版只注入提醒、依赖模型主动执行 /context-checkpoint 协议（写
handoff + memory + commit + /compact）。但接 glm-5.2 等非 Claude 模型时，模型
收到提醒也不主动执行，导致"自动压缩续跑"形同虚设。本版把能机械完成的落盘动作
直接在 hook 里做完，不再依赖模型主动性。/compact 仍需用户手动触发（模型无法
自己调用斜杠命令）。

落盘时机：只在 UserPromptSubmit（用户提交、回合边界）时落盘，避免在模型操作
中途（PreToolUse）触发 git commit 打断工作流。PreToolUse 只发轻量提醒。

环境变量：
  CONTEXT_CHECKPOINT_THRESHOLD   触发阈值，默认 150000
  CONTEXT_CHECKPOINT_RATE        PreToolUse 限流秒数，默认 20
  CONTEXT_CHECKPOINT_COOLDOWN    落盘冷却秒数，默认 600（10 分钟内不重复落盘）
  CONTEXT_CHECKPOINT_GIT_COMMIT  是否自动 git add -A + commit，默认 0 关闭（设 1 开启）
  CONTEXT_CHECKPOINT_DEBUG       设为 1 时只输出调试行，不落盘
"""

import sys
import os
import json
import time
import subprocess

THRESHOLD = int(os.environ.get("CONTEXT_CHECKPOINT_THRESHOLD", "150000"))
RATE_SECONDS = int(os.environ.get("CONTEXT_CHECKPOINT_RATE", "20"))
COOLDOWN_SECONDS = int(os.environ.get("CONTEXT_CHECKPOINT_COOLDOWN", "600"))
GIT_COMMIT = os.environ.get("CONTEXT_CHECKPOINT_GIT_COMMIT", "0") == "1"
DEBUG = bool(os.environ.get("CONTEXT_CHECKPOINT_DEBUG"))

HOME = os.path.expanduser("~")
RATE_FILE = os.path.join(HOME, ".claude", ".context-checkpoint-lastcheck")
DONE_FLAG = os.path.join(HOME, ".claude", ".context-checkpoint-done")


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
    """PreToolUse 限流。"""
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


def cooldown_active():
    """落盘冷却：距上次落盘 < COOLDOWN 秒则跳过，避免频繁写文件 + commit。"""
    try:
        if os.path.exists(DONE_FLAG):
            if time.time() - os.path.getmtime(DONE_FLAG) < COOLDOWN_SECONDS:
                return True
    except Exception:
        pass
    return False


def touch_done_flag():
    try:
        os.makedirs(os.path.dirname(DONE_FLAG), exist_ok=True)
        with open(DONE_FLAG, "w") as f:
            f.write(str(time.time()))
    except Exception:
        pass


def clear_done_flag():
    try:
        if os.path.exists(DONE_FLAG):
            os.remove(DONE_FLAG)
    except Exception:
        pass


def extract_recent_messages(transcript_path, max_messages=8):
    """从 transcript 提取最近几条 user/assistant 文本，作为粗糙续跑线索。"""
    recent = []
    try:
        with open(transcript_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        for line in reversed(lines):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            msg = obj.get("message") or {}
            role = msg.get("role") or obj.get("type") or ""
            if role not in ("user", "assistant"):
                continue
            content = msg.get("content")
            text = ""
            if isinstance(content, str):
                text = content
            elif isinstance(content, list):
                parts = []
                for c in content:
                    if not isinstance(c, dict):
                        continue
                    t = c.get("type")
                    if t == "text":
                        parts.append(c.get("text", ""))
                    elif t == "tool_use":
                        parts.append("[tool_use: %s]" % c.get("name", ""))
                    elif t == "tool_result":
                        parts.append("[tool_result]")
                text = " ".join(parts)
            text = (text or "").strip()
            if not text:
                continue
            recent.append((role, text[:500]))
            if len(recent) >= max_messages:
                break
    except Exception:
        pass
    recent.reverse()
    return recent


def git_status_short(cwd):
    try:
        r = subprocess.run(
            ["git", "status", "--short"],
            cwd=cwd, capture_output=True, text=True, timeout=10,
        )
        return r.stdout.strip()
    except Exception:
        return ""


def git_checkpoint(cwd):
    """在 git 仓库且有改动时，提交一个 checkpoint commit。返回状态字符串。"""
    if not os.path.isdir(os.path.join(cwd, ".git")):
        return "非 git 仓库，跳过"
    if not git_status_short(cwd):
        return "无改动，无需提交"
    try:
        subprocess.run(["git", "add", "-A"], cwd=cwd, capture_output=True, timeout=15)
        r = subprocess.run(
            ["git", "commit", "-m",
             "checkpoint: context compaction @ ~%d tokens (auto by context-checkpoint hook)" % THRESHOLD],
            cwd=cwd, capture_output=True, text=True, timeout=30,
        )
        if r.returncode == 0:
            return "已提交 checkpoint commit"
        return "提交失败：%s" % (r.stderr or r.stdout or "").strip()[:200]
    except Exception as e:
        return "提交异常：%s" % e


def write_handoff(cwd, tokens, source, event, session_id, transcript_path, git_status_line):
    handoff_dir = os.path.join(cwd, ".claude")
    try:
        os.makedirs(handoff_dir, exist_ok=True)
    except Exception:
        pass
    handoff = os.path.join(handoff_dir, "context-handoff.md")
    recent = extract_recent_messages(transcript_path)
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    lines = []
    lines.append("# Context Checkpoint（hook 自动落盘）\n")
    lines.append("- 时间：%s" % ts)
    lines.append("- Session：%s" % session_id)
    lines.append("- 上下文：~%d tokens（阈值 %d，来源 %s）" % (tokens or 0, THRESHOLD, source))
    lines.append("- 触发事件：%s" % event)
    lines.append("- 工作目录：%s\n" % cwd)
    lines.append("## Git checkpoint")
    lines.append("- %s" % git_status_line)
    lines.append("- 落盘时 git status --short：")
    lines.append("```\n%s\n```\n" % (git_status_short(cwd) or "(clean)"))
    lines.append("## 最近对话（hook 自动提取，粗糙）")
    if recent:
        for role, text in recent:
            lines.append("- **%s**: %s" % (role, text.replace("\n", " ")[:300]))
    else:
        lines.append("(未能提取)")
    lines.append("")
    lines.append("## 续跑说明")
    lines.append("- 本文件由 context-checkpoint hook 在上下文超阈值时自动生成。")
    lines.append("- 请手动执行 `/compact` 压缩上下文。")
    lines.append("- 压缩后可参考上面的「最近对话」和 git 状态继续未完成的任务。")
    lines.append("- 若需更精确的任务语义（中断点/下一步/关键上下文），请让模型补充本文件。")
    try:
        with open(handoff, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        return handoff
    except Exception:
        return None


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
    session_id = data.get("session_id") or ""

    if event == "PreToolUse" and rate_limited():
        return

    tokens = estimate_from_usage(transcript) if transcript else None
    source = "usage"
    if not tokens:
        tokens = estimate_from_size(transcript) if transcript else None
        source = "size-heuristic"

    if DEBUG:
        emit("[context-checkpoint debug] ~%s tokens (%s), 阈值 %d, event=%s." % (tokens, source, THRESHOLD, event))
        return

    if not tokens or tokens < THRESHOLD:
        # 低于阈值：清除冷却标记，下次超阈值会重新落盘
        clear_done_flag()
        return

    # ===== 超阈值 =====
    if event == "PreToolUse":
        # 模型操作中途：只发轻量提醒，不落盘/commit（避免打断 git 工作流）
        if cooldown_active():
            emit("[context-checkpoint] 上下文 ~%d tokens（超阈值 %d）。已在本周期自动落盘 checkpoint，请手动 /compact。" % (tokens, THRESHOLD))
        else:
            emit("[context-checkpoint] 上下文 ~%d tokens（超阈值 %d）。将在你下次提交时自动落盘 checkpoint，或现在手动 /compact。" % (tokens, THRESHOLD))
        return

    # UserPromptSubmit：回合边界，落盘
    if cooldown_active():
        emit("[context-checkpoint] 上下文 ~%d tokens。已在本周期自动落盘 checkpoint（handoff + git commit），请手动 /compact。" % tokens)
        return

    git_status_line = git_checkpoint(cwd) if GIT_COMMIT else "已禁用自动 commit（CONTEXT_CHECKPOINT_GIT_COMMIT=0）"
    handoff_path = write_handoff(cwd, tokens, source, event, session_id, transcript, git_status_line)
    touch_done_flag()

    reminder = (
        "[context-checkpoint] 上下文已达到约 %d tokens（阈值 %d，来源 %s）。已自动落盘 checkpoint：\n" % (tokens, THRESHOLD, source)
        + ("- 交接文档：%s\n" % handoff_path if handoff_path else "- 交接文档写入失败\n")
        + ("- Git：%s\n" % git_status_line)
        + "请手动执行 /compact 压缩上下文；压缩后读 context-handoff.md 继续，不要等用户说'继续'。"
    )
    emit(reminder)


if __name__ == "__main__":
    main()
