"""M1 LLM 健壮性测试：API 故障自动降级 + JSON 解析兜底。"""
import json

import pytest

from app import config, llm


@pytest.fixture(autouse=True)
def _reset_degraded():
    llm.degraded.update(active=False, reason="")
    old = config.LLM_MOCK
    config.LLM_MOCK = False
    yield
    llm.degraded.update(active=False, reason="")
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
