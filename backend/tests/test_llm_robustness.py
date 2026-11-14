"""M1 LLM 健壮性测试：API 故障自动降级 + JSON 解析兜底。"""
import json
import time

import pytest

from app import config, llm


@pytest.fixture(autouse=True)
def _reset_degraded():
    llm.degraded.update(active=False, reason="", since=0.0, fail_streak=0)
    old = config.LLM_MOCK
    config.LLM_MOCK = False
    yield
    llm.degraded.update(active=False, reason="", since=0.0, fail_streak=0)
    config.LLM_MOCK = old


class _BrokenClient:
    """模拟 API 层抛错（网络断/401/限流的共同表现）。"""

    class chat:
        class completions:
            @staticmethod
            def create(**kwargs):
                raise RuntimeError("api down")


class _SeqClient:
    """按序返回固定响应（模拟第一次输出坏 JSON，第二次正常）。"""

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = 0

    class _Resp:
        def __init__(self, text):
            self.choices = [type("C", (), {"message": type("M", (), {"content": text})()})()]
            self.usage = None

    def create(self, **kwargs):
        self.calls += 1
        return _SeqClient._Resp(self.outputs.pop(0))

    @property
    def chat(self):
        return self

    @property
    def completions(self):
        return self


def test_chat_degrades_to_mock_when_api_raises(monkeypatch):
    monkeypatch.setattr(llm, "_get_client", lambda: _BrokenClient())
    out = llm.chat("系统", "买家说：过敏了非常生气要投诉", json_mode=True)
    data = json.loads(out)
    assert "emotion" in data            # mock 输出仍给出可用结构
    assert llm.degraded["active"] is True
    assert llm.degraded["reason"]       # 记录降级原因
    assert llm.use_mock() is True


def test_chat_json_falls_back_never_raises(monkeypatch):
    monkeypatch.setattr(llm, "chat", lambda *a, **k: "完全不是 JSON 的文本")
    out = llm.chat_json("系统", "用户")
    assert isinstance(out, dict)
    assert out.get("_parse_error") is True


def test_chat_json_retries_once_then_parses(monkeypatch):
    client = _SeqClient(['坏输出"没有大括号', '{"emotion": "不满", "score": 0.4}'])
    monkeypatch.setattr(llm, "_get_client", lambda: client)
    out = llm.chat_json("系统", "用户", tier="light")
    assert out.get("emotion") == "不满"
    assert client.calls == 2            # 第二次重试成功


def test_chat_json_non_dict_output_falls_back(monkeypatch):
    monkeypatch.setattr(llm, "chat", lambda *a, **k: "[1, 2, 3]")
    out = llm.chat_json("系统", "用户")
    assert isinstance(out, dict)                 # 永远返回对象
    assert out.get("_parse_error") is True


# ─── 重试 / 半开恢复（防"一次抖动永久降级"回归） ───

class _FlakyClient:
    """前 N 次抛异常，之后成功。"""

    def __init__(self, fail_times, text='{"ok": true}'):
        self.fail_times = fail_times
        self.calls = 0
        self.text = text

    class _Resp:
        def __init__(self, text):
            self.choices = [type("C", (), {"message": type("M", (), {"content": text})()})()]
            self.usage = None

    def create(self, **kwargs):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise RuntimeError("network hiccup")
        return _FlakyClient._Resp(self.text)

    @property
    def chat(self):
        return self

    @property
    def completions(self):
        return self


class _AuthError(Exception):
    status_code = 401


class _AuthFailClient(_FlakyClient):
    def create(self, **kwargs):
        self.calls += 1
        raise _AuthError("invalid api key")


def test_retry_then_success_does_not_degrade(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)  # 测试免等待
    client = _FlakyClient(fail_times=2)
    monkeypatch.setattr(llm, "_get_client", lambda: client)
    out = llm.chat("系统", "用户")
    assert client.calls == 3                    # 前两次失败 + 第三次成功
    assert not llm.degraded["active"]
    assert out == '{"ok": true}'


def test_auth_error_degrades_immediately_without_retry(monkeypatch):
    client = _AuthFailClient(fail_times=0)
    monkeypatch.setattr(llm, "_get_client", lambda: client)
    llm.chat("系统", "用户", json_mode=True)
    assert client.calls == 1                    # 401 不重试
    assert llm.degraded["active"] is True


def test_half_open_probe_recovers_after_cooldown(monkeypatch):
    # 处于降级，但冷却期已过 → 允许一次真实探测，成功即恢复
    llm.degraded.update(active=True, reason="old", since=time.time() - 9999,
                        fail_streak=1)
    client = _FlakyClient(fail_times=0, text='{"recovered": true}')
    monkeypatch.setattr(llm, "_get_client", lambda: client)
    out = llm.chat("系统", "用户")
    assert client.calls == 1
    assert llm.degraded["active"] is False      # 探测成功 → 恢复
    assert "recovered" in out
