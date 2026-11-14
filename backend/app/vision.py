"""多模态图片证据解析：qwen3-vl 分析买家上传图片（破损/色号/皮肤/面单）。

设计原则：
- 只描述图片中可见事实，不推测买家意图、不做医学判断
- 皮肤类图片强制附"建议就医 / 归档留存"（合规红线，与不良反应 SOP 一致）
- 标注"疑似合成或修图"的证据质量（电商假凭证举证场景）
- 无 Key / 调用失败时优雅降级并标注 error，不假装解析成功
"""
import base64
import json
import os
import re

from . import compliance, config
from .llm import use_mock

VISION_MODEL = os.getenv("MODEL_VISION", "qwen3-vl-plus")
CATEGORIES = ("破损", "色号对比", "皮肤状况", "物流面单", "其他")
QUALITIES = ("清晰", "模糊", "疑似合成或修图")

VISION_SYSTEM = """你是美妆电商客服工作台的图片证据分析助手。分析买家上传的图片，只输出 JSON：
{"category": "破损|色号对比|皮肤状况|物流面单|其他",
 "description": "客观描述图片中可见内容（60 字内）",
 "risk_hint": "可能关联的业务风险（如物流破损理赔/错发色号/不良反应记录/风控核实），无则空串",
 "suggested_action": "给客服的下一步建议（一句话）",
 "evidence_quality": "清晰|模糊|疑似合成或修图"}

要求：
- 只描述图片中可见的事实，不推测买家意图，不做任何医学判断
- 皮肤类图片的 suggested_action 必须包含"建议就医"或"归档留存"
- 若图片存在拼接、修图、文字覆盖等痕迹，evidence_quality 标注"疑似合成或修图"，并在 description 中说明
"""

_client = None


def _get_client():
    global _client
    if _client is None:
        import httpx
        from openai import OpenAI
        _client = OpenAI(api_key=config.DASHSCOPE_API_KEY,
                         base_url=config.DASHSCOPE_BASE_URL,
                         timeout=httpx.Timeout(connect=10.0, read=60.0,
                                               write=10.0, pool=10.0),
                         max_retries=0)
    return _client


def _normalize(raw) -> dict:
    """VL 输出归一化：非法类目归"其他"，缺失字段补空，皮肤类强制转介句。"""
    if not isinstance(raw, dict):
        return {"category": "其他", "description": "", "risk_hint": "",
                "suggested_action": "", "evidence_quality": "未知",
                "error": "VL 返回非结构化结果"}
    category = raw.get("category") if raw.get("category") in CATEGORIES else "其他"
    quality = raw.get("evidence_quality") if raw.get("evidence_quality") in QUALITIES else "未知"
    out = {
        "category": category,
        "description": str(raw.get("description") or ""),
        "risk_hint": str(raw.get("risk_hint") or ""),
        "suggested_action": str(raw.get("suggested_action") or ""),
        "evidence_quality": quality,
    }
    if category == "皮肤状况" and not any(k in out["suggested_action"] for k in ("就医", "归档")):
        out["suggested_action"] = (out["suggested_action"] + " 建议就医并归档留存").strip()
    return out


def analyze_image(image_bytes: bytes, mime: str = "image/jpeg") -> dict:
    """分析单张图片，返回归一化结果（含 error 字段表示未成功解析）。"""
    if use_mock():
        return {**_normalize(None), "error": "Mock 模式：未配置 API Key，图片解析未执行"}
    if not image_bytes:
        return {**_normalize(None), "error": "空图片"}
    b64 = base64.b64encode(image_bytes).decode()
    try:
        resp = _get_client().chat.completions.create(
            model=VISION_MODEL,
            messages=[
                {"role": "system", "content": VISION_SYSTEM},
                {"role": "user", "content": [
                    {"type": "text", "text": "请分析这张买家上传的图片。"},
                    {"type": "image_url",
                     "image_url": {"url": f"data:{mime};base64,{b64}"}},
                ]},
            ],
            temperature=0.1, max_tokens=300,
            response_format={"type": "json_object"},
        )
        text = resp.choices[0].message.content or ""
        parsed = None
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", text, re.S)
            parsed = json.loads(m.group(0)) if m else None
        out = _normalize(parsed)
        # 多模态不良反应取证：皮肤类图片 → 建议法定分级（辅助工单定级）
        out["adverse_assessment"] = compliance.assess_adverse_image(out)
        if resp.usage:
            out["usage"] = {"model": VISION_MODEL, "tokens": resp.usage.total_tokens}
        return out
    except Exception as e:  # 网络/认证/模型不可用：优雅降级并标注
        return {**_normalize(None), "error": f"{type(e).__name__}: {str(e)[:80]}"}
