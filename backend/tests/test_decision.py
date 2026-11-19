"""决策模型 Provider 测试：契约 / 硬规则不可覆盖 / 备份路径 / 熔断。

重点验证用户要求的"模型出问题也能演示"：
  - 模型未配置 → 走规则保底，行为与原 suggestions._route 一致
  - 模型进程退出 / 超时 / 返回坏 JSON → 自动回落规则，不抛异常
  - 连续失败 → 熔断，后续请求直接走规则，不再浪费时间拉起进程
  - 硬规则命中（风险/愤怒/反讽）→ 模型无权改写，即使它返回 local
"""
import json

import pytest

from app import decision, suggestions


@pytest.fixture()
def _ctx():
    return {
        "schema_version": "decision-ctx-v1",
        "request_id": "abc123",
        "session": {"session_id": "S1", "platform": "taobao",
                    "reply_status": "pending", "scene_major": "物流异常",
                    "scene_minor": "显示签收未收到", "stage": "核实",
                    "risk_level": 0, "risk_signals": []},
        "messages": [{"seq": 1, "role": "买家", "text": "快递显示签收但我没收到"},
                     {"seq": 2, "role": "客服", "text": "我帮您查一下"}],
        "local": {"emotion": "中性", "score": 0.4, "trend": "平稳", "irony": False},
        "candidates": [
            {"candidate_id": "T1", "text": "已查到单号显示签收，我联系网点核实",
             "source": "history", "scene_minor": "显示签收未收到", "stage": "核实",
             "missing_slots": [], "rule_match": 0.82},
            {"candidate_id": "T2", "text": "后续有任何问题随时找我哦",
             "source": "history", "scene_minor": "", "stage": "收尾",
             "missing_slots": [], "rule_match": 0.21},
        ],
    }


@pytest.fixture(autouse=True)
def _reset():
    decision.reset_provider()
    yield
    decision.reset_provider()


# ----------------------------------------------------------- 规则保底


def test_default_provider_is_rule(monkeypatch):
    """默认（不设环境变量）必须是规则保底，行为与原逻辑一致。"""
    monkeypatch.delenv("DECISION_PROVIDER", raising=False)
    monkeypatch.delenv("DECISION_CMD", raising=False)
    p = decision.get_provider()
    assert isinstance(p, decision.RuleProvider)


def test_rule_provider_matches_suggestions_route(_ctx):
    """规则 Provider 的路由必须与 suggestions._route 完全一致（保底不等同于变差）。"""
    out = decision.RuleProvider().decide(_ctx)
    items = decision._to_host_items(_ctx["candidates"])
    expect_route, _ = suggestions._route(items, 0, "中性", False)
    assert out["route"] == expect_route == "local"
    assert out["schema_version"] == "decision-v1"
    assert [r["candidate_id"] for r in out["ranking"]] == ["T1", "T2"]
    assert out["model"]["name"] == "rule-baseline"


def test_rule_provider_high_risk_goes_cloud(_ctx):
    _ctx["session"]["risk_level"] = 2
    out = decision.RuleProvider().decide(_ctx)
    assert out["route"] == "cloud"
    assert out["route_reason_codes"] == ["RISK_HIGH"]


# ----------------------------------------------------------- 备份路径


class _FakeSidecar(decision.SidecarProvider):
    """把子进程通信换成一个可注入的假实现，用来测失败分支。"""

    def __init__(self, behaviour):
        super().__init__(cmd="fake", timeout_ms=1000)
        self.behaviour = behaviour
        self.calls = 0

    def decide(self, ctx):
        self.calls += 1
        return self.behaviour(ctx)


def test_model_unconfigured_falls_back(monkeypatch, _ctx):
    """没配 DECISION_CMD 时 hybrid 必须走规则，且备注说明原因。"""
    monkeypatch.setenv("DECISION_PROVIDER", "hybrid")
    monkeypatch.setenv("DECISION_CMD", "")
    out = decision.HybridProvider().decide(_ctx)
    assert out["route"] == "local"
    assert "未配置" in out["notes"]


def test_model_failure_falls_back(monkeypatch, _ctx):
    """模型抛异常 → 回落规则，不把异常传给调用方。"""
    monkeypatch.setenv("DECISION_PROVIDER", "hybrid")

    def boom(ctx):
        raise decision.DecisionError("进程已退出")

    hb = decision.HybridProvider(model=_FakeSidecar(boom))
    out = hb.decide(_ctx)
    assert out["route"] == "local"          # 与规则一致
    assert "回落规则保底" in out["notes"]


def test_model_bad_route_is_corrected(monkeypatch, _ctx):
    """模型越界返回 cloud 时必须被纠正回规则判定（模型只能细化灰区）。"""
    monkeypatch.setenv("DECISION_PROVIDER", "hybrid")

    def bad(ctx):
        return {"schema_version": "decision-v1", "request_id": ctx["request_id"],
                "route": "cloud", "ranking": [], "abstain": False,
                "model": {"name": "x", "version": "1", "latency_ms": 1.0}}

    out = decision.HybridProvider(model=_FakeSidecar(bad)).decide(_ctx)
    assert out["route"] == "local"
    assert "越界" in out["notes"]


def test_hard_rule_blocks_the_model(monkeypatch, _ctx):
    """高风险时模型根本不参与——这是不可覆盖的红线。"""
    monkeypatch.setenv("DECISION_PROVIDER", "hybrid")
    _ctx["session"]["risk_level"] = 3

    def never(ctx):  # pragma: no cover - 被调用即失败
        raise AssertionError("硬规则命中时模型不应被调用")

    out = decision.HybridProvider(model=_FakeSidecar(never)).decide(_ctx)
    assert out["route"] == "cloud"
    assert "不可覆盖" in out["notes"]


def test_model_can_downgrade_to_clarify(monkeypatch, _ctx):
    """灰区里模型可以把 local 降为 clarify（宁可问清楚，也不硬推）。"""
    monkeypatch.setenv("DECISION_PROVIDER", "hybrid")

    def abstain(ctx):
        return {"schema_version": "decision-v1", "request_id": ctx["request_id"],
                "route": "clarify", "route_reason_codes": ["ABSTAIN"],
                "abstain": True, "ranking": [],
                "model": {"name": "piccolo", "version": "topk5", "latency_ms": 600.0},
                "notes": "头名概率过低"}

    out = decision.HybridProvider(model=_FakeSidecar(abstain)).decide(_ctx)
    assert out["route"] == "clarify"
    assert out["abstain"] is True


# ----------------------------------------------------------- 熔断


def _make_provider(monkeypatch):
    """构造一个不真拉起进程的 SidecarProvider，便于注入假进程测失败分支。

    新设计下 __init__ 就会 spawn+warm，测试里不能起真进程，所以把
    _spawn_and_warm 摘掉、手工标记预热完成。
    """
    monkeypatch.setattr(decision.SidecarProvider, "_spawn_and_warm",
                        lambda self: None)
    sp = decision.SidecarProvider(cmd="fake")
    sp._warm.set()          # 视为已预热，直接测稳态路径
    return sp


def test_circuit_breaker_trips(monkeypatch):
    """连续失败达到阈值后熔断，且在恢复期内不再尝试。"""
    monkeypatch.setenv("DECISION_RECOVERY_PROBE_SECONDS", "120")
    monkeypatch.setenv("DECISION_MAX_ERRORS", "2")   # 显式设定，别依赖默认值 3
    sp = _make_provider(monkeypatch)
    attempts = {"n": 0}

    def always_fail():
        attempts["n"] += 1
        raise OSError("cannot spawn")

    monkeypatch.setattr(sp, "_ensure", always_fail)
    with pytest.raises(decision.DecisionError):
        sp.decide({})
    with pytest.raises(decision.DecisionError):
        sp.decide({})
    # 第三次：熔断期内应被直接拒，不再计入错误
    before = attempts["n"]
    with pytest.raises(decision.DecisionError) as ei:
        sp.decide({})
    assert "熔断" in str(ei.value)
    assert attempts["n"] == before, "熔断期内不应再尝试拉起进程"
    h = sp.health()
    assert h["circuit_open_until"] > 0
    assert h["consecutive_errors"] == 0


def test_dead_process_trips_without_respawn(monkeypatch):
    """模型进程死后必须直接熔断，而不是立刻重启。

    这正是演示现场最怕的情况：模型崩了，宿主应该马上走规则，而不是卡 25 秒。
    """
    monkeypatch.setenv("DECISION_RECOVERY_PROBE_SECONDS", "120")

    class _FakeProc:
        def poll(self):
            return 1  # 已退出

    sp = _make_provider(monkeypatch)
    sp._proc = _FakeProc()
    spawns = {"n": 0}

    def no_spawn():
        spawns["n"] += 1
        raise AssertionError("进程死后不应立刻重启")

    monkeypatch.setattr(sp, "_spawn", no_spawn)
    with pytest.raises(decision.DecisionError) as ei:
        sp.decide({})
    assert "熔断" in str(ei.value)
    assert spawns["n"] == 0, "进程死亡后不应触发重启"
    assert sp.health()["circuit_open_until"] > 0


def test_warm_failure_fails_fast(monkeypatch):
    """预热失败必须立刻抛错并回落规则，不能把请求挂住。"""
    monkeypatch.setattr(decision.SidecarProvider, "_spawn_and_warm",
                        lambda self: setattr(self, "_warm_error", "no such file"))
    sp = decision.SidecarProvider(cmd="definitely-not-a-real-command")
    with pytest.raises(decision.DecisionError) as ei:
        sp.decide({})
    assert "预热失败" in str(ei.value)


def test_read_timeout_is_enforced(monkeypatch):
    """模型卡死不能无限阻塞宿主：超过 DECISION_TIMEOUT_MS 必须抛错。

    注意：超时**不杀进程**——杀掉会让下一个请求重新付 25s 冷启动。
    """
    monkeypatch.setenv("DECISION_TIMEOUT_MS", "300")

    class _HungProc:
        """模拟卡死的模型：readline 永远不返回。"""

        class _Stdout:
            def readline(self):
                import time as _t
                _t.sleep(3600)
                return ""

        stdout = _Stdout()

        class _Stdin:
            def write(self, s):
                pass

            def flush(self):
                pass

        stdin = _Stdin()

        def poll(self):
            return None

    sp = _make_provider(monkeypatch)
    sp.timeout = 0.3
    hung = _HungProc()
    monkeypatch.setattr(sp, "_ensure", lambda: hung)
    with pytest.raises(decision.DecisionError) as ei:
        sp.decide({})
    assert "超时" in str(ei.value)
    # 进程不应被杀掉
    assert sp._proc is None or sp._proc.poll() is None


# ----------------------------------------------------------- 灰度


def test_canary_is_stable_per_request(monkeypatch, _ctx):
    """同一 request_id 的灰度结果必须稳定，不能一条消息跳来跳去。"""
    monkeypatch.setenv("DECISION_CANARY_PCT", "50")
    hb = decision.HybridProvider(model=_FakeSidecar(lambda c: c))
    a = hb._in_canary(_ctx)
    b = hb._in_canary(_ctx)
    assert a == b


def test_canary_zero_never_hits(monkeypatch, _ctx):
    monkeypatch.setenv("DECISION_CANARY_PCT", "0")
    assert decision.HybridProvider._in_canary(_ctx) is False


def test_canary_hundred_always_hits(monkeypatch, _ctx):
    monkeypatch.setenv("DECISION_CANARY_PCT", "100")
    assert decision.HybridProvider._in_canary(_ctx) is True


# ----------------------------------------------------------- 上下文构造


def test_build_context_shape(monkeypatch):
    """构造出的上下文必须满足契约的必填字段。

    candidates 用宿主 suggestions.suggest() 产出的 item 形态（template_id /
    missing / match / source），因为 build_context 的职责就是把宿主内部状态
    翻译成契约——这一步翻错，模型看到的就不是同一批候选了。
    """
    from app import sentiment, trajectory

    host_items = [
        {"template_id": "T1", "text": "已查到单号显示签收，我联系网点核实",
         "source": "本店历史回复", "scene_major": "物流异常",
         "scene_minor": "显示签收未收到", "stage": "核实",
         "missing": [], "match": 0.82, "slots": {}},
        {"template_id": "T2", "text": "后续有任何问题随时找我哦",
         "source": "本店话术库", "scene_major": "", "scene_minor": "",
         "stage": "收尾", "missing": ["物流单号"], "match": 0.21, "slots": {}},
    ]
    traj = {"session": {"session_id": "S1", "scene_major": "物流异常",
                        "scene_minor": "显示签收未收到", "platform": "taobao",
                        "reply_status": "pending"},
            "risk_level": 0, "buyer_nick": "甲",
            "current_orders": [], "current_tickets": [],
            "order_id": "O1", "tracking_no": "YT1",
            "courier": "圆通", "product_name": "面霜", "paid_amount": 199.0}
    messages = [{"seq": 1, "role": "买家", "text": "快递显示签收但我没收到"}]
    monkeypatch.setattr(sentiment, "analyze_messages",
                        lambda m, upto=None: {"emotion": "中性", "score": 0.4,
                                              "trend": "平稳"})
    ctx = decision.build_context("S1", {"seq": 1}, host_items, traj, messages, {})
    assert ctx["schema_version"] == "decision-ctx-v1"
    assert ctx["request_id"]
    for key in ("session", "messages", "candidates", "local"):
        assert key in ctx
    assert ctx["candidates"][0]["candidate_id"] == "T1"
    assert ctx["session"]["scene_minor"] == "显示签收未收到"
    # 候选字段必须与契约一致
    c = ctx["candidates"][0]
    assert set(c) >= {"candidate_id", "text", "source", "stage", "missing_slots",
                      "rule_match"}
    # 缺槽要翻译成契约字段
    assert ctx["candidates"][1]["missing_slots"] == ["物流单号"]
    # source 要映射到契约枚举
    assert ctx["candidates"][1]["source"] == "curated"


def test_rule_provider_accepts_contract_candidates():
    """契约形态的候选直接喂 RuleProvider 也不能崩（保底路径的健壮性）。"""
    ctx = {
        "request_id": "r1",
        "session": {"risk_level": 0},
        "local": {"emotion": "中性", "irony": False},
        "candidates": [
            {"candidate_id": "T1", "text": "a", "source": "history",
             "scene_minor": "", "stage": "核实", "missing_slots": [],
             "rule_match": 0.8},
            {"candidate_id": "T2", "text": "b", "source": "history",
             "scene_minor": "", "stage": "收尾", "missing_slots": [],
             "rule_match": 0.2},
        ],
    }
    out = decision.RuleProvider().decide(ctx)
    assert out["route"] == "local"
    assert [r["candidate_id"] for r in out["ranking"]] == ["T1", "T2"]


# ----------------------------------------------------------- 顶层入口


def test_decide_never_raises(monkeypatch, _ctx):
    """decide() 是宿主主链路的调用点，任何内部错误都不能向上抛。"""
    monkeypatch.setenv("DECISION_PROVIDER", "hybrid")
    monkeypatch.setattr(decision, "build_context",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    out = decision.decide("S1", {"seq": 1}, [], {}, [], {})
    assert out["schema_version"] == "decision-v1"
    assert out["route"] in ("local", "cloud", "clarify")
    assert "失败" in out["notes"]
