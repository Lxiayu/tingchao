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
        import httpx
        from openai import OpenAI
        # connect 超时快速失败；read 超时给长回复留余量（qwen-plus 长 JSON 偶发 >20s）
        # max_retries=0：重试由本模块控制，便于指数退避与状态观测
        _client = OpenAI(api_key=config.DASHSCOPE_API_KEY,
                         base_url=config.DASHSCOPE_BASE_URL,
                         timeout=httpx.Timeout(
                             connect=config.LLM_TIMEOUT_SECONDS,
                             read=config.LLM_READ_TIMEOUT_SECONDS,
                             write=10.0, pool=10.0),
                         max_retries=0)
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

# 运行时降级：API 异常（401/断网/限流）时切 mock，保证演示不中断。
# 半开恢复：降级后每 LLM_RECOVERY_PROBE_SECONDS 放行一次真实调用探测，
# 成功即恢复——避免"一次抖动永久 mock 到重启"。
degraded = {"active": False, "reason": "", "since": 0.0, "fail_streak": 0}


def _degraded_in_cooldown() -> bool:
    return degraded["active"] and (
        time.time() - degraded["since"]) < config.LLM_RECOVERY_PROBE_SECONDS


def use_mock() -> bool:
    """是否走 mock（显式配置或运行时降级冷却中）。冷却到期后允许半开探测。"""
    return config.LLM_MOCK or _degraded_in_cooldown()


def _mark_degraded(exc: Exception):
    degraded["active"] = True
    degraded["reason"] = f"{type(exc).__name__}: {str(exc)[:100]}"
    degraded["since"] = time.time()
    degraded["fail_streak"] = degraded.get("fail_streak", 0) + 1


def _clear_degraded():
    degraded.update(active=False, reason="", since=0.0, fail_streak=0)


def _retryable(exc: Exception) -> bool:
    """配置/模型类错误重试无意义；网络、超时、429、5xx 才值得退避重试。"""
    status = getattr(exc, "status_code", None)
    return status not in (400, 401, 403, 404)


# 运行时模型覆盖：A/B 开关用。只覆盖 main 档（情绪理解/回复生成）——light 档
# 已经是 flash，heavy 档预留。切换直接写 TIER_MODEL['main']，单一事实来源。
def set_main_model(name: str | None) -> str:
    """切换主档模型，返回切换后的名字。传 None 或 'default' 恢复配置默认值。

    注意：必须写回 TIER_MODEL['main']，而不是另存一份——双源真相会让
    current_main_model() 返回新值而其他读 TIER_MODEL 的地方拿到旧值，
    表现为"切换成功但模型没变"。
    """
    if not name or name.strip().lower() == 'default':
        TIER_MODEL['main'] = config.MODEL_MAIN
    else:
        TIER_MODEL['main'] = name.strip()
    return TIER_MODEL['main']


def current_main_model() -> str:
    return TIER_MODEL['main']


def model_usage() -> dict:
    """分模型用量与延迟，供前端 A/B 面板展示（成本论证要的数字）。"""
    out = {}
    for name, st in usage_stats["by_model"].items():
        out[name] = dict(st)
    out["_avg_latency_ms"] = avg_latency_ms()
    out["_calls"] = usage_stats["calls"]
    return out


def chat(system: str, user: str, tier: str = "main", json_mode: bool = False,
         temperature: float = 0.3, max_tokens: int = 1024) -> str:
    if config.LLM_MOCK:
        return _mock_reply(system, user, json_mode)
    # 降级冷却中：直接 mock，不再发请求；冷却到期则走下面做半开探测
    if degraded["active"] and _degraded_in_cooldown():
        return _mock_reply(system, user, json_mode)

    model = current_main_model() if tier == "main" else TIER_MODEL[tier]
    kwargs = {}
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    resp = None
    for attempt in range(config.LLM_MAX_ATTEMPTS):
        try:
            t0 = time.perf_counter()
            resp = _get_client().chat.completions.create(
                model=model,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}],
                temperature=temperature, max_tokens=max_tokens, **kwargs,
            )
            latency_ms = (time.perf_counter() - t0) * 1000
            if degraded["active"]:  # 半开探测成功 → 恢复真实模式
                _clear_degraded()
            break
        except Exception as e:  # API 层异常：可重试的指数退避，最终降级 mock
            if not _retryable(e) or attempt >= config.LLM_MAX_ATTEMPTS - 1:
                _mark_degraded(e)
                return _mock_reply(system, user, json_mode)
            time.sleep(0.4 * (2 ** attempt))  # 0.4s → 0.8s
    if resp is None:  # 理论上不可达，防御性兜底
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
                {"style": "共情安抚", "text": "非常抱歉给您带来不好的体验，我先为您核实订单与物流情况，请稍等。"},
                {"style": "方案直达", "text": "已收到您的反馈，我先为您登记核实，有结果第一时间同步给您。"},
            ],
            "actions": [{"tool": "create_ticket", "label": "创建售后工单"}],
        }, ensure_ascii=False)
    return "[MOCK] 请配置 DASHSCOPE_API_KEY 后获得真实 LLM 输出。"
