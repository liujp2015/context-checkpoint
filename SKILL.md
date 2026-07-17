---
name: context-checkpoint
version: 1.0.0
description: |
  Smart context compaction for long-running agentic tasks. Use PROACTIVELY when
  the conversation context approaches ~150k tokens, or when you receive any
  near-limit / high-context / "approaching auto-compact" signal. Finishes the
  current in-flight atomic subtask FIRST (never interrupts mid-step), then
  checkpoints state to persistent memory + a markdown handoff file + a git
  commit before compacting, so the unfinished task resumes automatically
  afterward — WITHOUT the user asking to "continue". Also runs its resume
  check at the start of every turn and immediately after any compaction.
  与 /context-save、/context-restore 互补：那两个是手动存取，本 skill 是
  "150k 自动触发 + 先收尾 + 自动续跑"。
allowed-tools:
  - Bash
  - Read
  - Write
  - Edit
  - Glob
  - Grep
  - Skill
triggers:
  - context near 150k
  - approaching context limit
  - context getting long
  - compact and continue
  - auto compact resume
  - 上下文接近 150k
  - 上下文快满了
  - 压缩上下文继续
  - 继续未完成的任务
---

# context-checkpoint — 智能上下文压缩 + 自动续跑

## 0. 一句话原则

> 上下文到 ~150k 时：**先把当前正在做的小任务做完到一个可交接的状态**，再用「记忆 + git 提交 + md 交接文档」三件套落盘，然后压缩上下文，压缩完**立刻**接着干，**不要等用户说"继续"**。

---

## 1. 何时触发

满足以下任一即进入本流程：

- 你判断对话上下文已接近 **~150k tokens**（约 150,000）。
- 收到系统的"接近上下文上限 / 即将自动压缩"类提示。
- 用户主动说"压缩上下文继续 / 上下文快满了 / 继续未完成的任务"等（见 triggers）。

### 核心原则：不要打断正在执行的子任务

到达 150k **不等于立刻压缩**。先看当前有没有"正在执行的小任务"：

- **有**：把它做完到一个**一致状态**（一次完整编辑已保存、一个函数写完、一组测试跑完、一次修复提交……），再开始压缩流程。宁可多用一点上下文，也不要留下半截改动。
- **没有**（刚好在等用户、或处于自然停顿）：直接进入压缩流程。
- **卡在某个无法快速收尾的长操作**：回退到上一个一致点，在交接文档里写清楚"中断点"。

---

## 2. 如何判断上下文到 150k

你无法精确读取 token 计数，用以下信号综合判断（保守优先，宁可早一点）：

1. 对话已经很长：多轮工具调用、读过大文件、长输出累积。
2. 收到系统关于上下文占用高 / 即将压缩的提示。
3. 你"感觉"接近 150k（基于已处理的对话量估算）。

只要倾向于"已经接近"，就触发——早一点（~140k）也比被硬上限强制打断丢上下文好。

> 可选增强：若启用了配套的 `hooks/context_guard.py`（见本 skill 目录），它会在每次用户提交时检测 ~150k 并注入提醒。有则更准，没有也不影响本流程。

---

## 3. 压缩流程（严格按顺序）

### Step 0 — 收尾当前子任务（不要打断）
识别当前最小可完成单元，做到一致状态。半截编辑保存好，长命令跑完或安全回退。然后继续 Step 1。

### Step 1 — 写交接文档（md，真相之源）
路径：**当前工作目录下的 `.claude/context-handoff.md`**（`.claude/` 不存在则创建）。
按"§4 交接文档模板"填写，`status: in_progress`。
这个文件是续跑时最先读的"真相之源"。

### Step 2 — 写持久记忆（memory，提醒机制）
在项目记忆目录写一个 `project` 类型的记忆文件（参见你的 memory 规范：单文件单事实，frontmatter + 正文），内容要点：

- 当前活跃任务一句话目标；
- 下一步具体要做什么；
- 交接文档路径 `<cwd>/.claude/context-handoff.md`；
- `status: in_progress`，并标注这是"压缩续跑锚点"。

然后在 `MEMORY.md` 索引加一行指针。
**这条记忆会在压缩后自动召回**，是"让模型想起来要继续"的关键提醒。

### Step 3 — Git 提交（工作成果保全）
- 若当前目录是 git 仓库：把本次子任务**有意改动**的文件 stage（**避免无脑 `git add -A`**，除非确实合适），然后：
  ```
  git commit -m "checkpoint: <任务简述> (context compaction @ ~150k)"
  ```
- 若不是 git 仓库：**跳过此步**，不要为了提交而 `git init`。仅靠 memory + handoff 保持连续性即可。

### Step 4 — 执行压缩
触发上下文压缩（`/compact`），并使用**面向续跑的压缩摘要**，确保压缩后的上下文里明确写着"要继续任务"。摘要要点：

> 我正在执行一个多步骤任务，尚未完成，不要结束回合。
> 压缩后请**立即**读取 `<cwd>/.claude/context-handoff.md`，按其中的"下一步"继续执行。
> **不要等待用户输入"继续"**。活跃任务锚点见记忆 [[active-task-...]]。
> 已完成 / 中断点 / 下一步 / 关键文件 全部在该 handoff 文件里。

调用方式：
- **若你能直接调用 `/compact`**：用上述摘要执行。
- **若当前环境不允许模型直接调用 `/compact`**：没关系——你的 checkpoint（Step 1-3）已就位，**继续正常工作**；harness 会在接近硬上限时自动压缩，压缩后你会从 handoff 自动续跑。
- **无论哪种情况，都不要停下来等用户说"继续"。**

### Step 5 — 压缩后自动续跑（关键，不可省）
压缩完成（无论是你触发的还是自动压缩）后，你的**第一个动作**必须是：

1. 读 `<cwd>/.claude/context-handoff.md`；
2. 从"下一步"接着执行；
3. **不要**输出"任务已暂停，请说继续"之类的话，**不要**等用户输入；
4. 一直执行到任务真正完成。

任务真正完成后：
- 把 handoff 的 `status` 改为 `done`（或删除该文件）；
- 更新/删除对应的 active-task 记忆（标记完成）；
- 向用户汇报最终结果。

---

## 4. 交接文档模板（`.claude/context-handoff.md`）

```markdown
---
status: in_progress        # in_progress | done
task: <一句话任务目标>
branch: <当前 git 分支，无则写 non-git>
updated: <最近一次更新时间>
resume: true               # 压缩后续跑锚点
---

# 活跃任务
<任务总体描述>

## 已完成
- [x] <步骤1>
- [x] <步骤2>

## 当前中断点
<若在某步中途压缩：停在哪、为什么、有无半截改动需注意；
 已干净收尾则写"已收尾至一致状态"。>

## 下一步（从这里继续，不要问用户）
1. <具体下一步动作>
2. ...

## 关键上下文
- 涉及文件：<路径列表>
- 关键决策：<已确定的技术选择 / 约定 / 为什么这么做>
- 已知问题 / 坑：<需要避开的、试过不行的>
- 环境备注：<相关命令、路径、配置、运行方式>
- 最近一次 git commit：<hash 或消息，便于回溯>
```

---

## 5. 续跑协议（每次开始 / 压缩后必检）

**在以下时机，先做一次续跑检查：**
- 每次进入新对话回合开头；
- 任何压缩（auto-compact 或手动 /compact）之后；
- 本 skill 被触发时。

**检查动作：**
1. 读 `<cwd>/.claude/context-handoff.md`。
2. 若存在且 `status: in_progress`（或 `resume: true`）→ 你正在续跑一个被压缩过的任务：读"下一步"，**立刻继续，不等用户**。
3. 若不存在或 `status: done` → 正常响应用户当前输入。

> 记忆里的 active-task 锚点会在压缩后自动召回，作为"该去检查 handoff"的提醒。两者互为冗余：handoff 是细节，memory 是提醒。

---

## 6. 与已有 skill 的关系（可选）

- `/context-save`、`/context-restore` 是 gstack 的**手动**存取 skill（依赖 `~/.claude/skills/gstack/bin/`）。
- 本 skill **不依赖** gstack，独立运行。若你环境中 gstack 可用，Step 1 的 handoff 也可以额外用 `/context-save` 存一份到它的 checkpoints 目录作为备份，但**不是必须**。
- 三者不冲突：本 skill 负责自动触发与续跑，`/context-save`/`/context-restore` 负责人工存取。

---

## 7. 注意事项

- **宁可早触发**（~140k 也可），避免被硬上限强制打断丢失上下文。
- **三件套缺一不可**：handoff md（细节/真相之源）、memory（压缩后自动召回的提醒）、git commit（成果保全）。三者配合才稳。
- **不要为压缩而破坏进行中的工作**：先收尾，再压缩。
- **非 git 仓库**跳过 git 步骤，流程不中断。
- **绝不**输出"请说继续"——压缩后直接续跑是本 skill 的硬性要求。
- handoff 文件是项目本地的（`.claude/context-handoff.md`），每个项目各自一份；memory 指向它。
