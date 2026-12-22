#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TRIGGER_SCRIPT="$SCRIPT_DIR/on_task_trigger.sh"
TRIGGER_FILE="$PROJECT_DIR/.hud_trigger"
REGISTRY_FILE="$PROJECT_DIR/registry.json"
PLIST_LABEL="com.ddhkai.flowtree.watch"
PLIST_PATH="$HOME/Library/LaunchAgents/${PLIST_LABEL}.plist"

chmod +x "$TRIGGER_SCRIPT"
touch "$TRIGGER_FILE"
mkdir -p "$HOME/Library/LaunchAgents" "$PROJECT_DIR/bridge/inbox" "$PROJECT_DIR/bridge/processed"

# 用 Python 生成包含 .hud_trigger、bridge/inbox、registry.json 以及所有已同步项目 flowtree.json 的 WatchPaths plist
# 注意：RunAtLoad 显式设为 false，开机绝不自启，平时 0 进程、0 内存占用
python3 - "$PROJECT_DIR" "$TRIGGER_SCRIPT" "$TRIGGER_FILE" "$REGISTRY_FILE" "$PLIST_LABEL" "$PLIST_PATH" <<'PY'
import json, pathlib, plistlib, sys

project_dir, trigger_script, trigger_file, registry_file, label, plist_path = sys.argv[1:]
bridge_inbox = str(pathlib.Path(project_dir) / "bridge" / "inbox")
watch_paths = [trigger_file, bridge_inbox, registry_file]

reg_p = pathlib.Path(registry_file)
if reg_p.is_file():
    try:
        reg = json.loads(reg_p.read_text("utf-8"))
        for item in reg.get("projects", []):
            if item.get("sync_enabled", True):
                fp = item.get("file_path")
                if fp and fp not in watch_paths:
                    watch_paths.append(fp)
    except Exception:
        pass

plist_data = {
    "Label": label,
    "ProgramArguments": [
        "/bin/sh",
        "-c",
        f'pgrep -x FlowTreeHUD >/dev/null 2>&1 || /usr/bin/open -g -a "{project_dir}/FlowTree HUD.app"',
    ],
    "WatchPaths": watch_paths,
    "RunAtLoad": False,
    "KeepAlive": False,
    "ThrottleInterval": 3,
}

with open(plist_path, "wb") as f:
    plistlib.dump(plist_data, f)

print(f"[OK] Written {plist_path} watching {len(watch_paths)} path(s)")
PY

UID_NUM="$(id -u)"
launchctl bootout "gui/${UID_NUM}/${PLIST_LABEL}" 2>/dev/null || true
launchctl bootstrap "gui/${UID_NUM}" "$PLIST_PATH"
echo "✅ 已激活 macOS WatchPaths 零常驻事件触发器（开机不自启，仅 AI 更新任务时秒拉起 HUD）"
