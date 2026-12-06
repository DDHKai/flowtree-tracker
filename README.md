# FlowTree — Multi-AI Collaborative Workflow Tree & Progress Tracker

> **多 AI 协作开发的脑图式流程树进度追踪插件 & Agent Skill**
> Keep every AI coding agent (Antigravity, Codex, Claude Code, Cursor, etc.) and human collaborator aligned on one live, beginner-friendly visual workflow tree.

---

## 为什么做 FlowTree？（Pain Point）

在多 AI 协作开发复杂项目时，随着对话轮次和分支增多，最常见的痛点是：
- 越往后越不知道**主线做到哪了、分支在干什么**；
- 不清楚每个任务项现阶段**到底在做什么、为什么要做**；
- 多个 AI 并行修改状态容易冲突，且缺乏直观的全局进度把控。

**FlowTree** 采用 **「单真相源 JSON + 零依赖 Python CLI + 纯离线交互式脑图 Web 看板 + 标准 Agent Skill」**，让所有 AI 通过同一套命令行点亮状态灯，让人类在浏览器里一眼看清全局。

---

## 核心特性（Features）

- **主线与分支脑图流程树**：横向脑图 / 纵向流程树一键切换，粗实线贯通主线（`main`），侧枝展开分支（`branch`），自动测量节点高度零重叠。
- **物理质感四色状态灯**：
  - 🟢 **绿灯 (`done`)**：已完成（验收通过）
  - 🟡 **呼吸脉冲黄灯 (`in_progress`)**：进行中（支持一键「🎯 定位黄灯」居中聚焦）
  - 🔴 **警示红灯 (`blocked`)**：保留问题/卡点（卡片自动展开红色问题胶囊说明）
  - ⚪ **熄灭灰灯 (`todo`)**：未开始
- **新增任务 `NEW` 提醒**：开发过程中新增任何节点或分支，自动亮起荧光 **`NEW`** 徽标，支持单点或一键「全部已读」。
- **初学者友好「大白话目的说明」**：每个节点强制包含 `purpose` 字段，用 1~2 句通俗易懂的话直接说明“这一步在干嘛、为什么要做”。
- **多 AI 并发安全 & 实时热更新**：
  - 后端使用纯 Python 3 标准库（**零第三方 pip 依赖**），通过 `fcntl.flock` 文件锁 + 原子替换防止多 AI 并发写坏 JSON；
  - 内置本地 HTTP + SSE 推送，任意 AI 调 CLI 改灯，浏览器 **1 秒内自动刷新**，同时支持人类在网页里直接点击节点双向编辑。
- **100% 本地离线**：前端为单文件 `web/index.html`，不加载外部 CDN，仅绑定 `127.0.0.1`。

---

## 快速上手（Quick Start）

环境要求：Python 3.9+（macOS / Linux，零额外依赖）。

```bash
# 1. 克隆仓库
git clone https://github.com/DDHKai/flowtree-tracker.git
cd flowtree-tracker

# 2. 初始化一个项目的流程树
python3 backend/cli.py --file ./flowtree.json init \
  --name "My Project" \
  --goal "一句话大白话说明这个项目最终要做成什么"

# 3. 添加主线与分支任务（自动亮起 NEW 标）
python3 backend/cli.py --file ./flowtree.json add \
  --track main --title "定好数据协议" \
  --purpose "就像盖房子前先画施工图，让每个 AI 都知道数据长什么样。" \
  --ai Antigravity

python3 backend/cli.py --file ./flowtree.json add \
  --parent M1 --track branch --title "实现核心接口" \
  --purpose "把后台数据传给网页展示。" \
  --ai Codex

# 4. 切换四色状态灯
python3 backend/cli.py --file ./flowtree.json status M1 done --ai Antigravity
python3 backend/cli.py --file ./flowtree.json status B1 in_progress --ai Codex
python3 backend/cli.py --file ./flowtree.json status B1 blocked --issue "待确认接口字段" --ai Codex

# 5. 终端查看文本树 / 启动实时可视化脑图看板
python3 backend/cli.py --file ./flowtree.json show
python3 backend/cli.py --file ./flowtree.json serve --port 18765 --open
```

也可以直接用内置示例预览效果：
```bash
python3 backend/cli.py --file examples/demo_flowtree.json serve --port 18765 --open
```
浏览器打开 `http://127.0.0.1:18765` 即可体验完整交互。

---


## v2.0 新增：多任务中控台（Multi-Project Hub）

同时在跑 2 个及以上项目时，可直接以多任务模式启动：

```bash
python3 backend/cli.py --registry ./registry.json projects add --file ./flowtree.json
python3 backend/cli.py serve --registry ./registry.json --port 18765 --open
```

- **列表式 / 模块式一键切换**：左侧紧凑列表边看树边秒切，或全屏模块卡片一屏扫完所有在跑项目的进度与当前黄灯/红灯任务；
- **独立同步开关**：随时开启或暂停单个项目的实时同步，移除挂载绝不删硬盘原文件；
- **跨项目多 AI 实时推送**：所有开启同步的项目文件由 SSE 并发监听，任一 AI 更新进度 1 秒内展现。

---

## 作为 Agent Skill 接入多 AI 协作

本仓库根目录包含标准 [`SKILL.md`](./SKILL.md)，可放入任意支持 Agent Skills 的 AI 工具目录（如 Claude Code、Codex、Antigravity 等）：
- 所有参与协作的 AI 指向同一个 `flowtree.json` 绝对路径；
- 动手前点亮 🟡 黄灯、新增步骤自动挂 `NEW`、遇到卡点亮 🔴 红灯并写 `--issue`、验收完成点亮 🟢 绿灯。

---

## 项目结构

```text
flowtree-tracker/
├── SKILL.md                   # 多 AI 共享 Agent Skill 规范
├── SPEC.md                    # 统一数据协议（flowtree.json）与 HTTP/SSE API 契约
├── backend/
│   ├── store.py               # JSON 存储引擎（fcntl 文件锁 + 原子写入 + 环路检测）
│   ├── cli.py                 # 命令行工具（init / add / status / update / ack-new / show / serve）
│   ├── server.py              # 纯标准库本地 HTTP + SSE 实时热更新服务
│   └── README.md              # 后端接口联调说明
├── web/
│   └── index.html             # 100% 离线单页交互式脑图/流程树看板
├── examples/
│   └── demo_flowtree.json     # 示例项目流程树
└── tests/
    └── test_flowtree.py       # 27 项完整单元测试（并发锁、CRUD、SSE、校验）
```

## 运行测试

```bash
python3 -m unittest discover -s tests -v
```

## License

[MIT](./LICENSE)
