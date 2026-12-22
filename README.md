# FlowTree — Multi-AI Collaborative Workflow Tree & Progress Hub

<p align="center">
  <strong><a href="#english">English</a> | <a href="#简体中文">简体中文</a></strong>
</p>

> A zero-dependency, local-first visual workflow tree, multi-project progress hub, and Agent Skill for multi-AI coding collaboration (Codex, Claude Code, Antigravity, Cursor, etc.).

---

<a id="english"></a>

## English

### Why FlowTree?

When multiple AI coding agents collaborate on a real project, it is easy to lose track of progress after dozens of turns:
- Where is the **mainline** right now, and what are the **side branches** doing?
- Which agent (**Codex**, **Claude**, **Antigravity**, etc.) is actively working on which node?
- What is the **plain-language purpose** of each step so even beginners can follow along?
- How do you monitor **2+ parallel projects** without switching terminals or breaking shared files?

**FlowTree** solves this with a single source of truth (`flowtree.json`), a concurrency-safe zero-dependency Python CLI, a 100% offline interactive mindmap/tree Web UI (with **English / 中文** live toggle), and a ready-to-use `SKILL.md` for AI agents.

### Key Features

- **Visual Mindmap & Workflow Tree**: Switch between Horizontal Mindmap and Vertical Tree layouts with auto-measured zero-overlap cards, pan/zoom, focus-on-active, and Light/Dark themes.
- **4-Color Hardware-Style Status Lights + `NEW` Badges**:
  - 🟢 **Green (`done`)**: Verified & completed
  - 🟡 **Pulsing Amber (`in_progress`)**: Currently active (with prominent live AI actor badge, e.g. `Active: Codex working`)
  - 🔴 **Red (`blocked`)**: Blocker / open issue (expands inline issue note)
  - ⚪ **Gray (`todo`)**: Not started yet
  - ✨ **`NEW` Badge**: Automatically highlights newly added tasks/branches until acknowledged.
- **Beginner-Friendly Purpose Notes**: Every node requires a plain-language `purpose` field explaining *what this step does and why it matters*.
- **v3.0 Multi-AI Task Dispatch Workbench & Keyword Resume**:
  - Dispatch any node directly from the UI (`🚀 Dispatch`) with structured `handoff` capsules (`done_summary`, `next_step`, `touched_files`, `pitfalls`), auto-copied handoff cards, and atomic `claim` locking (409 Conflict prevents double-work).
  - Keyword fallback (`cli.py --registry registry.json resume "<keyword>" --ai Codex --claim`) lets any fresh AI session pick up mid-flight tasks in 1 second.
  - Menu bar HUD shows live pending handoffs (`🌳 🟡1 📩2`).
- **v2.0 Multi-Project Hub (List & Module Grid Views)**:
  - Track multiple active projects side-by-side with per-project **completion percentage badges** (`100%`, `82%`), 4-color counters, and independent **Sync Toggles** (pause sync or unmount without ever deleting your original `flowtree.json`).
  - Switch seamlessly between **List Sidebar** and **Module Card Grid Overview**.
- **Interactive Local Task Discovery**: On launch (or via `🔍 Discover`), asks whether to run a read-only scan for active local `flowtree.json` tasks; if declined, presents a clear manual/targeted sync guide.
- **Bilingual UI (`EN / 中文`)**: One-click live switching between English and Simplified Chinese.
- **Zero-Dependency & 100% Local-First**:
  - Backend: Pure Python 3.9+ standard library (`fcntl.flock` + atomic `os.replace` writes, 49 passing unit tests).
  - Frontend: Single offline HTML file, zero external CDNs, loopback-only (`127.0.0.1`), real-time SSE updates (<1s latency).

### Quick Start

Requires Python 3.9+ (macOS / Linux, zero pip packages required).

```bash
# 1. Clone the repository
git clone https://github.com/DDHKai/flowtree-tracker.git
cd flowtree-tracker

# 2. Initialize a project tree
python3 backend/cli.py --file ./flowtree.json init \
  --name "My Project" \
  --goal "One plain-language sentence describing the project goal"

# 3. Add mainline & branch tasks (automatically tagged NEW)
python3 backend/cli.py --file ./flowtree.json add \
  --track main --title "Define Data Contract" \
  --purpose "Agree on one shared blueprint so every AI agent writes cleanly." \
  --ai Antigravity

python3 backend/cli.py --file ./flowtree.json add \
  --parent M1 --track branch --title "Build Core API" \
  --purpose "Expose project data to the local visual dashboard." \
  --ai Codex

# 4. Update status lights & inspect in terminal
python3 backend/cli.py --file ./flowtree.json status M1 done --ai Antigravity
python3 backend/cli.py --file ./flowtree.json status B1 in_progress --ai Codex
python3 backend/cli.py --file ./flowtree.json show

# 5. Launch Multi-Project Hub (v2.0) or Single-Project Viewer
python3 backend/cli.py --registry ./registry.json projects add --file ./flowtree.json
python3 backend/cli.py serve --registry ./registry.json --port 18765 --open
```

Preview instantly with the bundled demo tree:
```bash
python3 backend/cli.py --file examples/demo_flowtree.json serve --port 18765 --open
```


### Auto-Sync Global Rule (Optional, Zero Manual Reminders)

Drop the snippet below into your agent's global instructions (`AGENTS.md`, `CLAUDE.md`, `.cursorrules`, etc.) so every multi-step project (≥ 3 steps) automatically syncs to FlowTree:

```markdown
For any multi-step project (≥ 3 steps or multi-AI collaboration), automatically track progress with FlowTree (`<path-to-flowtree>/backend/cli.py`):
1. Reuse an existing project `flowtree.json` if present (run `show`), otherwise `init` one and mount it to `<path-to-flowtree>/registry.json` via `projects add`.
2. Before working on a node, set `in_progress` with `--ai <YourAgentName>`; use `add` with plain-language `--purpose` for new subtasks; mark `blocked --issue "..."` on blockers; mark `done` only after verification.
3. Never write secrets, tokens, or credentials into `flowtree.json`.
```


### macOS Native Menu Bar & Floating HUD (Optional)

Build a native, always-on-top macOS floating window & menu bar indicator (`🌳 🟡2`) with zero third-party dependencies (requires Xcode Command Line Tools):

```bash
bash macos_hud/build_mac_hud.sh
open "FlowTree HUD.app"
# Optional: install zero-resident launchd WatchPaths trigger (works even when AI agents run inside sandboxes)
bash macos_hud/install_watch_trigger.sh
```

编译后无需添加开机启动项：只要任意 AI 调 `backend/cli.py` 写入任务进度，系统会自动在后台按需拉起悬浮窗与本地服务；不用时右键菜单栏 `🌳` 退出即可（如需关闭自动拉起可设 `FLOWTREE_NO_AUTO_HUD=1`）。

Once built, `backend/cli.py` automatically launches `FlowTree HUD.app` in the background whenever any AI agent updates task progress (`init` / `add` / `status` / `update` / `projects add`) — zero login items, zero idle overhead (set `FLOWTREE_NO_AUTO_HUD=1` to disable).

### MCP Server (Native Multi-AI Inbox & Claim)

FlowTree bundles a zero-dependency stdio MCP server (`backend/mcp_server.py`) exposing `flowtree_inbox`, `flowtree_claim`, `flowtree_resume`, `flowtree_handoff`, `flowtree_update_status`, and `flowtree_list_projects`:

```json
{
  "mcpServers": {
    "flowtree-tracker": {
      "command": "python3",
      "args": ["/path/to/flowtree-tracker/backend/mcp_server.py", "--registry", "/path/to/flowtree-tracker/registry.json"]
    }
  }
}
```

### Local File Bridge (Zero-Network Option for Cloud / File-Only Agents)

For sandboxed or cloud-VM agents that can only read/write local files without running stdio subprocesses, FlowTree includes an optional zero-network file bridge (`backend/bridge.py`):
- Drop a JSON request into `bridge/inbox/<req_id>.json` with `"action"` (`claim` / `status` / `add` / `handoff` / `ack_new`), registered `"project_id"`, and `"ai"`.
- FlowTree validates against an explicit action whitelist (never arbitrary file paths), applies locked writes, archives the request to `bridge/processed/`, and writes `<req_id>.result.json` for read-back verification.
- On macOS with `install_watch_trigger.sh`, dropping a file into `bridge/inbox/` also wakes `FlowTree HUD.app` automatically from 0 running processes.

### Run Tests

```bash
python3 -m unittest discover -s tests -v
```

---

<a id="简体中文"></a>

## 简体中文

### 为什么做 FlowTree？

在多 AI 协作开发（Codex + Claude Code + Antigravity / Cursor 等）时，做到中后期经常会遇到：
- 越往后越不知道**主线做到哪了、分支在干什么**；
- 看不清当前阶段到底是哪个 AI 在操作，也搞不懂专业术语背后**这一步的目的到底是什么**；
- 同时在跑 2 个及以上项目时，难以统一追踪进度与卡点。

**FlowTree** 采用 **「单真相源 JSON + 零依赖 Python CLI + 纯离线双语脑图 Web 看板 + 标准 Agent Skill」**，让所有 AI 共用一套带文件锁的命令行点亮状态灯，让你在浏览器 1 秒内看清全局。

### 核心特性

- **脑图式流程树（主线 vs 分支）**：横向脑图 / 纵向流程树一键切换，自动测高零重叠，支持缩放拖拽、一键「🎯 定位黄灯」与浅/深色主题。
- **物理质感四色状态灯 + `NEW` 新增提醒**：
  - 🟢 **绿灯 (`done`)**：已完成（验收通过）
  - 🟡 **呼吸脉冲黄灯 (`in_progress`)**：进行中，卡片顶部醒目展示 **「当前由 Codex / Antigravity / Claude 正在操作」** 身份标识条
  - 🔴 **警示红灯 (`blocked`)**：保留问题/卡点（自动展开红色问题胶囊）
  - ⚪ **熄灭灰灯 (`todo`)**：未开始
  - ✨ **`NEW` 徽标**：新增分支或任务自动高亮提醒，支持单点或一键全部已读。
- **初学者友好「大白话目的说明」**：每个节点卡片直接展示通俗中文/英文 `purpose`，一眼看懂“这一步在干嘛、为什么要做”。
- **v3.0 多 AI 任务派发工作台 & 关键词无损接棒**：
  - 支持在流程树卡片上点击 **`🚀 派发`**，填写结构化交接胶囊（已完成结论、下一步动作、涉及文件、避坑红线），自动生成并复制《接棒派单卡》；支持 **原子认领防撞车（409 Conflict）**，任务完成后自动闭环；
  - 支持 **关键词保底接棒**（`cli.py --registry registry.json resume "<关键词>" --ai Codex --claim`），打开任意新 AI 窗口报关键词即可 1 秒无损续干；
  - macOS 菜单栏 HUD 同步显示待接棒角标（`🌳 🟡1 📩2`）。
- **v2.0 多任务中控台（列表式 / 模块式双视图 + 百分比进度）**：
  - 左侧 **列表式** 紧凑显示四色灯、当前操作 AI 徽章与 **完成百分比胶囊（`100%` / `82%`）**；
  - 全屏 **模块式总览** 一屏卡片展示所有在跑项目的进度与当前黄灯/红灯动态；
  - 每个项目带独立 **同步开关**，随时开启或暂停同步；取消挂载绝不删硬盘原文件。
- **本机进行中任务询问与定向同步引导**：打开时友好询问是否只读扫描本机正在进行的任务；若暂不同意，立即给出清晰的手动/定向同步指南。
- **界面中英双语切换（`中 / EN`）**：顶栏一键切换中文与英文界面。
- **极致轻量 & 100% 本地离线**：纯 Python 3 标准库（0 pip 依赖、49 项单元测试全通过）+ 单文件离线 HTML（0 外部 CDN，仅监听 `127.0.0.1`），SSE 实时热更新。

### 快速上手

```bash
git clone https://github.com/DDHKai/flowtree-tracker.git
cd flowtree-tracker

# 多任务中控台模式启动
python3 backend/cli.py --registry ./registry.json projects add --file examples/demo_flowtree.json
python3 backend/cli.py serve --registry ./registry.json --port 18765 --open
```

### 作为 Agent Skill 接入多 AI 协作

仓库根目录包含标准 [`SKILL.md`](./SKILL.md)，可放入任意支持 Agent Skills 的 AI 工具目录，让所有协作 AI 指向同一个 `flowtree.json` 绝对路径，实现并发安全的实时进度同步。

---



### macOS 原生菜单栏 + 置顶悬浮挂起窗（可选）

一条命令编译原生 arm64 悬浮窗 App（零第三方依赖），常驻屏幕顶部菜单栏实时显示 `🌳 🟡2` 黄灯/红灯角标，点击随时呼出可置顶的紧凑挂起小窗，自动静默托管后台服务（告别终端黑框）：

```bash
bash macos_hud/build_mac_hud.sh
open "FlowTree HUD.app"
# 可选：安装零常驻 macOS WatchPaths 触发器（开机不自启，彻底穿透 AI 沙盒限制）
bash macos_hud/install_watch_trigger.sh
```

### 配置全局自动同步规则（免每次手动提醒）

把下面这段通用规则放进你的 AI 全局规则文件（如 `AGENTS.md`、`CLAUDE.md` 等），之后只要开启 ≥3 步的多阶段项目，AI 就会自动建树、挂载并实时亮灯（单轮问答不触发）：

```markdown
凡开启多步骤项目（≥ 3 个实质步骤或多 AI 协作），自动调用 FlowTree（`<flowtree路径>/backend/cli.py`）同步进度：
1. 若项目已有共享 `flowtree.json` 则直接复用并 `show` 回读；否则 `init` 初始化并通过 `projects add` 挂载到 `<flowtree路径>/registry.json`。
2. 动手前亮 `in_progress` 黄灯并标明 `--ai <AI名称>`；新增任务用 `add` 并写大白话 `--purpose`；遇卡点亮 `blocked --issue "..."`；验收后亮 `done` 绿灯。
3. 严禁写入账号密码、Token 或敏感数据。
```

### 零外联本地文件桥（适配仅支持文件读写的云端/沙盒 AI）

针对运行在云端 VM、只能通过文件通道读写本机文件而无法启动本地 stdio MCP 子进程的 AI，FlowTree 内置零外联单向文件桥（`backend/bridge.py`）：
- 将 JSON 请求文件投递至 `bridge/inbox/<req_id>.json`（仅白名单允许 `claim` / `status` / `add` / `handoff` / `ack_new`，且必须使用 `registry.json` 中已注册的 `project_id`）；
- FlowTree 在本地加锁执行并将请求归档至 `bridge/processed/`，同时原子写出 `<req_id>.result.json` 供回读校验；
- 配合 macOS `WatchPaths` 触发器，即使本机 0 进程常驻，投递请求也会自动按需拉起 HUD 与后台服务处理。

---

## Project Structure / 项目结构

```text
flowtree-tracker/
├── README.md                  # Bilingual documentation (EN / 中文)
├── SKILL.md                   # Multi-AI Agent Skill specification
├── SPEC.md                    # Data schema & HTTP/SSE API contract (v2.0)
├── backend/
│   ├── store.py               # JSON store with fcntl flock & atomic os.replace
│   ├── registry.py            # Multi-project registry & read-only local discovery
│   ├── cli.py                 # CLI (init / add / status / update / ack-new / show / projects / serve)
│   ├── server.py              # Loopback HTTP + SSE live-update server
│   └── README.md              # Backend API reference
├── web/
│   └── index.html             # 100% offline bilingual interactive mindmap & multi-project hub
├── examples/
│   └── demo_flowtree.json     # Sample workflow tree
└── tests/
    └── test_flowtree.py       # 49 unit tests (concurrency, CRUD, multi-project, SSE)
```

## License

[MIT](./LICENSE)
