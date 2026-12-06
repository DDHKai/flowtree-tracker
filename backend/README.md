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


## v2.0 多任务模式

保留上方所有 v1 命令和数据格式。项目注册表单独采用 schema_version `2.0`，每个项目文件仍是 `1.0`，无需迁移旧数据。

```sh
python3 backend/cli.py --registry ./registry.json projects add --file ./flowtree.json --name '原有项目'
python3 backend/cli.py --registry ./registry.json projects list
python3 backend/cli.py --registry ./registry.json projects sync <project_id> --off
python3 backend/cli.py --registry ./registry.json projects sync <project_id> --on
python3 backend/cli.py --registry ./registry.json projects remove <project_id>
python3 backend/cli.py serve --registry ./registry.json --port 18765 --open
```

`--registry` 可放在主命令前、`serve/projects` 后或 projects 操作名后；projects 默认使用 `./registry.json`。普通节点 CLI 命令仍通过 `--file` 明确选择数据文件。注册的相对路径按命令执行时工作目录解析，保存为绝对路径；同一文件不可重复挂载。首次注册自动设为激活项目，移除当前项目后选择剩余首项，清空后为 null。移除永不删除项目 JSON。注册表文件不存在时先视为空表，首次新增时原子创建。

| 多项目接口 | 请求及响应 |
|---|---|
| `GET /api/projects` | `{active_project_id, projects:[注册元信息及动态摘要]}` |
| `POST /api/projects` | 挂载 `{file_path,name?,sync_enabled?}` 或新建 `{create_new:true,name,goal,sync_enabled?}`；201 项目摘要 |
| `PATCH /api/projects/<id>` | `{name?,sync_enabled?,archived?,set_active?}`；200 项目摘要 |
| `DELETE /api/projects/<id>` | 200 `{removed: project_id}`，保留数据文件 |

新建项目文件保存至注册表同级 `projects_data/<id>.json`。ID 自动生成，名称改动不改变 ID。名称是注册显示名，不修改原文件中的 project_name。归档是显示元信息，与同步开关独立。

所有原有树和节点接口支持 `?project=<project_id>`，删除可接 `&cascade=true`。不传 project 时使用激活项目；未知 ID 为 404，绝不回退到其他项目。空注册表可正常获取项目列表和连接 SSE，树操作返回 404。关闭同步不会禁止显式的树读写。

动态摘要含 `stats:{done,in_progress,blocked,todo,new_count,total}`、`active_nodes`、`project_goal`、`updated_at`、`exists`。active_nodes 包含所有进行中或阻塞的节点，字段为 `id,title,status,owner_ai,issue_note`。关闭同步时不读取项目 JSON，统计为 0、active_nodes 为空、目标为空、更新时间为 null；exists 表示文件是否存在。缺失文件保留记录；损坏文件额外返回 error，不影响其他项目。

多项目 SSE 首次推送 `projects_update`（完整列表）和已启用项目的 `tree_update`；以后每 0.8 秒检查注册表与启用项目，变更时先推列表，再推有变更的树。多项目树事件为 `{...完整树,project_id}`，不是嵌套 tree 对象。关闭同步和移除注册后，文件变更不再触发任何事件；重新启用时推送最新树。每 15 秒维持心跳。

单文件模式 `/api/projects` 返回 ID 为 `single` 的单元素列表，支持 `?project=single`；项目管理写接口返回 409，提示使用 registry 模式。单文件 SSE 保持 v1 的 `tree_update` 载荷和事件顺序，不添加 project_id，也不发送 projects_update。

2026-12-06 v2：新增 Registry，复用稳定 `.lock`、fsync 和原子替换机制；扩展 CLI、项目 HTTP 路由与多文件 SSE；仅修改 backend/ 与 tests/，未迁移或改动现有真实项目数据。联调依据 Antigravity 的 v2 SPEC.md。过程记录保存在本文件；外部文档/GitHub 同步未执行。

v2 验收结果：`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v`，27 项全部 PASS，30.241 秒。覆盖原有 16 项 v1 用例、多项目注册/新建/摘要/激活/归档、CLI 参数位置、24 次注册并发写、移除保留文件、全部节点接口项目隔离，以及 SSE 关闭同步无事件/恢复同步/移除后不监听。首次扩展运行有一项测试隔离错误（mock 误拦截 Registry 的继承方法），已修正测试后完整重跑通过。只读核对当前 web/index.html 使用的项目请求及 SSE 解析，与 v2 响应一致；未执行浏览器交互验收。
