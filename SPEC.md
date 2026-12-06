# FlowTree 统一数据协议与 API 契约（v1.0）

> 本文档为 **Antigravity（前端看板 / Skill）** 与 **Codex（后端引擎 / CLI / SSE 服务）** 共同遵守的接口契约。任何字段或路由变更须同步更新本文档。

---

## 一、`flowtree.json` 数据结构（唯一真相源）

```json
{
  "schema_version": "1.0",
  "project_name": "项目名称",
  "project_goal": "一句话大白话说明项目总目标",
  "updated_at": "2026-12-06T15:00:00+08:00",
  "nodes": [
    {
      "id": "M1",
      "parent_id": null,
      "track": "main",
      "title": "任务标题",
      "purpose": "初学者大白话目的说明（1~2 句，讲清这一步在干嘛、为什么要做）",
      "status": "done",
      "is_new": false,
      "owner_ai": "Antigravity",
      "issue_note": "",
      "order": 1,
      "created_at": "2026-12-06T15:00:00+08:00",
      "updated_at": "2026-12-06T15:10:00+08:00"
    }
  ],
  "history": [
    {
      "time": "2026-12-06T15:10:00+08:00",
      "actor": "Antigravity",
      "action": "status_change",
      "node_id": "M1",
      "detail": "in_progress -> done"
    }
  ]
}
```

### 字段约束
| 字段 | 类型 | 必填 | 说明 |
| :--- | :--- | :---: | :--- |
| `id` | string | 是 | 唯一短 ID，主线默认 `M1, M2...`，分支默认 `B1, B2...` |
| `parent_id` | string \| null | 是 | 父节点 ID；根节点为 `null`（允许多棵或单根，前端均支持渲染） |
| `track` | `"main"` \| `"branch"` | 是 | `main` 主线任务（粗线高亮），`branch` 分支任务（侧枝展开） |
| `title` | string | 是 | 简短任务名（建议 ≤ 20 字） |
| `purpose` | string | 是 | **初学者大白话目的说明**，解释当前步骤的目的与价值 |
| `status` | enum | 是 | `done`(🟢绿灯) / `in_progress`(🟡黄灯) / `blocked`(🔴红灯) / `todo`(⚪灰灯) |
| `is_new` | boolean | 是 | 新增节点默认 `true`（前端亮 `NEW` 标），人工或 CLI 确认后置 `false` |
| `owner_ai` | string | 否 | 负责方：`Antigravity` / `Codex` / `Claude` / `Human` 等，默认 `""` |
| `issue_note` | string | 否 | 红灯时的保留问题/卡点描述，默认 `""` |
| `order` | int | 否 | 同级兄弟节点排序权重，默认按创建顺序递增 |
| `created_at` | string | 是 | ISO-8601 时间戳（含时区，如 `+08:00`） |
| `updated_at` | string | 是 | ISO-8601 时间戳（含时区） |

---

## 二、本地 HTTP + SSE API 契约

- 默认监听地址：`http://127.0.0.1:18765`（严禁绑定 `0.0.0.0`）
- 所有 JSON 请求与响应编码均为 `UTF-8`，`Content-Type: application/json; charset=utf-8`

| 方法与路径 | 请求体 | 成功响应 | 说明 |
| :--- | :--- | :--- | :--- |
| `GET /` | 无 | `200 text/html` | 返回 `web/index.html` 单页交互看板 |
| `GET /api/tree` | 无 | `200 JSON` | 返回完整 `flowtree.json` |
| `POST /api/nodes` | `{title, purpose, parent_id?, track?, status?, owner_ai?, issue_note?, id?}` | `201 JSON` | 新增节点（默认 `is_new: true`），返回新节点或完整树 |
| `PATCH /api/nodes/<id>` | `{title?, purpose?, track?, status?, owner_ai?, issue_note?, is_new?, parent_id?, order?}` | `200 JSON` | 更新节点字段，自动记入 `history` |
| `DELETE /api/nodes/<id>` | 可选查询参数 `?cascade=true` | `200 JSON` | 删除节点；有子节点且未传 `cascade=true` 时返回 `409 Conflict` |
| `POST /api/ack-new` | `{"all": true}` 或 `{"ids": ["B1", "B2"]}` | `200 JSON` | 清除 `is_new` 标记 |
| `GET /api/events` | 无 | `200 text/event-stream` | SSE 实时推送：文件变更时发 `event: tree_update\ndata: <完整JSON>\n\n`，空闲每 15s 发 `: keepalive\n\n` |

---

## 三、并发与安全红线
1. 多 AI 并发写入 `flowtree.json` 必须通过 `fcntl.flock` 文件锁 + 临时文件 `os.replace` 原子替换，绝不允许写出半截损坏 JSON。
2. 前端 `web/index.html` 必须 100% 离线运行，不加载任何外部 CDN 字体、脚本或统计代码。
3. 严禁在 `flowtree.json` 中写入账号密码、Token、敏感商业数值。
