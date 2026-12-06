# FlowTree 后端联调

Python 3.9+，仅标准库；macOS/Linux（需要 `fcntl`）。从项目根目录运行：

```sh
python3 backend/cli.py --file ./flowtree.json init --name FlowTree --goal '让大家看懂每一步在做什么'
python3 backend/cli.py --file ./flowtree.json add --title '接好看板' --purpose '把任务状态显示给大家看' --ai Codex
python3 backend/cli.py --file ./flowtree.json serve --port 18765 --open
python3 -m unittest discover -s tests -v
```

`--file` 可在子命令之前或之后。已有文件时 `init` 返回错误，不会覆盖。默认数据路径基于启动时的工作目录。所有协作 AI 应传入同一数据文件的绝对路径。

服务只绑定 `127.0.0.1`。`GET /` 自动读取项目 `web/index.html`，缺少该文件时显示占位页；后端不生成或修改前端文件。前端应通过该服务打开，以相对路径请求接口。

| 接口 | 请求/响应 |
|---|---|
| `GET /api/tree` | 完整树对象，含 `nodes`、`history` |
| `POST /api/nodes` | 至少 `{title,purpose}`，201 直接返回新增节点对象 |
| `PATCH /api/nodes/<id>` | 部分字段，200 直接返回更新后的节点对象 |
| `DELETE /api/nodes/<id>?cascade=true` | 200 返回 `{"deleted":["M1","B1"]}`；不传 cascade 且有子节点返回 409 |
| `POST /api/ack-new` | `{"all":true}` 或 `{"ids":["B1"]}`，200 返回完整树 |
| `GET /api/events` | 首次连接立即推完整树，此后每 0.8 秒检查 mtime/大小/inode；事件名 `tree_update`，data 是单行完整树 JSON；每 15 秒心跳 |

SSE 前端示例：

```js
const events = new EventSource('/api/events');
events.addEventListener('tree_update', event => render(JSON.parse(event.data)));
```

POST 支持 `id,parent_id,track,status,owner_ai,issue_note,order`；新增始终 `is_new:true`。
PATCH 支持 `title,purpose,parent_id,track,status,is_new,owner_ai,issue_note,order`；不可修改 `id` 和时间戳。
HTTP 使用 `owner_ai`、`issue_note`；CLI 对应 `--ai`、`--issue`。CLI 另支持新增 `--id`、`--order` 和更新 `--parent`、`--order`；HTTP 将 `parent_id` 设为 null 可移为根节点。

错误统一返回 `{"error":"说明"}`：400 参数/类型不合法，404 文件或节点不存在，409 重复 ID/循环引用/带子节点删除，500 文件操作失败。不开放 CORS；带 Origin 的写请求须来自本服务的 `http://127.0.0.1:<port>`。

锁文件为数据文件旁的 `flowtree.json.lock`，服务运行时不要删除。读写双方通过稳定锁文件协调；同目录临时文件 fsync 后 `os.replace` 原子提交。外部 AI 请使用 CLI/Store，直接改 JSON 的写入者不会受到此锁的自动保护。失败校验不修改原文件；history 只保留最近 200 次操作。自动 ID 根据当前现存同前缀最大编号递增，删除最高编号后可能复用。
