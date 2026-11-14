"""M2 不良反应合规助手测试：法定分级 / 倒计时 / 第24条字段映射。"""
from datetime import datetime

from app.compliance import build_compliance_card, classify_adverse


# ─── 法定分级（第23条：30/15/3 日） ───────────────────────────

def test_classify_severe_when_medical_visit():
    r = classify_adverse({"是否就医": "是", "症状描述": "全脸发红"}, batch_count=1) or {}
    assert r.get("level") == "严重"
    assert r.get("deadline_days") == 15


def test_classify_general_by_default():
    r = classify_adverse({"是否就医": "否", "症状描述": "起小颗粒疹子伴瘙痒"}, batch_count=1) or {}
    assert r.get("level") == "一般"
    assert r.get("deadline_days") == 30


def test_classify_social_impact_when_batch_cluster():
    r = classify_adverse({"是否就医": "否", "症状描述": "起疹子"}, batch_count=2) or {}
    assert r.get("level") == "较大社会影响"
    assert r.get("deadline_days") == 3


def test_classify_severe_on_hospital_cue_in_symptom():
    r = classify_adverse({"是否就医": "否", "症状描述": "已去医院皮肤科就诊"},
                         batch_count=1) or {}
    assert r.get("level") == "严重"
    assert r.get("deadline_days") == 15


# ─── 合规卡片：倒计时与字段采集 ─────────────────────────────

def _ticket():
    return {
        "ticket_id": "BLFY70604980", "ticket_type": "不良反应",
        "buyer_nick": "测试**", "created_at": "2026-05-08 19:27:11",
        "detail": {
            "年龄": "32", "肤质": "干性肌肤", "不适部位": "全脸",
            "症状描述": "全脸发红、起小颗粒疹子，伴瘙痒",
            "用后多久出现": "8小时", "使用商品": "测试修护精华双支装",
            "产品批次号": "26C14", "是否停用": "暂时停用", "是否就医": "是",
        },
    }


def test_card_days_left_counts_from_as_of():
    card = build_compliance_card(_ticket(), batch_count=1,
                                 as_of=datetime(2026, 5, 9, 12, 0, 0)) or {}
    legal = card.get("legal") or {}
    assert legal.get("level") == "严重"
    assert legal.get("deadline_days") == 15
    assert legal.get("days_left") == 14          # 5-8 19:27 +15日 到期，剩 14 天余
    assert "第二十三条" in str(legal.get("basis", ""))


def test_card_collects_legal_fields_and_lists_missing():
    card = build_compliance_card(_ticket(), batch_count=1,
                                 as_of=datetime(2026, 5, 9, 12, 0, 0)) or {}
    fields = {f.get("legal"): f for f in (card.get("fields") or [])}
    assert fields.get("生产批号", {}).get("value") == "26C14"
    assert fields.get("症状或者体征", {}).get("collected") is True
    missing = card.get("missing") or []
    assert "开始使用日期" in missing
    assert "注册/备案编号" in missing
    assert card.get("collected_n", 0) >= 8
    assert card.get("total_n", 0) == 12          # 第24条记录字段共 12 项


def test_card_report_pack_aligned_with_legal_field_names():
    card = build_compliance_card(_ticket(), batch_count=1,
                                 as_of=datetime(2026, 5, 9, 12, 0, 0)) or {}
    pack = card.get("report_pack") or {}
    assert pack.get("生产批号") == "26C14"
    assert pack.get("不良反应严重程度") == "严重"
    assert pack.get("所使用化妆品名称") == "测试修护精华双支装"


# ─── 回归：分类容错与异常输入（审查发现） ───────────────────

def test_classify_severe_on_disfigurement_cue():
    r = classify_adverse({"是否就医": "否", "症状描述": "使用后出现溃烂"},
                         batch_count=1) or {}
    assert r.get("level") == "严重"


def test_classify_tolerates_bool_and_missing_fields():
    r = classify_adverse({"是否就医": True}, batch_count=1) or {}
    assert r.get("level") == "严重"
    r2 = classify_adverse({}, batch_count=1) or {}
    assert r2.get("level") == "一般"


def test_card_survives_malformed_created_at():
    t = _ticket()
    t["created_at"] = "not-a-date"
    card = build_compliance_card(t, batch_count=1,
                                 as_of=datetime(2026, 5, 9)) or {}
    legal = card.get("legal") or {}
    assert legal.get("days_left") is None        # 倒计时降级，不抛异常
    assert card.get("fields")                    # 字段清单照常输出
    assert "人工" in str(legal.get("countdown_note", ""))


def test_card_disclaimer_present():
    card = build_compliance_card(_ticket(), batch_count=1,
                                 as_of=datetime(2026, 5, 9, 12)) or {}
    assert "复核" in str((card.get("legal") or {}).get("disclaimer", ""))


# ─── 第二十一条：平台 7 日转交 + 报告草稿 ─────────────────────

def test_platform_transfer_seven_day_clock():
    card = build_compliance_card(_ticket(), batch_count=1,
                                 as_of=datetime(2026, 5, 9, 12)) or {}
    pt = (card.get("legal") or {}).get("platform_transfer") or {}
    assert pt.get("days") == 7
    assert pt.get("deadline_at")                     # 有起算点即有转交时限
    assert pt.get("days_left") is not None
    assert "第二十一条" in str(pt.get("basis", ""))


def test_report_draft_contains_fields_and_disclaimer():
    card = build_compliance_card(_ticket(), batch_count=1,
                                 as_of=datetime(2026, 5, 9, 12)) or {}
    draft = card.get("report_draft") or ""
    assert "化妆品不良反应报告" in draft
    assert "第二十三条" in draft and "第二十四条" in draft
    assert "症状或者体征" in draft
    assert "复核" in draft                            # 免责声明在草稿内
