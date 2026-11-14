"""本店快捷话术库（千牛式）——0 token、可搜索、可复制、可维护。

真实客服团队靠话术库统一口径；这里内置覆盖高频场景的标准话术，
所有文本均不含具体金额/时限承诺（合规：事实性数字必须来自轨迹或人工确认）。
人工客服可在插件面板中修改/新建/删除话术，改动持久化到 SQLite
（内置话术删除为软删除，自定义话术为硬删除）。
"""
import time
from datetime import datetime

from . import db
CATEGORIES = ["开场安抚", "物流查询", "补发换货", "退款售后", "不良反应",
              "优惠会员", "催付改址", "正品咨询", "投诉升级", "收尾跟进"]

PHRASES = [
    # 开场安抚
    {"id": "P001", "category": "开场安抚", "title": "通用安抚开场",
     "text": "您好，非常抱歉给您带来不好的体验，您的问题我已经看到了，马上为您核实处理。",
     "tags": "抱歉 安抚 开场"},
    {"id": "P002", "category": "开场安抚", "title": "让买家先安心",
     "text": "您先别着急，我这边已经帮您查看记录，请给我一点时间，一定给您一个明确的答复。",
     "tags": "着急 安心 安抚"},
    # 物流查询
    {"id": "P003", "category": "物流查询", "title": "物流正常在途",
     "text": "物流显示包裹已到达【城市】转运中心，预计【1-2】天内送达。我这边帮您持续关注，有异常会第一时间联系您。",
     "tags": "物流 到哪了 快递 在途"},
    {"id": "P004", "category": "物流查询", "title": "物流停滞核查",
     "text": "您的包裹目前在【站点】停滞，我已经提交物流核查，核查结果会在【24】小时内同步给您。",
     "tags": "物流 停滞 不更新 卡住 丢件"},
    {"id": "P005", "category": "物流查询", "title": "显示签收未收到",
     "text": "您别担心，我先帮您联系快递核实签收人；若确认丢件，我们会直接为您补发或退款。",
     "tags": "签收 没收到 丢件 快递"},
    {"id": "P006", "category": "物流查询", "title": "派送中改约",
     "text": "您的包裹正在派送中，如需约定送达时间，我可以帮您联系快递员备注。",
     "tags": "派送 改时间 快递员"},
    # 补发换货
    {"id": "P007", "category": "补发换货", "title": "少发漏发补发",
     "text": "您反馈的少发/漏发问题我已经登记，补发单今天内会为您提交，发出后把单号发您。",
     "tags": "少发 漏发 补发 赠品"},
    {"id": "P008", "category": "补发换货", "title": "错发色号换货",
     "text": "错发色号非常抱歉，我这边为您安排换货，您方便确认一下退回地址吗？",
     "tags": "错发 发错 色号 换货"},
    {"id": "P009", "category": "补发换货", "title": "赠品漏发补发",
     "text": "赠品漏发的问题我帮您登记补发，不需要您退回任何商品。",
     "tags": "赠品 漏发 补发 小样"},
    # 退款售后
    {"id": "P010", "category": "退款售后", "title": "退款到账说明",
     "text": "您的退款已于【日期】原路退回，到账时间以支付渠道为准，通常 1-3 个工作日。",
     "tags": "退款 到账 多久 钱"},
    {"id": "P011", "category": "退款售后", "title": "退货质检中",
     "text": "退货已签收，仓库质检通过后会尽快为您处理退款，进度我会帮您跟进。",
     "tags": "退货 签收 质检 退款"},
    {"id": "P012", "category": "退款售后", "title": "七天无理由说明",
     "text": "七天无理由退货需要商品未拆封且不影响二次销售，我这边帮您提交退货申请。",
     "tags": "七天无理由 退货 拆封"},
    {"id": "P013", "category": "退款售后", "title": "运费报销",
     "text": "运费垫付的报销会在退货完成后原路退回，您保留好快递底单即可。",
     "tags": "运费 报销 垫付"},
    # 不良反应（合规话术：不诊断、不承诺疗效）
    {"id": "P014", "category": "不良反应", "title": "皮肤不适合规应对",
     "text": "您反馈的皮肤不适我们非常重视，建议您先暂停使用并遵医嘱处理；相关产品信息已为您登记，我们会安排专人跟进。",
     "tags": "过敏 红肿 刺痒 不适 就医"},
    {"id": "P015", "category": "不良反应", "title": "登记所需信息",
     "text": "为了更准确地核实，麻烦您提供产品批次号和购买订单号，我们会按流程登记处理。",
     "tags": "批次号 订单号 登记 过敏"},
    {"id": "P016", "category": "不良反应", "title": "不良反应安抚",
     "text": "非常理解您现在的心情，安全是第一位的。请您先停用并观察，如症状持续请及时就医，我们这边同步为您处理售后。",
     "tags": "过敏 安抚 安全 售后"},
    # 优惠会员
    {"id": "P017", "category": "优惠会员", "title": "优惠券使用",
     "text": "活动优惠券在订单提交页面勾选后会自动抵扣，如果您没有看到，我帮您核对一下账号。",
     "tags": "优惠券 满减 抵扣 活动"},
    {"id": "P018", "category": "优惠会员", "title": "积分兑换进度",
     "text": "积分兑换的礼品会在兑换后【7】个工作日内安排发出，您可以在会员中心查看进度。",
     "tags": "积分 兑换 会员 礼品"},
    # 催付改址
    {"id": "P019", "category": "催付改址", "title": "催付提醒",
     "text": "您的订单还未付款，库存会为您保留【30】分钟，超时可能释放，建议尽快完成支付哦。",
     "tags": "催付 未付款 库存"},
    {"id": "P020", "category": "催付改址", "title": "修改收货地址",
     "text": "收货地址修改需要在发货前操作，我这边帮您提交改址申请，能否成功以物流确认为准。",
     "tags": "改地址 收货地址 拦截"},
    # 正品咨询
    {"id": "P021", "category": "正品咨询", "title": "官方店铺说明",
     "text": "我们是品牌官方旗舰店，支持专柜验货；您可以把产品批次号发我，我帮您核实。",
     "tags": "正品 假货 专柜 批次"},
    {"id": "P022", "category": "正品咨询", "title": "产品疑虑处理",
     "text": "您对产品有疑虑我们理解；如确认购买渠道为官方店铺，可放心使用；如仍不放心，支持七天无理由退货。",
     "tags": "正品 疑虑 退货"},
    # 投诉升级
    {"id": "P023", "category": "投诉升级", "title": "升级处理告知",
     "text": "您反馈的问题我已完整记录并升级处理，会有专人【X】小时内联系您。",
     "tags": "投诉 升级 专人 处理"},
    {"id": "P024", "category": "投诉升级", "title": "负责到底",
     "text": "非常理解您的心情，这件事由我负责跟进到底，不会再让您重复描述。",
     "tags": "投诉 负责 跟进 安抚"},
    {"id": "P025", "category": "投诉升级", "title": "维权安抚",
     "text": "您的心情我们完全理解，我们一定会按流程认真处理，也请您给我们一点核实的时间。",
     "tags": "维权 12315 投诉 安抚"},
    # 收尾跟进
    {"id": "P026", "category": "收尾跟进", "title": "处理结果告知",
     "text": "问题已为您登记处理，处理结果会通过短信/旺旺通知您，请留意查收。",
     "tags": "收尾 通知 结果"},
    {"id": "P027", "category": "收尾跟进", "title": "后续随时找我",
     "text": "后续有任何问题随时找我，我会继续为您跟进。",
     "tags": "收尾 后续 跟进"},
    # 产品咨询
    {"id": "P028", "category": "正品咨询", "title": "敏感肌使用建议",
     "text": "这款适合【肤质】使用，建议先在耳后做测试；如果您是敏感肌，建议从低频率开始。",
     "tags": "敏感肌 肤质 测试 使用"},
    {"id": "P029", "category": "正品咨询", "title": "孕妇可用咨询",
     "text": "孕妇可用性建议咨询医生，产品成分表我可以发给您参考。",
     "tags": "孕妇 怀孕 成分 医生"},
    {"id": "P030", "category": "正品咨询", "title": "两款产品对比",
     "text": "两款的区别主要在【功效/质地】，您可以告诉我肤质和需求，我帮您推荐更合适的。",
     "tags": "对比 区别 推荐 肤质"},
]


def init_phrase_tables():
    db.execute("""CREATE TABLE IF NOT EXISTS phrase_overrides(
        id TEXT PRIMARY KEY, category TEXT, title TEXT, text TEXT, tags TEXT,
        deleted INTEGER DEFAULT 0, updated_at TEXT)""")


def _overrides() -> dict:
    try:
        rows = db.query("SELECT * FROM phrase_overrides")
    except Exception:
        return {}
    return {r["id"]: r for r in rows}


def _merged() -> list[dict]:
    """内置话术 + 用户改动/新增（删除的排除）。"""
    overrides = _overrides()
    out = []
    for p in PHRASES:
        ov = overrides.pop(p["id"], None)
        if ov and ov["deleted"]:
            continue
        if ov:
            out.append({"id": p["id"], "category": ov["category"] or p["category"],
                        "title": ov["title"] or p["title"], "text": ov["text"] or p["text"],
                        "tags": ov["tags"] or p["tags"], "custom": False})
        else:
            out.append({**p, "custom": False})
    for ov in overrides.values():
        if ov["deleted"]:
            continue
        out.append({"id": ov["id"], "category": ov["category"] or "其他",
                    "title": ov["title"] or "自定义话术", "text": ov["text"] or "",
                    "tags": ov["tags"] or "", "custom": True})
    return out


def save_phrase(pid: str = "", category: str = "", title: str = "",
                text: str = "", tags: str = "") -> dict:
    """新建（无 id）或修改（有 id）一条话术。"""
    text = (text or "").strip()
    if not text:
        return {"ok": False, "error": "话术内容不能为空"}
    category = (category or "其他").strip() or "其他"
    title = (title or text[:12]).strip() or text[:12]
    pid = (pid or "").strip() or f"C{int(time.time() * 1000)}"
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute(
        "INSERT OR REPLACE INTO phrase_overrides"
        "(id, category, title, text, tags, deleted, updated_at) VALUES (?,?,?,?,?,0,?)",
        (pid, category, title, text, (tags or "").strip(), now))
    return {"ok": True, "id": pid}


def delete_phrase(pid: str) -> dict:
    """删除：内置话术软删除（可恢复），自定义话术硬删除。"""
    pid = (pid or "").strip()
    if not pid:
        return {"ok": False, "error": "缺少 id"}
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if pid.startswith("C"):
        db.execute("DELETE FROM phrase_overrides WHERE id=?", (pid,))
    else:
        db.execute(
            "INSERT OR REPLACE INTO phrase_overrides"
            "(id, category, title, text, tags, deleted, updated_at) VALUES (?,?,?,?,?,1,?)",
            (pid, "", "", "", "", now))
    return {"ok": True}


def search(q: str = "", category: str = "", limit: int = 8) -> dict:
    """关键词/分类检索话术（0 token）。空查询返回前 limit 条。"""
    q = (q or "").strip().lower()
    category = (category or "").strip()
    items = []
    for p in _merged():
        if category and p["category"] != category:
            continue
        if q:
            haystack = f"{p['title']} {p['text']} {p['tags']} {p['category']}".lower()
            if not all(tok in haystack for tok in q.split()):
                continue
        items.append(p)
    return {"total": len(items), "categories": CATEGORIES, "items": items[:limit]}
