"""本地候选引擎测试：槽位 / 填槽 / 排序 / 路由。"""
import json

import pytest

from app import suggestions


def _write_templates(tmp_path, items):
    p = tmp_path / "templates.json"
    p.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    return p


@pytest.fixture()
def _fake_context(monkeypatch):
    from app import sentiment, trajectory

    traj = {
        "session": {"session_id": "S1", "scene_major": "物流异常",
                    "scene_minor": "显示签收未收到"},
        "buyer_nick": "甲",
        "current_orders": [{
            "order_id": "O123", "tracking_no": "YT999", "courier": "圆通",
            "product_name": "测试面霜50ml", "paid_amount": 199.0,
            "shipped_at": "2026-05-01 09:00:00",
        }],
        "current_tickets": [],
        "buyer_overview": {"orders": []},
        "risk_level": 0,
    }
    messages = [
        {"seq": 1, "role": "买家", "text": "快递显示签收但我没收到", "sent_at": "2026-05-01 10:00:00"},
        {"seq": 2, "role": "客服", "text": "我帮您查一下", "sent_at": "2026-05-01 10:01:00"},
    ]
    monkeypatch.setattr(trajectory, "build_trajectory", lambda sid: traj)
    monkeypatch.setattr(trajectory, "get_messages", lambda sid: messages)
    monkeypatch.setattr(trajectory, "grounding_facts",
                        lambda t, m=None: "圆通 YT999 199.0 测试面霜50ml")
    monkeypatch.setattr(sentiment, "analyze_messages",
                        lambda msgs, upto_seq=None: {
                            "emotion": "中性", "score": 0.6, "curve": [],
                            "points": [], "trend": "平稳"})
    return traj, messages


def _base_template(**kw):
    base = {
        "id": "T1", "text": "已查到{快递公司}单号{物流单号}，您的{商品}显示签收，马上核实",
        "scene_major": "物流异常", "scene_minor": "显示签收未收到",
        "intent": "物流", "stage": "核实",
        "required_slots": ["物流单号", "商品"], "optional_slots": ["快递公司"],
        "source": "curated", "adoption": 0,
    }
    base.update(kw)
    return base


def test_extract_slots_from_facts(_fake_context):
    traj, _ = _fake_context
    slots = suggestions.extract_slots(traj)
    assert slots["订单号"] == "O123"
    assert slots["物流单号"] == "YT999"
    assert slots["商品"] == "测试面霜50ml"
    assert slots["金额"] == "199"
    assert slots["快递公司"] == "圆通"


def test_fill_drops_optional_clause():
    t = {"text": "您的{商品}已发出，目前{物流节点}，预计{预计时效}送达",
         "optional_slots": ["物流节点", "预计时效"]}
    text, missing = suggestions._fill(t, {"商品": "面霜"})
    assert "面霜" in text
    assert "目前" not in text and "预计" not in text
    assert missing == []


def test_fill_marks_required_missing():
    t = {"text": "您的{商品}已发出，单号{物流单号}",
         "optional_slots": []}
    text, missing = suggestions._fill(t, {"商品": "面霜"})
    assert "…" in text
    assert missing == ["物流单号"]


def test_suggest_local_with_slots(tmp_path, monkeypatch, _fake_context):
    p = _write_templates(tmp_path, [_base_template()])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    suggestions.reload_templates()
    out = suggestions.suggest("S1", 1)
    assert out["items"], out
    top = out["items"][0]
    assert "YT999" in top["text"] and "圆通" in top["text"] and "测试面霜50ml" in top["text"]
    assert top["missing"] == [] and top["sendable"] is True
    assert out["route"] == "local"


def test_missing_required_slot_routes_clarify(tmp_path, monkeypatch, _fake_context):
    traj, _ = _fake_context
    traj["current_orders"] = []
    p = _write_templates(tmp_path, [_base_template()])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    suggestions.reload_templates()
    out = suggestions.suggest("S1", 1)
    assert out["items"] and out["items"][0]["missing"]
    assert out["items"][0]["sendable"] is False
    assert out["route"] == "clarify"


def test_high_risk_routes_cloud(tmp_path, monkeypatch, _fake_context):
    traj, _ = _fake_context
    traj["risk_level"] = 2
    p = _write_templates(tmp_path, [_base_template()])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    suggestions.reload_templates()
    out = suggestions.suggest("S1", 1)
    assert out["route"] == "cloud"


def test_no_templates_routes_clarify(tmp_path, monkeypatch, _fake_context):
    monkeypatch.setattr(suggestions, "HISTORY_FILE", tmp_path / "none.json")
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none2.json")
    suggestions.reload_templates()
    out = suggestions.suggest("S1", 1)
    assert out["items"] == []
    assert out["route"] == "clarify"


def test_stage_of_closing_ack():
    msgs = [
        {"seq": 1, "role": "买家", "text": "发票怎么开"},
        {"seq": 2, "role": "客服", "text": "已为您登记，请查收"},
        {"seq": 3, "role": "买家", "text": "好的，谢谢"},
    ]
    assert suggestions.stage_of(msgs) == "收尾"


def test_closing_ack_returns_handled(tmp_path, monkeypatch, _fake_context):
    from app import trajectory
    p = _write_templates(tmp_path, [
        _base_template(id="T1", stage="核实"),
        {"id": "T2", "text": "后续有任何问题随时找我~", "scene_major": "其他服务",
         "scene_minor": "好评回访", "intent": "其他", "stage": "收尾",
         "required_slots": [], "optional_slots": [], "source": "curated", "adoption": 0},
    ])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    monkeypatch.setattr(trajectory, "get_messages", lambda sid: [
        {"seq": 1, "role": "买家", "text": "发票怎么开"},
        {"seq": 2, "role": "客服", "text": "已为您登记"},
        {"seq": 3, "role": "买家", "text": "好的，谢谢"},
    ])
    suggestions.reload_templates()
    out = suggestions.suggest("S1")
    assert out["status"] == "handled"
    assert out["items"] == []
    assert "收尾" in out["reason"]


def test_irony_routes_cloud(tmp_path, monkeypatch, _fake_context):
    from app import trajectory
    p = _write_templates(tmp_path, [_base_template()])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    monkeypatch.setattr(trajectory, "get_messages", lambda sid: [
        {"seq": 1, "role": "买家", "text": "算了，部分退多少", "sent_at": "2026-05-01 10:00:00"},
    ])
    suggestions.reload_templates()
    out = suggestions.suggest("S1")
    assert out["route"] == "cloud"
    assert "反讽" in out["reason"] or "隐含" in out["reason"]


def test_high_risk_excludes_closing_templates(tmp_path, monkeypatch, _fake_context):
    traj, _ = _fake_context
    traj["risk_level"] = 2
    p = _write_templates(tmp_path, [
        _base_template(id="T1", stage="核实"),
        {"id": "T2", "text": "祝您生活愉快~", "scene_major": "其他服务",
         "scene_minor": "好评回访", "intent": "其他", "stage": "收尾",
         "required_slots": [], "optional_slots": [], "source": "curated", "adoption": 0},
    ])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    suggestions.reload_templates()
    out = suggestions.suggest("S1", 1)
    assert all(i["stage"] != "收尾" for i in out["items"])
    assert out["route"] == "cloud"


def test_anger_routes_cloud(tmp_path, monkeypatch, _fake_context):
    from app import sentiment
    p = _write_templates(tmp_path, [_base_template()])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    monkeypatch.setattr(sentiment, "analyze_messages",
                        lambda msgs, upto_seq=None: {
                            "emotion": "愤怒", "score": 0.1, "curve": [],
                            "points": [], "trend": "下降"})
    suggestions.reload_templates()
    out = suggestions.suggest("S1", 1)
    assert out["route"] == "cloud"
    assert "情绪" in out["reason"]


def test_risk_reason_is_explicit(tmp_path, monkeypatch, _fake_context):
    traj, _ = _fake_context
    traj["risk_level"] = 3
    p = _write_templates(tmp_path, [_base_template()])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    suggestions.reload_templates()
    out = suggestions.suggest("S1", 1)
    assert out["route"] == "cloud"
    assert "风险" in out["reason"]


def test_stage_first_response_when_no_agent_message():
    msgs = [{"seq": 1, "role": "买家", "text": "在吗"}]
    assert suggestions.stage_of(msgs) == "首响"


def test_stage_verification_when_agent_asks_photo():
    msgs = [
        {"seq": 1, "role": "买家", "text": "包装破了"},
        {"seq": 2, "role": "客服", "text": "麻烦拍张照片给我核实一下"},
    ]
    assert suggestions.stage_of(msgs) == "核实"


def test_stage_promise_when_agent_gives_deadline():
    msgs = [
        {"seq": 1, "role": "买家", "text": "什么时候好"},
        {"seq": 2, "role": "客服", "text": "24小时内给您答复"},
    ]
    assert suggestions.stage_of(msgs) == "承诺"


def test_stage_plan_when_agent_mentions_refund():
    msgs = [
        {"seq": 1, "role": "买家", "text": "不想要了"},
        {"seq": 2, "role": "客服", "text": "可以为您申请退款"},
    ]
    assert suggestions.stage_of(msgs) == "方案"


def test_top3_limit_and_sorted(tmp_path, monkeypatch, _fake_context):
    p = _write_templates(tmp_path, [
        _base_template(id=f"T{i}", text=f"已查到{{快递公司}}单号{{物流单号}}，第{i}种处理")
        for i in range(1, 6)
    ])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    suggestions.reload_templates()
    out = suggestions.suggest("S1", 1)
    assert len(out["items"]) == 3
    scores = [i["match"] for i in out["items"]]
    assert scores == sorted(scores, reverse=True)


def test_guardrail_filters_absolute_claim(tmp_path, monkeypatch, _fake_context):
    p = _write_templates(tmp_path, [
        _base_template(id="BAD", text="保证100%有效，您放心用"),
    ])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    suggestions.reload_templates()
    out = suggestions.suggest("S1", 1)
    assert out["items"] == []
    assert out["route"] == "clarify"


def test_grounding_filters_unverified_slot_value(tmp_path, monkeypatch, _fake_context):
    from app import trajectory
    p = _write_templates(tmp_path, [
        _base_template(id="BAD", text="已为您申请{金额}元退款，请留意到账"),
    ])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    # 轨迹事实里没有金额 → 填进去的 199 无法溯源，候选应被剔除
    monkeypatch.setattr(trajectory, "grounding_facts",
                        lambda t, m=None: "圆通 YT999 测试面霜50ml")
    suggestions.reload_templates()
    out = suggestions.suggest("S1", 1)
    assert out["items"] == []


def test_curated_scene_outranks_mismatched_history(tmp_path, monkeypatch, _fake_context):
    p = _write_templates(tmp_path, [
        _base_template(id="HIT", source="history"),
        _base_template(id="MISS", source="history", scene_major="订单服务",
                       scene_minor="退款迟迟不到账"),
    ])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    suggestions.reload_templates()
    out = suggestions.suggest("S1", 1)
    assert out["items"][0]["template_id"] == "HIT"


def test_upto_seq_truncates_context(tmp_path, monkeypatch, _fake_context):
    from app import trajectory
    p = _write_templates(tmp_path, [_base_template()])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    monkeypatch.setattr(trajectory, "get_messages", lambda sid: [
        {"seq": 1, "role": "买家", "text": "快递显示签收但我没收到"},
        {"seq": 2, "role": "客服", "text": "麻烦拍照核实"},
        {"seq": 3, "role": "买家", "text": "好的，谢谢"},
    ])
    suggestions.reload_templates()
    assert suggestions.suggest("S1", 1)["stage"] == "首响"
    assert suggestions.suggest("S1")["stage"] == "收尾"


def test_routing_metrics_counts_one_call(tmp_path, monkeypatch, _fake_context):
    before = suggestions.routing_metrics()["total"]
    p = _write_templates(tmp_path, [_base_template()])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    suggestions.reload_templates()
    suggestions.suggest("S1", 1)
    after = suggestions.routing_metrics()
    assert after["total"] == before + 1



def test_live_returns_handled_when_agent_replied(_fake_context):
    out = suggestions.suggest("S1")  # fixture: buyer seq1 -> agent seq2
    assert out["status"] == "handled"
    assert out["route"] == "handled"
    assert out["items"] == []
    assert out["target"]["seq"] == 1
    assert out["last_agent"]["seq"] == 2


def test_live_targets_last_unanswered_buyer(tmp_path, monkeypatch, _fake_context):
    from app import trajectory
    p = _write_templates(tmp_path, [_base_template()])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    monkeypatch.setattr(trajectory, "get_messages", lambda sid: [
        {"seq": 1, "role": "买家", "text": "在吗"},
        {"seq": 2, "role": "客服", "text": "在的"},
        {"seq": 3, "role": "买家", "text": "快递显示签收但我没收到"},
    ])
    suggestions.reload_templates()
    out = suggestions.suggest("S1")
    assert out["status"] == "pending"
    assert out["target"]["seq"] == 3
    assert out["last_agent"]["seq"] == 2
    assert out["items"]


def test_item_carries_judgement_fields(tmp_path, monkeypatch, _fake_context):
    p = _write_templates(tmp_path, [_base_template()])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    suggestions.reload_templates()
    out = suggestions.suggest("S1", 1)
    top = out["items"][0]
    assert top["why"]
    assert top["matched"]["scene"] is True
    assert "物流单号" in top["matched"]["slots"]
    assert top["source_detail"]["kind"] == "curated"


def test_generic_template_filtered_in_verification_stage(tmp_path, monkeypatch, _fake_context):
    from app import trajectory
    p = _write_templates(tmp_path, [{
        "id": "G1", "text": "好的亲，马上为您查询，请稍等1-2分钟哦~",
        "scene_major": "物流异常", "scene_minor": "显示签收未收到",
        "intent": "物流", "stage": "核实",
        "required_slots": [], "optional_slots": [],
        "source": "history", "source_count": 20,
    }])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    monkeypatch.setattr(trajectory, "get_messages", lambda sid: [
        {"seq": 1, "role": "买家", "text": "显示签收但我没收到"},
        {"seq": 2, "role": "客服", "text": "麻烦拍张照片核实一下"},
        {"seq": 3, "role": "买家", "text": "照片发了"},
    ])
    suggestions.reload_templates()
    out = suggestions.suggest("S1")
    assert out["items"] == []


@pytest.mark.parametrize("text,expected", [
    ("好的，谢谢", True),
    ("刚看到银行短信了，到了到了，谢谢哈", True),
    ("不错，谢谢", True),
    ("拍好发你了，你们仓库也太不细心了", False),
    ("包装破了", False),
    ("在吗", False),
    ("随便你们，反正我钱要定了", False),
    ("好的，但退款什么时候到？", False),
    ("可以，帮我退", False),
    ("那个，必须给我个说法", False),
    ("我收到货了", False),
])
def test_closing_ack_heuristic(text, expected):
    assert suggestions._is_closing_ack(text) is expected


def test_extract_missing_item_from_buyer_text(_fake_context):
    traj, _ = _fake_context
    msgs = [{"role": "买家", "text": "下单时页面写赠测试修护精华小样5ml，包裹里没有"}]
    slots = suggestions.extract_slots(traj, msgs)
    assert slots["缺失商品"] == "测试修护精华小样5ml"


def test_missing_item_falls_back_to_order_product(_fake_context):
    traj, _ = _fake_context
    slots = suggestions.extract_slots(traj, [{"role": "买家", "text": "在吗"}])
    assert slots["缺失商品"] == "测试面霜50ml"


def test_greeting_only_uses_first_response_template(tmp_path, monkeypatch, _fake_context):
    from app import trajectory
    p = _write_templates(tmp_path, [
        {"id": "SPEC", "text": "亲亲混干皮推荐咱家修护套装~", "scene_major": "物流异常",
         "scene_minor": "显示签收未收到", "intent": "咨询", "stage": "通用",
         "required_slots": [], "optional_slots": [], "source": "history"},
        {"id": "HELLO", "text": "在的~ 您先说说具体想咨询哪款，或遇到什么问题~",
         "scene_major": "", "scene_minor": "", "intent": "其他", "stage": "首响",
         "required_slots": [], "optional_slots": [], "source": "curated"},
    ])
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    monkeypatch.setattr(trajectory, "get_messages", lambda sid: [
        {"seq": 1, "role": "买家", "text": "在吗？啊"},
    ])
    suggestions.reload_templates()
    out = suggestions.suggest("S1")
    assert out["items"] and out["items"][0]["template_id"] == "HELLO"
