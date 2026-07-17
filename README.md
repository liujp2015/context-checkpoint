# context-checkpoint

> Claude Code 智能**上下文压缩** skill：当上下文接近 ~150k tokens 时，**先把当前正在执行的子任务做完**，再用「**记忆 + git 提交 + md 交接文档**」三件套落盘，然后压缩上下文并**自动续跑**——无需用户说"继续"。

![status](https://img.shields.io/badge/status-stable-green) ![platform](https://img.shields.io/badge/platform-Claude%20Code-blue) ![model](https://img.shields.io/badge/model-agnostic-lightgrey) ![lang](https://img.shields.io/badge/lang-Python%203-brightgreen)

---

## 为什么需要它 / Why

Claude Code 长任务跑到上下文上限时，直接压缩容易**丢失任务进度**、**打断半截改动**，而且压缩后常常要用户手动说"继续"才能接着干。本 skill 解决三件事：

1. **不盲目压缩**：到 150k 也不立刻压，先让正在做的小子任务收尾到一致状态。
2. **三件套保连续性**：压缩前把进度落盘到 md 交接文档、持久记忆、git 提交。
3. **自动续跑**：压缩后第一个动作就是读交接文档接着干，**不需要用户说"继续"**。

---

## 特性 / Features

- 🎯 **150k 阈值触发**（可配置），宁可早一点也不被硬上限打断。
- ✂️ **不打断子任务**：先收尾，再压缩。
- 🧩 **三件套落盘**：`md 交接文档`（真相之源）+ `持久记忆`（压缩后自动召回的锚点）+ `git 提交`（成果保全）。
- 🔁 **自动续跑**：压缩后从"下一步"继续，绝不输出"请说继续"。
- 📡 **配套 hook 精确检测**：直接解析 Claude Code transcript 的 `usage` 块算真实 token 数，不靠模型自估。
- 🧱 **模型无关 / 后端无关**：读本地 transcript，官方 API、第三方代理（如 GLM via Anthropic-compatible endpoint）都适用。
- 🚫 **不依赖 gstack**：独立运行，与 `/context-save`、`/context-restore` 互补、不冲突。

---

## 安装 / Installation

> Windows 上 `~` = `C:\Users\<你>\`；macOS/Linux 即家目录。

### 方式一：clone（推荐）

```bash
git clone <本仓库地址> ~/.claude/skills/context-checkpoint
python ~/.claude/skills/context-checkpoint/hooks/install_hooks.py
```

### 方式二：手动

把整个 `context-checkpoint/` 目录复制到 `~/.claude/skills/context-checkpoint/`，然后注册 hook：

```bash
python ~/.claude/skills/context-checkpoint/hooks/install_hooks.py
```

`install_hooks.py` 是**幂等**的：它会把 hook 注册进全局 `~/.claude/settings.json`（自动备份原文件），已存在则跳过，可重复运行。它会自动解析 `~` 生成正确路径，**跨机器可用**。

> 注册 hook 后，**重启 Claude Code / 开新会话** 让其生效（settings 在会话启动时加载）。

---

## 使用 / Usage

- **自动触发**：上下文接近 150k 时，hook 注入提醒，skill 自动执行压缩协议（无需手动）。
- **手动触发**：在 Claude Code 里输入 `/context-checkpoint`。

---

## 工作流程 / Workflow

```
         上下文接近 150k（hook 检测 / 模型自估）
                       │
                       ▼
        ┌─ Step 0: 先把当前子任务做完到一致状态（不打断）
        │
        ├─ Step 1: 写交接文档 <cwd>/.claude/context-handoff.md (status: in_progress)
        │
        ├─ Step 2: 写持久记忆 + MEMORY.md 指针（压缩后自动召回的锚点）
        │
        ├─ Step 3: git 提交本次改动（checkpoint: ... @ ~150k）— 非 git 仓库则跳过
        │
        ├─ Step 4: 触发 /compact（用面向续跑的摘要），或继续工作等 auto-compact 兜底
        │
        └─ Step 5: 压缩后第一个动作 = 读交接文档，从"下一步"继续，不等用户
                       │
                       ▼
               任务完成 -> handoff 标记 done -> 汇报用户
```

**自动续跑的三重冗余信号**（任一生效即可保证不丢任务）：
- 📄 交接文档 `status: in_progress`
- 🧠 持久记忆里压缩后自动召回的 active-task 锚点
- 📝 compact 摘要里的续跑指令

---

## 配置 / Configuration

通过环境变量配置（在 `~/.claude/settings.json` 的 `env` 字段里设置即可传给 hook）：

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `CONTEXT_CHECKPOINT_THRESHOLD` | `150000` | 触发阈值（token 数）。想更早触发可设 `140000` |
| `CONTEXT_CHECKPOINT_RATE` | `20` | PreToolUse 限流秒数，避免每个工具调用都读 transcript |
| `CONTEXT_CHECKPOINT_DEBUG` | （未设） | 设为 `1` 时每次检查都打印当前 token 估算，便于观察 |

示例（加到 `settings.json` 的 `env`）：

```json
"env": {
  "CONTEXT_CHECKPOINT_THRESHOLD": "140000",
  "CONTEXT_CHECKPOINT_DEBUG": "1"
}
```

---

## 文件结构 / Files

```
context-checkpoint/
├── SKILL.md                      # 主 skill：协议定义（何时触发、收尾、落盘、压缩、续跑）
├── README.md                     # 本文件
├── .gitignore
└── hooks/
    ├── context_guard.py          # 配套 hook：检测 ~150k 并注入提醒
    └── install_hooks.py          # 幂等安装器：把 hook 注册进 settings.json
```

运行时产生的文件（不在仓库里）：

```
<项目>/.claude/context-handoff.md   # 交接文档（每个项目各自一份）
~/.claude/.context-checkpoint-lastcheck   # hook 限流时间戳
~/.claude/settings.json            # hook 注册到这里（install_hooks.py 写入）
```

---

## 卸载 / Uninstall

1. 从 `~/.claude/settings.json` 删除 `hooks` 字段（或用安装时生成的 `.bak-*` 备份还原）。
2. 删除 `~/.claude/skills/context-checkpoint/` 目录。
3. 重启 Claude Code。

---

## 兼容性 / Compatibility

- **平台**：Claude Code（CLI / 桌面 / IDE 扩展均可，只要支持 skills + hooks）。
- **操作系统**：Windows / macOS / Linux。Windows 上 hook 通过 `python` 调用，需 Python 3.7+ 在 PATH。
- **模型 / 后端**：无关。hook 读的是 Claude Code 本地写入的 transcript，不依赖具体模型或 API 端点。
- **与 gstack 的关系**：本 skill 不依赖 gstack 二进制；与 gstack 的 `/context-save`、`/context-restore`（手动存取）互补，不冲突。

---

## 说明 / Notes

- 模型能否"自己调用 `/compact`"取决于 Claude Code harness 实现。本 skill 的协议在两种情况下都成立：模型直接 `/compact`，或 auto-compact 在接近硬上限时兜底——**"先收尾 + 三件套落盘 + 自动续跑"的核心行为由 skill 保证**，不会丢任务、不需手动"继续"。
- `hook` 在 `UserPromptSubmit`（回合边界）和 `PreToolUse`（执行过程中，20s 限流）两个事件触发，覆盖单次长 agentic 循环内的上下文增长。

---

## License

MIT
