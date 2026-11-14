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


# ─── 接地检查：数字/时效断言必须有来源依据 ───────────────────

def test_extract_claims_units():
    from app.guardrail import extract_claims
    # 归一化：个工作日/个小时 → 工作日/小时（与依据文本对齐，避免误报）
    assert extract_claims("24小时内补发，赔付50元，3个工作日到账") == \
        ["24小时", "50元", "3工作日"]


def test_grounding_passes_when_claims_supported():
    from app.guardrail import check_grounding
    r = check_grounding("我们会在24小时内为您处理", ["SOP：客服需在24小时内响应"])
    assert r["passed"] and r["ungrounded"] == []


def test_grounding_flags_fabricated_claim():
    from app.guardrail import check_grounding
    r = check_grounding("直接赔付您50元", ["补发政策：优先补发，无补偿条款"])
    assert not r["passed"] and "50元" in r["ungrounded"]


def test_grounding_without_numeric_claims_passes():
    from app.guardrail import check_grounding
    r = check_grounding("非常抱歉，我们会尽快为您处理", [])
    assert r["passed"] and r["claims"] == []


def test_extract_claims_money_hour_and_discount_formats():
    from app.guardrail import extract_claims
    claims = extract_claims("赔付¥799.0，24h内回电，另享8折")
    assert "¥799.0" in claims
    assert "24h" in claims
    assert "8折" in claims


def test_grounding_normalizes_ge_gongzuori():
    from app.guardrail import check_grounding
    # 回复"1-3工作日" 与 依据"1-3个工作日" 应视为一致（不误报）
    r = check_grounding("预计1-3工作日内到账", ["政策：退款1-3个工作日原路退回"])
    assert r["passed"], r


# ─── 日期/时间接地：与轨迹事实语料做日历匹配（演练/用户反馈的误判回归） ───

def test_date_and_time_grounded_against_trajectory_facts():
    from app.guardrail import check_grounding
    reply = "您的15元退款已于5月18日14:22通过原支付通道发起"
    facts = "order O123 paid_at 2026-05-18 14:22:00 paid_amount 15.0"
    r = check_grounding(reply, [facts])
    assert r["passed"], r


def test_standalone_day_grounded_by_any_matching_date():
    from app.guardrail import check_grounding
    r = check_grounding("已于18日完成打款", ["流水时间 2026-05-18 09:00"])
    assert r["passed"], r


def test_ungrounded_date_is_flagged():
    from app.guardrail import check_grounding
    r = check_grounding("已于5月20日退款", ["订单时间 2026-05-18"])
    assert not r["passed"] and "5月20日" in r["ungrounded"]


def test_duration_claim_not_treated_as_date():
    """'30日内报告'是时效而非日期：无依据时应被标记。"""
    from app.guardrail import check_grounding
    r = check_grounding("需在30日内报告", ["知识库：不良反应分级"])
    assert not r["passed"] and "30日" in r["ungrounded"]


def test_fabricated_serial_number_flagged():
    from app.guardrail import check_grounding
    r = check_grounding("流水号AL202405181422XXXX已同步", ["订单号 O123 时间 2026-05-18"])
    assert not r["passed"] and any("流水号" in u for u in r["ungrounded"])


def test_real_serial_number_passes():
    from app.guardrail import check_grounding
    r = check_grounding("流水号AL202405181422已同步", ["交易流水号 AL202405181422"])
    assert r["passed"], r
