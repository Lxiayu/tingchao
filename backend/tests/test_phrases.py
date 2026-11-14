"""快捷话术库检索测试（0 token 话术面板）。"""
from app import phrases


def test_search_empty_returns_items_and_categories():
    r = phrases.search()
    assert r["total"] == len(phrases.PHRASES)
    assert r["items"] and len(r["items"]) <= 8
    assert "物流查询" in r["categories"]


def test_search_keyword_logistics():
    r = phrases.search("物流")
    assert r["total"] >= 2
    assert all("物流" in (p["text"] + p["tags"] + p["category"]) for p in r["items"])


def test_search_category_filter():
    r = phrases.search("", "不良反应")
    assert r["total"] >= 2
    assert all(p["category"] == "不良反应" for p in r["items"])


def test_search_no_match_returns_empty():
    r = phrases.search("不存在的关键词xyz")
    assert r["total"] == 0 and r["items"] == []


def test_phrase_ids_unique():
    ids = [p["id"] for p in phrases.PHRASES]
    assert len(ids) == len(set(ids))


# ─── 话术维护：修改 / 新建 / 删除（持久化） ───────────────────

import pytest
from app import db


@pytest.fixture()
def _tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    phrases.init_phrase_tables()
    yield


def test_edit_builtin_phrase_persists(_tmp_db):
    out = phrases.save_phrase("P001", "开场安抚", "改写开场", "您好，已收到您的反馈，我马上核实。")
    assert out["ok"]
    r = phrases.search("已收到您的反馈")
    assert r["total"] >= 1 and r["items"][0]["text"].startswith("您好，已收到")


def test_create_and_delete_custom_phrase(_tmp_db):
    out = phrases.save_phrase("", "物流查询", "快递催件", "已帮您催件，预计今天更新物流。")
    assert out["ok"] and out["id"].startswith("C")
    pid = out["id"]
    assert phrases.search("催件")["total"] == 1
    assert phrases.delete_phrase(pid)["ok"]
    assert phrases.search("催件")["total"] == 0


def test_delete_builtin_phrase_hides_it(_tmp_db):
    assert phrases.delete_phrase("P002")["ok"]
    items = phrases.search("")["items"]
    assert all(p["id"] != "P002" for p in items)


def test_empty_text_rejected(_tmp_db):
    out = phrases.save_phrase("", "开场安抚", "空", "   ")
    assert out["ok"] is False
