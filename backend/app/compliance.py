"""不良反应合规助手：把客服工单映射为《化妆品不良反应监测管理办法》的记录与报告义务。

法规依据（国家药监局公告 2022 年第 16 号，2022-10-01 施行）：
- 第二十三条：一般 30 日 / 严重 15 日 / 可能引发较大社会影响 3 日内报告
- 第四十四条：导致住院治疗或医疗机构认为有必要住院治疗等情形属严重不良反应
- 第二十四条：记录字段清单（含生产批号等），记录保存不少于 3 年

定位：只做事实映射与法定计时，为客服/质控提供依据参考，不替代法务判断；
每条判定在输出 basis 中注明法条与触发依据，便于人工复核。
"""
from datetime import datetime, timedelta

REG_NAME = "化妆品不良反应监测管理办法"
REG_CITE = f"《{REG_NAME}》（国家药监局公告 2022 年第 16 号）"

# 第二十四条记录字段清单（12 项）→ 取数来源
# value 为 tuple 时从 ticket["detail"] 取（多 key 合并）；特殊标记由 build 时注入
FIELD_SOURCES = [
    ("报告者信息", ("buyer_nick",)),
    ("发生不良反应者信息", ("年龄", "肤质", "不适部位")),
    ("症状或者体征", ("症状描述",)),
    ("不良反应严重程度", "_severity"),
    ("不良反应发生日期", ("用后多久出现",)),
    ("不良反应发现或获知日期", "_created_at"),
    ("不良反应报告日期", "_report_date"),
    ("所使用化妆品名称", ("使用商品",)),
    ("生产批号", ("产品批次号",)),
    ("开始使用日期", ("开始使用日期",)),
    ("停用日期", ("是否停用",)),
    ("注册/备案编号", ("注册备案编号",)),
]

# 严重情形触发词（第四十四条口径：就医/住院等）
SEVERE_CUES = ("就医", "医院", "住院", "皮肤科", "急诊", "毁容", "疤痕", "溃烂")
# 较大社会影响触发词（群体性/危及等从严处理信号）
SOCIAL_CUES = ("危及", "群体", "媒体曝光")

DEADLINE_BY_LEVEL = {"一般": 30, "严重": 15, "较大社会影响": 3}

# 第二十一条：化妆品电子商务平台经营者收到不良反应信息后，应在 7 日内转交经营者
PLATFORM_TRANSFER_DAYS = 7

# 判定输出的免责表述（参考依据，不替代法务/监管认定）
DISCLAIMER = ("以上分级与时限为按法规条文的参考映射，供人工复核，"
              "不替代法务或监管机构认定")


def _went_hospital(detail: dict) -> bool:
    v = str(detail.get("是否就医") or "").strip()
    return v in ("是", "true", "True", "1", "已就医") or bool(detail.get("是否就医") is True)


def classify_adverse(detail: dict, batch_count: int = 1) -> dict:
    """法定分级：一般(30日) / 严重(15日) / 较大社会影响(3日)。"""
    detail = detail or {}
    symptom = str(detail.get("症状描述") or "")
    went_hospital = _went_hospital(detail) or any(c in symptom for c in SEVERE_CUES)
    social = batch_count >= 2 or any(c in symptom for c in SOCIAL_CUES)

    if social:
        trigger = (f"同批次号关联 {batch_count} 件不良反应（聚集信号）"
                   if batch_count >= 2 else f"症状含重大影响信号（{symptom[:20]}）")
        return {
            "level": "较大社会影响", "deadline_days": 3,
            "basis": f"第二十三条（可能引发较大社会影响，3 日内报告）· 触发：{trigger}",
        }
    if went_hospital:
        trigger = ("就医记录" if _went_hospital(detail)
                   else f"症状提及就医/严重体征（{symptom[:20]}）")
        return {
            "level": "严重", "deadline_days": 15,
            "basis": (f"第二十三条 + 第四十四条口径归入严重不良反应（15 日内报告）"
                      f"· 触发：{trigger}"),
        }
    return {
        "level": "一般", "deadline_days": 30,
        "basis": "第二十三条（一般化妆品不良反应，30 日内报告）",
    }


def _extract_fields(ticket: dict, severity: str) -> list[dict]:
    detail = ticket.get("detail") or {}
    fields = []
    for legal_name, source in FIELD_SOURCES:
        if source == "_severity":
            value = severity
        elif source == "_created_at":
            value = ticket.get("created_at")
        elif source == "_report_date":
            value = None  # 提交上报动作时生成
        elif source == ("buyer_nick",):
            value = ticket.get("buyer_nick")
        else:
            parts = [str(detail.get(k)) for k in source if detail.get(k)]
            value = " / ".join(parts) if parts else None
        fields.append({"legal": legal_name, "value": value,
                       "collected": bool(value)})
    return fields


def _parse_time(v) -> datetime | None:
    for parser in (lambda x: datetime.strptime(x, "%Y-%m-%d %H:%M:%S"),
                   datetime.fromisoformat):
        try:
            return parser(str(v))
        except (ValueError, TypeError):
            continue
    return None


def build_compliance_card(ticket: dict, batch_count: int = 1,
                          as_of: datetime | None = None) -> dict:
    """生成合规卡片：法定分级 + 倒计时 + 第 24 条字段采集清单 + 上报字段包。

    时间解析失败时倒计时降级（days_left=None），其余字段照常输出。
    """
    cls = classify_adverse(ticket.get("detail") or {}, batch_count)
    created_raw = ticket.get("created_at")
    created = _parse_time(created_raw)
    if as_of is None:
        as_of = created  # 起算即发现时点；无法解析时无倒计时

    deadline_at = created + timedelta(days=cls["deadline_days"]) if created else None
    days_left = None
    countdown_note = ""
    if deadline_at is not None and as_of is not None:
        days_left = int((deadline_at - as_of).total_seconds() / 86400)  # 截断取整
    else:
        countdown_note = "发生日期待人工确认，法定时限计时暂缓"

    # 第二十一条：平台 7 日内转交经营者（与经营者 30/15/3 日报告义务并行计时）
    platform_deadline = (created + timedelta(days=PLATFORM_TRANSFER_DAYS)
                         if created else None)
    platform_days_left = None
    if platform_deadline is not None and as_of is not None:
        platform_days_left = int((platform_deadline - as_of).total_seconds() / 86400)

    fields = _extract_fields(ticket, cls["level"])
    missing = [f["legal"] for f in fields if not f["collected"]]
    collected_n = sum(1 for f in fields if f["collected"])

    report_pack = {f["legal"]: (f["value"] or "待补") for f in fields}

    card = {
        "legal": {
            "level": cls["level"],
            "deadline_days": cls["deadline_days"],
            "basis": cls["basis"],
            "cite": REG_CITE,
            "started_at": created_raw,
            "deadline_at": deadline_at.strftime("%Y-%m-%d %H:%M:%S") if deadline_at else None,
            "days_left": days_left,
            "countdown_note": countdown_note,
            "disclaimer": DISCLAIMER,
            "platform_transfer": {
                "days": PLATFORM_TRANSFER_DAYS,
                "basis": "第二十一条（化妆品电子商务平台经营者应在 7 日内转交经营者）",
                "deadline_at": (platform_deadline.strftime("%Y-%m-%d %H:%M:%S")
                                if platform_deadline else None),
                "days_left": platform_days_left,
            },
        },
        "fields": fields,
        "collected_n": collected_n,
        "total_n": len(fields),
        "missing": missing,
        "report_pack": report_pack,
    }
    card["report_draft"] = build_report_draft(ticket, card)
    return card


def assess_adverse_image(vision: dict, batch_count: int = 1) -> dict | None:
    """多模态不良反应取证：皮肤类图片 → 建议法定分级（辅助工单定级）。

    只基于图片中可见事实与风险提示做条文映射；最终分级以工单记录与人工复核为准。
    """
    vision = vision or {}
    if vision.get("category") != "皮肤状况":
        return None
    text = f"{vision.get('description') or ''} {vision.get('risk_hint') or ''}"
    detail = {
        "症状描述": text,
        "是否就医": "是" if any(c in text for c in ("就医", "医院", "住院", "急诊")) else "否",
    }
    cls = classify_adverse(detail, batch_count)
    cues = [c for c in (*SEVERE_CUES, *SOCIAL_CUES) if c in text]
    return {
        "is_adverse": True,
        "level": cls["level"],
        "deadline_days": cls["deadline_days"],
        "basis": cls["basis"],
        "cues": cues,
        "note": "图片证据仅作辅助；不良反应分级最终以工单记录与人工复核为准",
        "disclaimer": DISCLAIMER,
    }


def build_report_draft(ticket: dict, card: dict) -> str:
    """生成不良反应报告草稿（纯文本，供客服/质控复核后粘贴或导出）。

    只做事实归集与法条指引，不替代法务/监管认定；缺失字段明确标注"待补"。
    """
    legal = card["legal"]
    lines = [
        "化妆品不良反应报告（草稿 · 待人工复核）",
        f"法规依据：{REG_CITE}第二十三条、第二十四条",
        "",
        f"严重程度：{legal['level']}（法定 {legal['deadline_days']} 日内报告）",
        f"报告时限：{legal['deadline_at'] or '待确认'}",
        f"平台转交时限：{legal['platform_transfer']['deadline_at'] or '待确认'}"
        f"（第二十一条，{PLATFORM_TRANSFER_DAYS} 日内转交经营者）",
        "",
        "一、报告与患者信息",
    ]
    for f in card["fields"]:
        if f["legal"] in ("报告者信息", "发生不良反应者信息"):
            lines.append(f"  {f['legal']}：{f['value'] or '待补'}")
    lines += ["二、症状与产品信息"]
    for f in card["fields"]:
        if f["legal"] in ("报告者信息", "发生不良反应者信息"):
            continue
        lines.append(f"  {f['legal']}：{f['value'] or '待补'}")
    if card["missing"]:
        lines += ["", f"待补字段（{len(card['missing'])} 项）：" + "、".join(card["missing"])]
    lines += ["", f"说明：{DISCLAIMER}"]
    return "\n".join(lines)
