# FlowTree 统一数据协议与 API 契约（v3.0 · 多 AI 任务派发工作台 & 无损交接总线）

> 本文档为 **Antigravity（前端工作台 / HUD / Skill）** 与 **Codex（后端引擎 / CLI / SSE 服务）** 共同遵守的接口契约。v3.0 在 **100% 向后兼容 v1.0/v2.0** 的基础上，新增节点级结构化交接胶囊（`handoff`）、原子认领（`claim`）、跨项目关键词接棒（`resume`）与工作台派发（`dispatch`）。

---

## 一、节点扩展结构（`handoff` 交接胶囊 · v3.0 新增）

每个节点保留原有全部字段，新增可选字段 `handoff`（旧文件缺省视为 `null`，100% 兼容）：

```json
"handoff": {
  "from_ai": "Antigravity",
  "to_ai": "Codex",
  "state": "pending",
  "done_summary": "已完成协议定稿与前端派发界面",
  "next_step": "在 backend/store.py 实现 handoff 与 claim 原子认领",
  "touched_files": ["SPEC.md", "web/index.html"],
  "pitfalls": "禁止修改 web/ 目录；单测不能触发 HUD 弹窗",
  "dispatched_at": "2026-12-22T11:00:00+08:00",
  "claimed_by": "",
  "claimed_at": ""
}
```

- `state` 枚举：`"none"` | `"pending"`（📩 待接棒）| `"claimed"`（🤝 已认领）| `"completed"`（✅ 已闭环，节点切 `done` 时自动流转）。
- 原子认领防撞车：若节点已处于 `claimed` 且 `claimed_by != ai` 且未传 `force: true`，返回 `409 Conflict`。

---

## 二、多项目摘要扩展（`GET /api/projects`）

每个已开启同步的项目摘要新增：
- `stats.pending_handoffs`: int（当前处于 `handoff.state == "pending"` 的节点数）
- `pending_handoffs`: `[{"id", "title", "from_ai", "to_ai", "next_step", "dispatched_at"}]`

---

## 三、v3.0 新增 HTTP API 契约

默认监听 `http://127.0.0.1:18765`（严禁绑定 `0.0.0.0`，所有写请求校验同源 `Origin`）：

| 方法与路径 | 请求体 / 参数 | 成功响应 | 说明 |
| :--- | :--- | :--- | :--- |
| `POST /api/nodes/<id>/handoff[?project=<pid>]` | `{to_ai, next_step, from_ai?, done_summary?, touched_files?, pitfalls?}` | `200 JSON` | 写入交接胶囊，置 `state: "pending"`，返回更新后节点 |
| `POST /api/nodes/<id>/claim[?project=<pid>]` | `{ai, force?: false}` | `200 JSON` | 原子认领节点（撞车返回 `409`），自动切 `owner_ai` 并点亮黄灯 |
| `GET /api/resume?q=<keyword>[&ai=<name>]` | 查询参数 `q`（必填） | `200 JSON` | 跨已同步项目按关键词模糊匹配，返回精简交接简报 `brief_text` 与命中节点 |
| `POST /api/dispatch[?project=<pid>]` | `{node_id, to_ai, next_step, from_ai?, done_summary?, touched_files?, pitfalls?, copy_clipboard?: true, activate_app?: false}` | `200 JSON` | 落盘交接包 + 生成《接棒派单卡》`prompt_text` + 可选写剪贴板与按严格白名单唤起桌面 App，返回 `{node, prompt_text, clipboard_copied, app_activated}` |

---

## 四、CLI 新增子命令

- `handoff <id> --to <目标AI> --next <下一步> [--from ...] [--done ...] [--files a,b] [--pitfalls ...]`
- `claim <id> --ai <AI名> [--force]`
- `resume <keyword> [--ai <AI名>] [--claim] [--force]`（支持 `--registry` 跨项目与 `--file` 单项目）

---

## 五、安全红线
1. `activate_app` 仅允许严格白名单映射（`Antigravity -> Antigravity.app`、`Claude -> Claude.app`、`Cursor -> Cursor.app`），严禁拼接任意 shell 命令。
2. 严禁在 `handoff` 的任何字段中写入明文密码、API Key、账号凭据或敏感经营数值。

---

## 六、Skill 效用监测协议（v3.3 新增）

- **本地存储（零外联、零敏感数据）**：
  - `skill_usage.jsonl`：并发锁保护追加写入，单条字段白名单 `{timestamp, ai, skill, status(success|partial|failed), note(<=160字), project}`，写入前拦截明显密钥/凭据形态。
  - `skill_overrides.json`：原子写入人工纠偏状态（`keep | archive | uninstall | bad | clear` + `note`）。
- **只读台账对齐**：通过 `FLOWTREE_SKILLS_LEDGER` 或默认路径只读解析已部署 CLI 工具与工程套件（显式跳过暂缓候选章节），结合部署时间与冷归档标记，输出四色分级（🟢 `core` 高频主力 / 🟡 `useful` 低频有用 / ⚪ `dormant` 长期吃灰 / 🔴 `abnormal` 鸡肋异常，及 `cold_archive`、`new_watch` 辅助态）。
- **HTTP API**：
  - `GET /api/skills/report?days=30&ai=&state=&scale=&deployment=&q=`
  - `POST /api/skills/log`（校验同源 `Origin`）
  - `POST /api/skills/override`（校验同源 `Origin`）
- **多 AI 采集通道**：CLI `skill log / report / override`、stdio MCP `flowtree_skill_log / flowtree_skill_report`、本地文件桥 `action: "skill_log"`。
