"""多模态图片解析测试：VL 响应归一化与失败兜底（不触真实 API）。"""
import pytest

from app import vision


def test_normalize_maps_unknown_category_to_other():
    out = vision._normalize({"category": "随便写的类目", "description": "一张照片"})
    assert out["category"] == "其他"


def test_normalize_fills_defaults_for_missing_fields():
    out = vision._normalize({"category": "破损"})
    assert out["category"] == "破损"
    assert out["description"] == ""
    assert out["risk_hint"] == ""
    assert out["suggested_action"] == ""
    assert out["evidence_quality"] in ("清晰", "模糊", "疑似合成或修图", "未知")


def test_normalize_rejects_non_dict():
    out = vision._normalize("这不是对象")
    assert out["category"] == "其他"
    assert out["error"]


def test_skin_category_forces_medical_referral():
    """皮肤类图片必须带就医/留存提示（合规红线）。"""
    out = vision._normalize({"category": "皮肤状况", "description": "面部泛红"})
    assert "就医" in out["suggested_action"] or "归档" in out["suggested_action"]


def test_analyze_image_degrades_gracefully_without_key(monkeypatch):
    from app import config
    monkeypatch.setattr(config, "LLM_MOCK", True)
    out = vision.analyze_image(b"\x89PNG\r\n\x1a\nfake", "image/png")
    assert out["category"] == "其他"
    assert out["error"]  # mock 模式下明确标注未解析，不假装成功


# ─── 多模态不良反应取证：皮肤类图片 → 建议法定分级 ───────────

def test_skin_image_with_severe_cue_maps_to_15_day_channel():
    from app.compliance import assess_adverse_image
    out = assess_adverse_image({
        "category": "皮肤状况",
        "description": "面部红肿溃烂，买家称已去医院皮肤科就诊",
        "risk_hint": "疑似不良反应，需就医并归档",
    })
    assert out and out["is_adverse"] is True
    assert out["level"] == "严重"
    assert out["deadline_days"] == 15
    assert "第二十三条" in out["basis"]
    assert "溃烂" in out["cues"]
    assert "复核" in out["note"]


def test_skin_image_mild_maps_to_general_channel():
    from app.compliance import assess_adverse_image
    out = assess_adverse_image({"category": "皮肤状况",
                                "description": "面颊轻微泛红，无明显不适"})
    assert out and out["level"] == "一般"
    assert out["deadline_days"] == 30


def test_non_skin_image_has_no_adverse_assessment():
    from app.compliance import assess_adverse_image
    assert assess_adverse_image({"category": "物流面单", "description": "快递单号"}) is None
    assert assess_adverse_image({"category": "破损", "description": "瓶身破裂"}) is None


def test_analyze_image_attaches_adverse_assessment_on_success(monkeypatch):
    """VL 成功返回皮肤类图片时，结果应带 adverse_assessment（不经真实 API）。"""
    class _Resp:
        class _Choice:
            class _Msg:
                content = ('{"category":"皮肤状况","description":"面部红肿溃烂，已就医",'
                           '"risk_hint":"疑似不良反应","suggested_action":"建议就医并归档留存",'
                           '"evidence_quality":"清晰"}')
            message = _Msg()
        choices = [_Choice()]
        usage = None

    class _Client:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    return _Resp()

    from app import config
    monkeypatch.setattr(config, "LLM_MOCK", False)
    monkeypatch.setattr(vision, "_get_client", lambda: _Client())
    out = vision.analyze_image(b"\x89PNGfake", "image/png")
    assert out["category"] == "皮肤状况"
    assert out["adverse_assessment"]["level"] == "严重"
    assert out["adverse_assessment"]["deadline_days"] == 15
