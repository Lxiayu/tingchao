"""LLM 客户端：百炼 DashScope（OpenAI 兼容），无 Key 自动 mock。

分级模型路由（Token 成本优化，官方考察方向 4）：
- light  → qwen-turbo：场景分类等轻任务
- main   → qwen-plus ：情绪理解、共情回复
- heavy  → qwen-max  ：复杂仲裁（预留）
"""
import json
import re
import time

from . import config

_client = None


def _get_client():
    global _client
    if _client is None:
        from openai import OpenAI
        _client = OpenAI(api_key=config.DASHSCOPE_API_KEY,
                         base_url=config.DASHSCOPE_BASE_URL)
    return _client


TIER_MODEL = {
    "light": config.MODEL_LIGHT,
    "main": config.MODEL_MAIN,
    "heavy": config.MODEL_HEAVY,
}

# 记录 token 用量与延迟（演示成本优化/可观测用）
usage_stats = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
               "by_model": {}, "total_latency_ms": 0.0}


def avg_latency_ms() -> float:
    return round(usage_stats["total_latency_ms"] / usage_stats["calls"], 1) \
        if usage_stats["calls"] else 0.0

# 运行时降级：API 异常（401/断网/限流）时切 mock，保证演示不中断
degraded = {"active": False, "reason": ""}


def use_mock() -> bool:
    """是否走 mock（显式配置或运行时已降级）。"""
    return config.LLM_MOCK or degraded["active"]


def _mark_degraded(exc: Exception):
    degraded["active"] = True
    degraded["reason"] = f"{type(exc).__name__}: {str(exc)[:100]}"


def chat(system: str, user: str, tier: str = "main", json_mode: bool = False,
         temperature: float = 0.3, max_tokens: int = 1024) -> str:
    if use_mock():
        return _mock_reply(system, user, json_mode)
    model = TIER_MODEL[tier]
    kwargs = {}
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    try:
        t0 = time.perf_counter()
        resp = _get_client().chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            temperature=temperature, max_tokens=max_tokens, **kwargs,
        )
        latency_ms = (time.perf_counter() - t0) * 1000
    except Exception as e:  # API 层任何异常（认证/网络/限流）→ 降级 mock
        _mark_degraded(e)
        return _mock_reply(system, user, json_mode)
    usage_stats["total_latency_ms"] += latency_ms
    if resp.usage:
        usage_stats["calls"] += 1
        usage_stats["prompt_tokens"] += resp.usage.prompt_tokens
        usage_stats["completion_tokens"] += resp.usage.completion_tokens
        m = usage_stats["by_model"].setdefault(model, {"calls": 0, "tokens": 0})
        m["calls"] += 1
        m["tokens"] += resp.usage.total_tokens
    return resp.choices[0].message.content or ""


def _try_parse_json(text: str) -> dict | None:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return None
        try:
            parsed = json.loads(m.group(0))
        except json.JSONDecodeError:
            return None
    return parsed if isinstance(parsed, dict) else None  # 只接受 JSON 对象


def chat_json(system: str, user: str, tier: str = "main", **kw) -> dict:
    text = chat(system, user, tier=tier, json_mode=True, **kw)
    parsed = _try_parse_json(text)
    if parsed is not None:
        return parsed
    # 解析失败：强化指令重试一次，仍失败则返回兜底结构（绝不抛给调用方）
    text = chat(system, user + "\n\n（注意：必须只输出一个合法 JSON 对象，不要输出任何其它文字）",
                tier=tier, json_mode=True, **kw)
    parsed = _try_parse_json(text)
    return parsed if parsed is not None else {"_raw": text, "_parse_error": True}


# ---------------- Mock 模式 ----------------
NEG_WORDS = ("坏", "破损", "投诉", "退款", "过敏", "发红", "刺痒", "生气", "差评",
             "急", "假货", "骗", "慢", "错", "漏发", "少发", "不满", "失望")
POS_WORDS = ("谢谢", "好的", "满意", "太好了", "辛苦", "感谢", "喜欢")


def _mock_reply(system: str, user: str, json_mode: bool) -> str:
    """无 API Key 时的规则回退：保证全链路可跑、可演示。"""
    if json_mode:
        neg = sum(user.count(w) for w in NEG_WORDS)
        pos = sum(user.count(w) for w in POS_WORDS)
        emotion = "愤怒" if neg >= 4 else "焦虑" if neg >= 2 else "满意" if pos > neg else "中性"
        score = max(0.05, min(0.95, 0.6 + 0.08 * pos - 0.12 * neg))
        return json.dumps({
            "emotion": emotion,
            "score": round(score, 2),
            "trend": "下降" if neg >= 2 else "平稳",
            "risk": "high" if neg >= 4 else "medium" if neg >= 2 else "low",
            "reasons": ["[MOCK] 基于关键词规则的估计，接入 DashScope 后为 LLM 真实分析"],
            "summary": "[MOCK] 买家咨询售后问题，情绪待真实模型分析",
            "strategy": "先共情安抚，再核实订单信息，给出明确解决时限",
            "replies": [
                {"style": "共情安抚", "text": "非常抱歉给您带来不好的体验！我马上为您核实处理，请您稍等，一定给您一个满意的解决方案。"},
                {"style": "方案直达", "text": "已经看到您的订单信息了，我这边直接为您登记补发/退款，预计24小时内处理完成，您看可以吗？"},
            ],
            "actions": [{"tool": "create_ticket", "label": "创建售后工单"}],
        }, ensure_ascii=False)
    return "[MOCK] 请配置 DASHSCOPE_API_KEY 后获得真实 LLM 输出。"
