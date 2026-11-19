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
# 主档默认改成 qwen-flash：实测同一 payload 延迟 16.5s -> 4.9s（3.4x），
# 输出 token 699 -> 602，JSON 完整性与字段齐全度一致，成本约 1/6。
# 情绪判定在边界案例上与 plus 有差异（plus 焦虑 / flash 不满，两者都说得通），
# 故保留 /api/llm/main-model 开关，路演时可当场切回 plus 做 A/B。
MODEL_MAIN = os.getenv("MODEL_MAIN", "qwen-flash")        # 情绪理解/回复生成
MODEL_HEAVY = os.getenv("MODEL_HEAVY", "qwen-max")        # 复杂风险仲裁（预留）

# 无 API Key 时自动进入 mock 模式（保证系统随时可演示）
LLM_MOCK = os.getenv("LLM_MOCK", "").lower() in ("1", "true") or not DASHSCOPE_API_KEY

# LLM 调用韧性（现场演示防卡死）：连接超时 / 读超时 / 重试 / 降级恢复探测间隔
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT", "20"))          # 连接超时（快速失败）
LLM_READ_TIMEOUT_SECONDS = float(os.getenv("LLM_READ_TIMEOUT", "60"))  # 读超时（长回复留余量）
LLM_MAX_ATTEMPTS = int(os.getenv("LLM_MAX_ATTEMPTS", "3"))
LLM_RECOVERY_PROBE_SECONDS = float(os.getenv("LLM_RECOVERY_PROBE_SECONDS", "120"))

# RAG 开关（A/B 评测用：置 1 时完全不注入知识库，其余流程不变）
RAG_DISABLED = os.getenv("RAG_DISABLED", "").lower() in ("1", "true")
