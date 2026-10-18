#!/usr/bin/env bash
# 数据共情者 · 一键启动脚本
# 用法：./start.sh          （后端 8000 + 前端 5173）
#       ./start.sh backend  （只起后端）
#
# 无需 API Key 也能跑：未配置 .env 时自动进入 Mock 模式（规则层演示，0 token）。

set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
MODE="${1:-all}"

echo "=== 数据共情者 · 智能客服工作台 ==="

# ---------- 后端 ----------
cd "$ROOT/backend"
if [ ! -d .venv ]; then
  echo "[1/4] 创建 Python 虚拟环境…"
  python3 -m venv .venv
fi
source .venv/bin/activate
echo "[2/4] 安装后端依赖…"
pip install -q -r requirements.txt

if [ ! -f data/beauty.db ]; then
  echo "[3/4] 官方业务数据入库（首次运行）…"
  python -m app.etl
else
  echo "[3/4] 数据库已就绪（data/beauty.db）"
fi

if [ ! -f .env ]; then
  echo "      提示：未配置 backend/.env → 以 Mock 模式运行（规则层全链路可演示，0 token）"
fi

echo "[4/4] 启动后端 http://127.0.0.1:8000 …"
uvicorn app.main:app --port 8000 &
BACKEND_PID=$!
trap 'kill $BACKEND_PID 2>/dev/null || true' EXIT

if [ "$MODE" = "backend" ]; then
  echo "后端已启动（Ctrl+C 退出）"
  wait $BACKEND_PID
  exit 0
fi

# ---------- 前端 ----------
cd "$ROOT/frontend"
if [ ! -d node_modules ]; then
  echo "安装前端依赖（首次运行，需要几分钟）…"
  npm install
fi
echo "启动前端 http://localhost:5173 …"
echo
echo "打开浏览器访问：http://localhost:5173  （Ctrl+C 同时停止前后端）"
npm run dev
