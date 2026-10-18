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
