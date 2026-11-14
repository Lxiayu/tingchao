"""工作台元数据测试：迁移 / 平台映射 / SLA 队列 / 发送记录。"""
import pytest

from app import db, workbench


def _schema():
    db.execute("""CREATE TABLE IF NOT EXISTS sessions(
        session_id TEXT PRIMARY KEY, buyer_nick TEXT, scene_major TEXT,
        scene_minor TEXT, start_time TEXT, end_time TEXT, msg_count INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS chat_messages(
        session_id TEXT, seq INTEGER, role TEXT, text TEXT, sent_at TEXT)""")


@pytest.fixture()
def _tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    _schema()
    db.execute("INSERT INTO sessions(session_id,buyer_nick,scene_major,scene_minor,"
               "start_time,end_time,msg_count) VALUES ('S1','甲','物流异常','显示签收未收到',"
               "'2026-05-01 09:50:00','2026-05-01 10:01:00',2)")
    db.execute("INSERT INTO sessions(session_id,buyer_nick,scene_major,scene_minor,"
               "start_time,end_time,msg_count) VALUES ('S2','乙','订单服务','退款迟迟不到账',"
               "'2026-05-01 09:55:00','2026-05-01 10:00:00',1)")
    db.execute("INSERT INTO chat_messages VALUES ('S1',1,'买家','快递呢','2026-05-01 10:00:00')")
    db.execute("INSERT INTO chat_messages VALUES ('S1',2,'客服','我查一下','2026-05-01 10:01:00')")
    db.execute("INSERT INTO chat_messages VALUES ('S2',1,'买家','退款还没到','2026-05-01 10:00:00')")
    yield


def test_migration_adds_columns_and_backfills(_tmp_db):
    workbench.init_workbench_tables()
    cols = {r["name"] for r in db.query("PRAGMA table_info(sessions)")}
    for name in ("platform", "sla_policy", "last_buyer_at", "last_agent_at",
                 "reply_status", "conversation_version"):
        assert name in cols
    rows = {r["session_id"]: r for r in db.query("SELECT * FROM sessions")}
    assert rows["S1"]["reply_status"] == "responded"
    assert rows["S2"]["reply_status"] == "pending"
    assert rows["S1"]["platform"] in ("taobao", "jd", "douyin")
    assert rows["S2"]["last_buyer_at"] == "2026-05-01 10:00:00"


def test_platform_and_sla_are_deterministic():
    assert workbench.platform_of("S1") == workbench.platform_of("S1")
    assert workbench.platform_of("S1") in ("taobao", "jd", "douyin")
    assert workbench.sla_seconds("jd", True) == 30
    assert workbench.sla_seconds("jd", False) == 180


def test_record_sent_closes_loop(_tmp_db, monkeypatch):
    monkeypatch.setattr(workbench, "_risk_cache", {"ts": 0.0, "items": {}})
    workbench.init_workbench_tables()
    out = workbench.record_sent("S2", "我帮您查退款进度", source="manual")
    assert out["reply_status"] == "responded"
    rows = db.query("SELECT * FROM sent_messages WHERE session_id='S2'")
    assert len(rows) == 1 and rows[0]["text"] == "我帮您查退款进度"
    sess = db.query("SELECT * FROM sessions WHERE session_id='S2'")[0]
    assert sess["reply_status"] == "responded"
    assert sess["conversation_version"] >= 2
    assert workbench.list_sent("S2")[0]["text"] == "我帮您查退款进度"


def test_queue_pending_first(_tmp_db, monkeypatch):
    from app import trajectory
    monkeypatch.setattr(trajectory, "build_trajectory",
                        lambda sid: {"risk_level": 2 if sid == "S2" else 0})
    workbench.init_workbench_tables()
    q = workbench.queue("unanswered", 10)
    ids = [i["session_id"] for i in q["items"]]
    assert ids and ids[0] == "S2"  # 未回复优先
    assert all(i["reply_status"] == "pending" for i in q["items"])
    assert q["items"][0]["risk_level"] == 2


def test_queue_stats_present(_tmp_db, monkeypatch):
    from app import trajectory
    monkeypatch.setattr(trajectory, "build_trajectory", lambda sid: {"risk_level": 0})
    workbench.init_workbench_tables()
    q = workbench.queue("all", 10)
    assert "stats" in q
    assert q["stats"]["pending"] == 1
    assert q["stats"]["overdue"] + q["stats"]["due_soon"] <= 1


def test_queue_filter_high_risk(_tmp_db, monkeypatch):
    from app import trajectory
    monkeypatch.setattr(trajectory, "build_trajectory",
                        lambda sid: {"risk_level": 3 if sid == "S2" else 0})
    workbench.init_workbench_tables()
    q = workbench.queue("high_risk", 10)
    assert [i["session_id"] for i in q["items"]] == ["S2"]


def test_sla_seconds_for_all_platforms():
    assert workbench.sla_seconds("taobao", True) == 180
    assert workbench.sla_seconds("taobao", False) == 180
    assert workbench.sla_seconds("douyin", True) == 90
    assert workbench.sla_seconds("douyin", False) == 600


def test_platform_mapping_covers_three_platforms():
    platforms = {workbench.platform_of(f"S{i}") for i in range(60)}
    assert platforms == set(workbench.PLATFORMS)


def test_queue_limit_keeps_total(_tmp_db, monkeypatch):
    from app import trajectory
    monkeypatch.setattr(trajectory, "build_trajectory", lambda sid: {"risk_level": 0})
    workbench.init_workbench_tables()
    q = workbench.queue("all", 1)
    assert len(q["items"]) == 1
    assert q["total"] == 2


def test_responded_session_has_no_countdown(_tmp_db, monkeypatch):
    from app import trajectory
    monkeypatch.setattr(trajectory, "build_trajectory", lambda sid: {"risk_level": 0})
    workbench.init_workbench_tables()
    q = workbench.queue("all", 10)
    responded = next(i for i in q["items"] if i["session_id"] == "S1")
    assert responded["reply_status"] == "responded"
    assert responded["remaining_sec"] is None


def test_queue_due_soon_and_overdue_stats(_tmp_db, monkeypatch):
    from app import trajectory
    monkeypatch.setattr(trajectory, "build_trajectory", lambda sid: {"risk_level": 0})
    workbench.init_workbench_tables()
    monkeypatch.setattr(workbench, "_demo_remaining", lambda sid, seconds: -12)
    q = workbench.queue("all", 10)
    assert q["stats"]["overdue"] == 1
    assert q["stats"]["due_soon"] == 0
    monkeypatch.setattr(workbench, "_demo_remaining", lambda sid, seconds: 30)
    q = workbench.queue("all", 10)
    assert q["stats"]["due_soon"] == 1
    assert [i["session_id"] for i in workbench.queue("due_soon", 10)["items"]] == ["S2"]


def test_sent_messages_increment_version(_tmp_db):
    workbench.init_workbench_tables()
    first = workbench.record_sent("S2", "第一条")
    second = workbench.record_sent("S2", "第二条")
    assert second["conversation_version"] == first["conversation_version"] + 1
    assert [m["text"] for m in workbench.list_sent("S2")] == ["第一条", "第二条"]


def test_backfill_uses_sent_time_as_last_agent(_tmp_db):
    workbench.init_workbench_tables()
    workbench.record_sent("S2", "已回复")
    workbench.backfill_sessions()
    sess = db.query("SELECT * FROM sessions WHERE session_id='S2'")[0]
    assert sess["reply_status"] == "responded"
    assert sess["last_agent_at"] is not None



def test_backfill_marks_closing_ack_responded(_tmp_db):
    workbench.init_workbench_tables()
    db.execute("UPDATE chat_messages SET text='好的，谢谢' WHERE session_id='S2'")
    workbench.backfill_sessions()
    sess = db.query("SELECT * FROM sessions WHERE session_id='S2'")[0]
    assert sess["reply_status"] == "responded"
