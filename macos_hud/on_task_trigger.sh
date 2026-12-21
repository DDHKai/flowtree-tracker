#!/bin/bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
HUD_APP="$PROJECT_DIR/FlowTree HUD.app"

[ -d "$HUD_APP" ] || exit 0

# 已在运行则立刻退出（0 额外开销）
if pgrep -x FlowTreeHUD >/dev/null 2>&1; then
  exit 0
fi

# 后台静默拉起，不抢用户当前输入焦点
/usr/bin/open -g -a "$HUD_APP"
