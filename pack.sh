#!/bin/bash
set -e

# patent-agno2 打包脚本：打 vN.zip 进 /workspace/inbox/
# 用法：bash pack.sh [版本号]，不指定则自动递增（读 inbox 最大版本号 +1）

VER="${1:-}"
if [ -z "$VER" ]; then
  # 自动递增：找 inbox 里最大版本号
  LAST=$(ls /workspace/inbox/patent-agno2-v*-demo2p3.zip 2>/dev/null | sed -E 's/.*-v([0-9]+)-.*/\1/' | sort -n | tail -1)
  VER=$((LAST + 1))
  echo "📦 自动递增版本号：v$VER"
fi

TARGET="/workspace/inbox/patent-agno2-v${VER}-demo2p3.zip"
echo "🎯 打包目标：$TARGET"

# 1. 构建前端（必须在打包前完成，确保 app/web_dist 是最新的）
echo "🔨 构建前端..."
cd /workspace/patent-agno2/web
npm run build

# 2. 打包（排除 runtime/node_modules/__pycache__/.env/.venv/.tools，包含 app/web_dist）
echo "📦 打包..."
cd /workspace/patent-agno2
zip -r "$TARGET" . \
  -x '*.pyc' \
  -x '*/__pycache__/*' \
  -x '.env' \
  -x 'runtime/*' \
  -x 'node_modules/*' \
  -x '.venv/*' \
  -x '.tools/*' \
  -x 'web/node_modules/*' \
  -x 'web/dist/*' \
  -x '.git/*' \
  -x '*.log' \
  -x '.DS_Store'

echo "✅ 打包完成：$TARGET"
ls -lh "$TARGET"
