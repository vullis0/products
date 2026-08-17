#!/bin/bash
set -e

# 读取端口（asteam 平台约束）
PORT=${PORT:-8000}

# 进入项目目录
cd "$(dirname "$0")"

# 确保依赖已安装（首次或环境重建后）
if [ ! -d ".venv" ]; then
    echo "创建 Python 虚拟环境..."
    python3 -m venv .venv
fi

# 激活虚拟环境
source .venv/bin/activate

# 安装/更新依赖（使用国内镜像，完整依赖）
# 注意：本机无 GPU，torch 用 CPU 版（+cpu），避免拉取 2GB+ 的 CUDA 依赖。
# 因 requirements.txt 锁 torch==2.3.0（不带 +cpu），故先单独装 CPU torch，
# 再装其余依赖时用 --no-deps 跳过 torch 的重复解析。
MIRROR="https://mirrors.aliyun.com/pypi/simple/"
if [ ! -f ".venv/.deps_installed" ]; then
    echo "安装 CPU 版 torch..."
    pip install --quiet \
        "https://mirrors.aliyun.com/pytorch-wheels/cpu/torch-2.3.0%2Bcpu-cp312-cp312-linux_x86_64.whl" \
        -i "$MIRROR"

    echo "安装其余 Python 依赖..."
    # 从 requirements.txt 过滤掉 torch 行（已装 CPU 版），装其余包
    grep -vE "^\s*torch==" requirements.txt | pip install --quiet -r /dev/stdin -i "$MIRROR"

    # opencv：只保留 headless 版（服务器无图形界面），numpy 锁 1.26.4（opencv4.9 兼容）
    pip install --quiet "numpy==1.26.4" "opencv-python-headless==4.9.0.80" -i "$MIRROR"
    pip uninstall -y opencv-python >/dev/null 2>&1 || true

    touch .venv/.deps_installed
fi

# 启动 FastAPI 服务（bind 0.0.0.0，从 $PORT 读端口）
echo "启动服务，监听 0.0.0.0:$PORT"
exec uvicorn server.main:app --host 0.0.0.0 --port "$PORT"
