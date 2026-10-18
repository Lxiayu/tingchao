"""全局配置：路径、模型、环境变量。"""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent  # backend/
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
XLSX_PATH = DATA_DIR / "business_data.xlsx"
DB_PATH = DATA_DIR / "beauty.db"

# 百炼 DashScope（OpenAI 兼容模式）
DASHSCOPE_API_KEY = os.getenv("DASHSCOPE_API_KEY", "")
DASHSCOPE_BASE_URL = os.getenv(
    "DASHSCOPE_BASE_URL",
    "https://dashscope.aliyuncs.com/compatible-mode/v1",
)

# 分级模型路由（Token 成本优化：轻任务用小模型）
# 注意：百炼工作空间可能调整模型供给（qwen-turbo 已在本工作空间下架），
# 轻档默认 qwen-flash（可用且更便宜：0.15/1.5 元每百万 token）
MODEL_LIGHT = os.getenv("MODEL_LIGHT", "qwen-flash")      # 场景分类/裁判等轻任务
MODEL_MAIN = os.getenv("MODEL_MAIN", "qwen-plus")         # 情绪理解/回复生成
MODEL_HEAVY = os.getenv("MODEL_HEAVY", "qwen-max")        # 复杂风险仲裁（预留）

# 无 API Key 时自动进入 mock 模式（保证系统随时可演示）
LLM_MOCK = os.getenv("LLM_MOCK", "").lower() in ("1", "true") or not DASHSCOPE_API_KEY
