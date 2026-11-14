#!/usr/bin/env bash
# 听潮 · 一键启动
# 用法：
#   ./start.sh            # 自动：有 frontend/dist → 单端口(8000，无需 Node)；否则 dev 双进程
#   ./start.sh reload     # 换数据集后重灌：schema 校验 → ETL → 商品目录自动更新 → 启动
#   ./start.sh dev        # 强制开发模式（后端 8000 + 前端 5173 热更新）
#   ./start.sh prod       # 强制单端口（需先构建 frontend/dist）
#   ./start.sh backend    # 只起后端（用于 API 验证）
#
# 无需 API Key 也能跑：未配置 .env 时自动进入 Mock 模式（规则层演示，0 token）。

set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
MODE="${1:-auto}"
RELOAD=0
if [ "$MODE" = "reload" ]; then RELOAD=1; MODE=auto; fi

echo "=== 听潮 · AI 客服工作台 ==="

# ---------- 工具函数 ----------
free_port() {  # 从 $1 起找第一个空闲端口
  local p=$1
  while "$PY" -c "import socket,sys; s=socket.socket(); r=s.connect_ex(('127.0.0.1',$p)); s.close(); sys.exit(0 if r==0 else 1)" 2>/dev/null; do
    p=$((p + 1))
  done
  echo "$p"
}

# ---------- 0. Python 版本 ----------
PY=python3
command -v "$PY" >/dev/null 2>&1 || PY=python
if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
  echo "❌ 需要 Python 3.10+（当前：$($PY -V 2>&1)）"
  exit 1
fi

# ---------- 1. 后端环境 ----------
cd "$ROOT/backend"
if [ ! -d .venv ]; then
  echo "[1/4] 创建 Python 虚拟环境…"
  "$PY" -m venv .venv
fi
if [ -f .venv/bin/activate ]; then
  source .venv/bin/activate
elif [ -f .venv/Scripts/activate ]; then   # Windows git bash
  source .venv/Scripts/activate
else
  echo "❌ 虚拟环境损坏，请删除 backend/.venv 后重试"
  exit 1
fi
if ! python -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
  echo "❌ 虚拟环境 Python 版本过低，请删除 backend/.venv 后重试"
  exit 1
fi

echo "[2/4] 安装后端依赖…"
if ! pip install -q -r requirements.txt; then
  echo "⚠️  pip 安装失败（可能是断网）——尝试用已装依赖继续…"
  if ! python -c "import fastapi, uvicorn, openpyxl, snownlp, numpy" 2>/dev/null; then
    echo "❌ 依赖不完整且无法安装：请检查网络或 pip 源"
    exit 1
  fi
fi

# ---------- 2. 数据 ----------
if [ "$RELOAD" = "1" ] || [ ! -f data/beauty.db ]; then
  if [ "$RELOAD" = "1" ]; then
    echo "[3/4] 重灌数据集（python -m app.etl）…"
  else
    echo "[3/4] 官方业务数据入库（首次运行）…"
  fi
  if ! python -m app.etl; then
    if [ -f data/beauty.db.bak ]; then
      echo "⚠️  ETL 失败，回滚到备份库 beauty.db.bak"
      cp data/beauty.db.bak data/beauty.db
    else
      echo "❌ ETL 失败且无备份；请先运行 python -m app.etl --check 校验数据集"
      exit 1
    fi
  fi
else
  echo "[3/4] 数据库已就绪（data/beauty.db）"
  if [ data/business_data.xlsx -nt data/beauty.db ]; then
    echo "      提示：数据集比数据库新——换数据请运行：./start.sh reload"
  fi
fi

if [ ! -f .env ]; then
  echo "      提示：未配置 backend/.env → 以 Mock 模式运行（规则层全链路可演示，0 token）"
fi

# ---------- 3. 启动后端 ----------
BACKEND_PORT=$(free_port 8000)
echo "[4/4] 启动后端 http://127.0.0.1:$BACKEND_PORT …"
export VITE_API_TARGET="http://localhost:$BACKEND_PORT"
uvicorn app.main:app --port "$BACKEND_PORT" &
BACKEND_PID=$!
cleanup() {
  kill "$BACKEND_PID" 2>/dev/null || true
  pkill -P $$ 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# 健康检查（端口占用/启动失败时给出可操作提示）
for _ in $(seq 1 40); do
  if curl -fsS "http://127.0.0.1:$BACKEND_PORT/api/health" >/dev/null 2>&1; then
    break
  fi
  sleep 0.25
done
if ! curl -fsS "http://127.0.0.1:$BACKEND_PORT/api/health" >/dev/null 2>&1; then
  echo "❌ 后端未就绪。检查端口占用：lsof -iTCP:$BACKEND_PORT -sTCP:LISTEN"
  exit 1
fi

if [ "$MODE" = "backend" ]; then
  echo "后端已启动（Ctrl+C 退出）"
  wait "$BACKEND_PID"
  exit 0
fi

# ---------- 4. 前端 ----------
HAS_DIST=0
[ -d "$ROOT/frontend/dist" ] && HAS_DIST=1

if [ "$MODE" = "prod" ] && [ "$HAS_DIST" != "1" ]; then
  echo "❌ prod 模式需要先构建前端：cd frontend && npm install && npm run build"
  exit 1
fi

if [ "$MODE" = "prod" ] || { [ "$MODE" = "auto" ] && [ "$HAS_DIST" = "1" ]; }; then
  echo
  echo "✅ 单端口模式：打开 http://127.0.0.1:$BACKEND_PORT"
  echo "   前端由后端托管，无需 Node（如前端代码有更新：cd frontend && npm run build）"
  wait "$BACKEND_PID"
  exit 0
fi

# dev 模式：Vite 热更新
cd "$ROOT/frontend"
if [ ! -d node_modules ]; then
  echo "安装前端依赖（首次运行，需要几分钟）…"
  PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install
fi
FRONTEND_PORT=$(free_port 5173)
echo "启动前端 http://localhost:$FRONTEND_PORT …"
echo
echo "打开浏览器访问：http://localhost:$FRONTEND_PORT  （Ctrl+C 同时停止前后端）"
VITE_PORT="$FRONTEND_PORT" npm run dev -- --port "$FRONTEND_PORT"
