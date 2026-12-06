---
name: flowtree-tracker
description: Multi-AI collaborative workflow tree progress tracker. Use when a project has multiple phases, parallel mainline/branch tasks, or multiple AI agents collaborating, to maintain a shared flowtree.json with 4-color status lights (green/amber/red/gray), NEW badges, and beginner-friendly purpose explanations.
---

# FlowTree Tracker（多 AI 协作流程树进度追踪 Skill）

## 何时使用本 Skill
- 开启多步骤或多 AI 协作开发项目，需要随时看清**主线做到哪、分支在做什么、每一步的目的是什么**；
- 接手其他 AI 的阶段性工作，需要先回读全局进度树与保留问题（红灯）；
- 开发过程中临时拆出新任务或子分支，需要自动打上 `NEW` 提醒并同步到可视化脑图看板。

## 四色状态灯规范
| 状态值 | 灯色 | 含义 | 使用时机 |
| :--- | :---: | :--- | :--- |
| `done` | 🟢 绿灯 | 已完成 | 完成回读或测试验收后点亮 |
| `in_progress` | 🟡 黄灯 | 进行中 | 动手前先亮黄灯并标明 `--ai <Agent名称>` |
| `blocked` | 🔴 红灯 | 保留问题 / 卡点 | 遇到阻塞、待确认事项或遗留问题时亮红灯，并附带 `--issue` |
| `todo` | ⚪ 灰灯 | 未开始 | 规划好但尚未启动的后续步骤 |

## 初学者大白话 `purpose` 写作规范
每个节点新增或更新时，`--purpose` 应尽量避免堆砌底层术语，用 1~2 句初学者能立刻听懂的大白话说明「这一步到底在干嘛、为什么要做」：
- ❌ 避免：`实现基于 fcntl.flock 的 POSIX 互斥锁与原子 rename 持久化`
- ✅ 推荐：`给进度文件装一把“排队锁”，同一时间只允许一个 AI 往里写，防止两人同时修改把文件写坏。`

## 常用命令行速查

假设当前位于本 Skill / 仓库目录（或将 `CLI` 指向实际的 `backend/cli.py`）：

```bash
CLI="python3 backend/cli.py"

# 1. 初始化项目流程树
$CLI --file ./flowtree.json init --name "<项目名>" --goal "<一句话大白话总目标>"

# 2. 查看当前进度树（接手工作前先回读）
$CLI --file ./flowtree.json show

# 3. 新增主线或分支任务（自动带 NEW 标）
$CLI --file ./flowtree.json add --parent M1 --track branch --title "<任务名>" --purpose "<大白话目的>" --ai Antigravity

# 4. 切换状态灯
$CLI --file ./flowtree.json status B1 in_progress --ai Codex
$CLI --file ./flowtree.json status B1 done --ai Codex
$CLI --file ./flowtree.json status B2 blocked --issue "等待确认接口字段" --ai Antigravity

# 5. 清除 NEW 提醒
$CLI --file ./flowtree.json ack-new --all

# 6. 启动本地实时脑图看板（默认 http://127.0.0.1:18765）
$CLI --file ./flowtree.json serve --port 18765 --open
```

## 安全规范
1. 仅在项目授权目录内读写 `flowtree.json`，所有协作 AI 应指向同一个数据文件。
2. 严禁在 `flowtree.json` 的任何字段中写入明文密码、API Key、账号凭据或敏感数据。
3. 本地看板服务仅绑定 `127.0.0.1`，不向公网暴露。
