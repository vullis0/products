#!/usr/bin/env bash
# 一键在 macOS 本地跑通 专利撰写 v2（含附图渲染 + 在线检索所需的浏览器引擎）。
# 用法：
#   1) 解压后进入本目录
#   2) 运行： bash run-mac.sh   （首次会自动建 .env，填好 DeepSeek key 后再跑一次）
#
# 单端口应用：FastAPI 同时托管界面(/) 和 API(/api/*)，不需要 Node。
# 「生成附图」需要一个 Chromium（本脚本默认装）；有 Node 时用 mmdc 更快，没有也能
# 靠 Chromium 直接渲染，无需 Node。
#
# 环境变量（可选）：
#   PYTHON=python3.11   指定 Python 解释器（默认自动优先 3.11）
#   SKIP_BROWSER=1      跳过 Playwright Chromium 下载（不需要附图/检索时提速）
set -euo pipefail
cd "$(dirname "$0")"

# 自动挑一个 3.10+ 的 Python，优先 3.11（可用 PYTHON=... 覆盖）。
# 注意：裸 python3 在很多 mac 上是 3.9，达不到 3.10+，所以放最后兜底。
pick_python() {
  if [ -n "${PYTHON:-}" ]; then echo "$PYTHON"; return; fi
  for c in python3.11 python3.12 python3.13 python3.10 python3; do
    if command -v "$c" >/dev/null 2>&1; then echo "$c"; return; fi
  done
  echo python3
}
PY="$(pick_python)"
PORT="${PORT:-8800}"
MIRROR="https://pypi.tuna.tsinghua.edu.cn/simple"
# Playwright Chromium 下载镜像（官方 CDN 在国内很慢）——可用 PLAYWRIGHT_DOWNLOAD_HOST=... 覆盖
PW_MIRROR="${PLAYWRIGHT_DOWNLOAD_HOST:-https://cdn.npmmirror.com/binaries/playwright}"

echo "[1/5] 检查 Python（需 3.10+）..."
"$PY" -c 'import sys; assert sys.version_info>=(3,10), "需要 Python 3.10+"; print("  ->", sys.version.split()[0])'

echo "[2/5] 创建虚拟环境 + 安装核心依赖..."
if [ ! -x ".venv/bin/python" ]; then
  "$PY" -m venv .venv
fi
./.venv/bin/python -m pip install -q --upgrade pip
./.venv/bin/python -m pip install -q -i "$MIRROR" -r requirements-core.txt

echo "[3/5] 安装附图/检索引擎（Playwright + Chromium）..."
# playwright 的 python 包（附图渲染、在线检索都用它的 Chromium）
./.venv/bin/python -m pip install -q -i "$MIRROR" -r requirements-cnipa.txt
if [ "${SKIP_BROWSER:-0}" = "1" ]; then
  echo "  SKIP_BROWSER=1 → 跳过 Chromium 下载（附图/检索将不可用）"
else
  # 幂等：已装过会秒过；--with-deps 仅 Linux 有效，mac 忽略
  echo "  下载 Chromium（走镜像 ${PW_MIRROR}，首次约 ~150MB，已装则秒过）..."
  PLAYWRIGHT_DOWNLOAD_HOST="$PW_MIRROR" ./.venv/bin/python -m playwright install chromium || \
    echo "  ⚠ Chromium 下载失败——附图/检索暂不可用，联网后重跑本脚本即可。"
fi
# mmdc（Node 版渲染器）——可选加速。没有 Node 也没关系：附图会自动改用
# Chromium 直接渲染（内置 mermaid.js），完全不需要 Node。
if [ ! -x "tools/node_modules/.bin/mmdc" ]; then
  if command -v npm >/dev/null 2>&1; then
    echo "  安装 mmdc（mermaid-cli，让出图更快）..."
    ( cd tools && PUPPETEER_SKIP_DOWNLOAD=1 npm install --no-audit --no-fund \
        --registry=https://registry.npmmirror.com ) || \
      echo "  ⚠ mmdc 安装失败——不影响，附图会用 Chromium 直渲。"
  else
    echo "  未检测到 Node.js → 跳过 mmdc；附图将由 Chromium 直接渲染（无需 Node）。"
  fi
fi

echo "[4/5] 检查 .env ..."
if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "  已生成 .env —— 请编辑它，填入 DEEPSEEK_API_KEY，然后重跑本脚本。"
  exit 1
fi
if grep -q "sk-your-deepseek-api-key-here\|REPLACE_WITH" .env; then
  echo "  .env 里的 DEEPSEEK_API_KEY 还是占位符，请填入真实 key 后重跑。"
  exit 1
fi

echo "[5/5] 启动服务： http://127.0.0.1:${PORT}/"
exec ./.venv/bin/python -m uvicorn app.server:app --host 127.0.0.1 --port "${PORT}" --timeout-keep-alive 300
