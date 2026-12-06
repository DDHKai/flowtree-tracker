# FlowTree 统一数据协议与 API 契约（v2.0 · 多任务中控台）

> 本文档为 **Antigravity（前端看板 / Skill）** 与 **Codex（后端引擎 / CLI / SSE 服务）** 共同遵守的接口契约。v2.0 在 **100% 向后兼容 v1.0 单项目模式** 的基础上，新增多任务注册表、同步开关与多文件 SSE 实时联动。

---

## 一、单项目数据结构（`flowtree.json`）

与 v1.0 完全一致：
- 顶层：`schema_version`("1.0"), `project_name`, `project_goal`, `updated_at`, `nodes`([]), `history`([])
- 节点：`id`, `parent_id`(根节点为 `null`), `track`("main"|"branch"), `title`, `purpose`(必填，初学者大白话说明), `status`("done"|"in_progress"|"blocked"|"todo"), `is_new`(bool), `owner_ai`, `issue_note`, `order`, `created_at`, `updated_at`

---

## 二、多任务注册表结构（`registry.json` · v2.0 新增）

```json
{
  "schema_version": "2.0",
  "active_project_id": "flowtree-self",
  "projects": [
    {
      "id": "flowtree-self",
      "name": "FlowTree 多 AI 协作流程树插件",
      "file_path": "/abs/path/to/flowtree.json",
      "sync_enabled": true,
      "archived": false,
      "added_at": "2026-12-06T15:50:00+08:00"
    }
  ]
}
```

### 多项目摘要响应对象（`GET /api/projects` 返回数组元素）
当 `sync_enabled: true` 且文件存在时，后端动态汇总以下实时字段：
```json
{
  "id": "flowtree-self",
  "name": "FlowTree 多 AI 协作流程树插件",
  "project_goal": "一句话大白话说明项目总目标",
  "file_path": "/abs/path/to/flowtree.json",
  "sync_enabled": true,
  "archived": false,
  "exists": true,
  "added_at": "2026-12-06T15:50:00+08:00",
  "updated_at": "2026-12-06T15:55:00+08:00",
  "stats": {
    "done": 5,
    "in_progress": 2,
    "blocked": 1,
    "todo": 1,
    "new_count": 2,
    "total": 9
  },
  "active_nodes": [
    {
      "id": "M2",
      "title": "搭建核心引擎",
      "status": "in_progress",
      "owner_ai": "Codex",
      "issue_note": ""
    }
  ]
}
```
> 当 `sync_enabled: false` 时，后端**不监听该文件变化、不推送 SSE**，仅保留注册元信息；前端显示「已暂停同步」。

---

## 三、本地 HTTP + SSE API 契约（v2.0）

默认监听 `http://127.0.0.1:18765`（严禁绑定 `0.0.0.0`）。

### 1. 多任务管理接口
| 方法与路径 | 请求体 | 成功响应 | 说明 |
| :--- | :--- | :--- | :--- |
| `GET /api/projects` | 无 | `200 JSON` | 返回 `{active_project_id, projects: [...]}`（单文件模式下兼容返回单元素列表） |
| `POST /api/projects` | 挂载已有：`{"file_path", "name"?, "sync_enabled"?}`<br>或网页新建：`{"create_new": true, "name", "goal", "sync_enabled"?}` | `201 JSON` | 新增/挂载项目并返回新建项目摘要对象 |
| `PATCH /api/projects/<id>` | `{"sync_enabled"?, "archived"?, "name"?, "set_active"?}` | `200 JSON` | 开关同步、归档、改名或设为当前激活项目 |
| `DELETE /api/projects/<id>` | 无 | `200 JSON` | **仅移除注册记录，绝不删除硬盘上的 `flowtree.json`** |

### 2. 单项目节点接口（支持 `?project=<project_id>`）
- `GET /api/tree[?project=<id>]`
- `POST /api/nodes[?project=<id>]`
- `PATCH /api/nodes/<node_id>[?project=<id>]`
- `DELETE /api/nodes/<node_id>[?project=<id>&cascade=true|false]`
- `POST /api/ack-new[?project=<id>]`
（不传 `?project=` 时默认使用 `active_project_id` 或单文件模式。）

### 3. 多文件 SSE 实时推送（`GET /api/events`）
- 监听 `registry.json` 以及所有 `sync_enabled: true` 的项目文件（不监听 `sync_enabled: false` 的项目）。
- 推送事件：
  - `event: projects_update` → `data: <{active_project_id, projects: [...]} JSON>`
  - `event: tree_update` → `data: <完整树 JSON，额外附带 "project_id": "<id>">`
  - 每 15 秒发送 `: keepalive\n\n` 心跳。

---

## 四、并发与安全红线
1. `registry.json` 与所有 `flowtree.json` 均通过 `fcntl.flock` + 临时文件 `os.replace` 原子写入。
2. 移除项目注册仅删 `registry.json` 条目，绝不删除原始数据文件。
3. 严禁写入明文密码、API Key、账号凭据或敏感业务数值。
