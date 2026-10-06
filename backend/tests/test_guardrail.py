"""M3 回复合规护栏测试：医疗宣称 / 绝对化承诺 / 虚构单号拦截与改写。"""
from app.guardrail import check_reply, rewrite


def test_detects_medical_claim():
    r = check_reply("这个精华可以抗敏消炎，帮你治疗皮炎") or {}
    assert r.get("passed") is False
    assert "医疗宣称" in [h.get("type") for h in (r.get("hits") or [])]


def test_detects_absolute_promise():
    r = check_reply("保证100%治好，彻底根治") or {}
    assert r.get("passed") is False
    assert "绝对化承诺" in [h.get("type") for h in (r.get("hits") or [])]


def test_detects_fabricated_order_number():
    r = check_reply("您的订单 6920411786607705281 已发货",
                    known_ids={"6920411786607705999"}) or {}
    assert r.get("passed") is False
    assert "疑似虚构单号" in [h.get("type") for h in (r.get("hits") or [])]


def test_allows_known_order_number():
    r = check_reply("您的订单 6920411786607705281 已发货",
                    known_ids={"6920411786607705281"}) or {}
    assert r.get("passed") is True


def test_allows_clean_reply():
    r = check_reply("非常抱歉给您带来不好的体验，我们已为您登记补发，预计 24 小时内发出") or {}
    assert r.get("passed") is True
    assert (r.get("hits") or []) == []


def test_rewrite_removes_medical_claims_and_adds_referral():
    hits = (check_reply("这个可以抗敏") or {}).get("hits") or []
    out = rewrite("这个可以抗敏", hits)
    assert "抗敏" not in out
    assert "皮肤科" in out or "医生" in out      # 医疗改写须附就医转介句


def test_rewrite_replaces_fabricated_number():
    hits = (check_reply("订单 6920411786607705281 已发出",
                        known_ids=set()) or {}).get("hits") or []
    out = rewrite("订单 6920411786607705281 已发出", hits)
    assert "6920411786607705281" not in out


# ─── 回归：改写不得破坏正常句子（审查发现） ─────────────────

def test_rewrite_no_doubled_words_and_keeps_meaning():
    text = "我们保证100%正品，请放心选购"
    hits = (check_reply(text) or {}).get("hits") or []
    out = rewrite(text, hits)
    assert "保证" not in out and "100%" not in out
    assert "我们我们" not in out and "会尽力会尽力" not in out
    assert "正品" in out and "放心" in out


def test_rewrite_keeps_permanent_removal_reasonable():
    text = "我们会永久下架该问题批次"
    hits = (check_reply(text) or {}).get("hits") or []
    out = rewrite(text, hits)
    assert "永久" not in out
    assert "下架该问题批次" in out
