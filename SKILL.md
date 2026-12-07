---
name: flowtree-tracker
description: Multi-AI collaborative workflow tree & multi-project progress tracker (v2.0). Track 1 or more parallel projects with 4-color status lights, NEW badges, beginner-friendly purpose explanations, per-project sync toggles, and List/Module overview switching.
---

# FlowTree Tracker (v2.0 · Multi-Project Agent Skill)

## 四色状态灯规范
| 状态值 | 灯色 | 含义 | 使用时机 |
| :--- | :---: | :--- | :--- |
| `done` | 🟢 绿灯 | 已完成 | 完成回读或测试验收后点亮 |
| `in_progress` | 🟡 黄灯 | 进行中 | 动手前先亮黄灯并标明 `--ai <Agent名称>` |
| `blocked` | 🔴 红灯 | 保留问题 / 卡点 | 遇到阻塞或待确认事项时亮红灯，附带 `--issue` |
| `todo` | ⚪ 灰灯 | 未开始 | 规划好但尚未启动的后续步骤 |

## 常用命令行速查（v2.0 多任务 + 单项目通用）

```bash
CLI="python3 backend/cli.py"
REG="./registry.json"

# 1. 初始化项目并挂载到多任务中控台
$CLI --file /path/to/project/flowtree.json init --name "<项目名>" --goal "<一句话大白话总目标>"
$CLI --registry "$REG" projects add --file /path/to/project/flowtree.json --name "<项目名>"

# 2. 多任务管理（列表 / 开关同步 / 移除挂载不删文件）
$CLI --registry "$REG" projects list
$CLI --registry "$REG" projects sync <project_id> --on   # 或 --off
$CLI --registry "$REG" projects remove <project_id>

# 3. 推进进度（开启同步的项目 1 秒内实时展现在看板中）
$CLI --file /path/to/project/flowtree.json show
$CLI --file /path/to/project/flowtree.json add --parent M1 --track branch --title "<任务名>" --purpose "<大白话目的>" --ai Antigravity
$CLI --file /path/to/project/flowtree.json status B1 in_progress --ai Codex
$CLI --file /path/to/project/flowtree.json status B1 done --ai Codex
$CLI --file /path/to/project/flowtree.json status B2 blocked --issue "待确认接口字段" --ai Antigravity
$CLI --file /path/to/project/flowtree.json ack-new --all

# 4. 启动 v2.0 多任务中控台（默认 http://127.0.0.1:18765）
$CLI serve --registry "$REG" --port 18765 --open
```


## Auto-Sync Trigger Rule / 多步骤项目自动同步规则
- **When to auto-trigger**: Automatically activate for multi-step projects (≥ 3 substantive steps, multi-turn collaboration, or multi-AI workflows). Do **not** trigger for simple one-off Q&A.
- **Reuse first**: Check whether the project already has a shared `flowtree.json`; if so, reuse it and run `show` instead of creating a duplicate tree.
- **Auto-mount**: On new projects, initialize `flowtree.json` and register it into the shared `registry.json` via `projects add`.
- **Live updates**: Mark `in_progress` with `--ai <YourAgentName>` before starting, `add` for newly discovered subtasks (auto-tagged `NEW`), `blocked --issue "..."` on blockers, and `done` after verification.

## 安全规范
1. 移除项目注册仅删 `registry.json` 记录，绝不删除原 `flowtree.json`。
2. 严禁在任何字段中写入明文密码、API Key、账号凭据或敏感数据。
3. 本地看板服务仅绑定 `127.0.0.1`，不向公网暴露。
