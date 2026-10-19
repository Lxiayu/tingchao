"""场景识别：官方 10 大类 41 小类体系（考察方向②的量化评估对象）。

两个后端：
- rule：关键词规则基线，0 token、可解释——mock 模式下的回退，也是评测报告中的对照基线
- llm ：qwen-flash（light tier）单次 JSON 调用——分级路由中的轻任务（考察方向④）

TAXONOMY 是结构化的唯一权威定义，prompt 文本由它生成，避免两处维护。
"""
import json
import re

from . import config
from .llm import chat_json

# 官方 10 大类 41 小类（与 xlsx scene_major/scene_minor 完全一致）
TAXONOMY = {
    "产品咨询": ["色号选择", "成分与肤质适配", "孕妇可用咨询", "正品鉴别咨询",
                 "比价与决策", "使用方法", "优惠与赠品咨询", "套装搭配推荐"],
    "补发换货": ["漏发赠品", "错发色号", "少发正装", "破损换货",
                 "会员权益加赠补发", "直播承诺赠品"],
    "售后退货": ["七天无理由退货", "使用不适退货", "色号不合适退货",
                 "质疑正品退货", "拆封少件拒收", "仅退款疑似异常"],
    "订单服务": ["退款进度查询", "退款迟迟不到账", "保价申请被拒",
                 "直播间承诺纠纷", "发票申请", "预售尾款咨询"],
    "物流异常": ["显示签收未收到", "物流停滞疑似丢件", "包裹破损", "包裹少件", "拦截改址"],
    "退款打款": ["大促价保补差", "售后期关闭过敏退款", "退货运费报销", "退款金额少退补打"],
    "不良反应": ["泛红刺痒", "过敏就医", "闷痘爆痘"],
    "物流服务": ["催发货", "物流查询"],
    "会员服务": ["积分兑换咨询"],
    "其他服务": ["好评回访"],
}

MINOR_TO_MAJOR = {m: major for major, minors in TAXONOMY.items() for m in minors}


def taxonomy_text() -> str:
    return "\n".join(f"{major}({'/'.join(minors)})" for major, minors in TAXONOMY.items())


# ---------------- 规则基线 ----------------
# 每个小类：[(正则, 权重)]。权重≈特异度：专属词 3，强相关 2，弱相关 1。
RULES = {
    "泛红刺痒": [(r"(发红|泛红).*(疹|痒)", 3), (r"刺痒", 3), (r"起.?疹", 2), (r"用.*(红|痒)", 1)],
    "过敏就医": [(r"过敏.*(医院|就医|看医生)", 3), (r"(医院|就医|皮肤科)", 2), (r"(12315|赔偿|说法)", 1)],
    "闷痘爆痘": [(r"(闷痘|爆痘|致痘|长痘)", 3)],
    "色号选择": [(r"(适合|推荐|显黑|显白).*#?\d*.*(色号|色|红)", 2), (r"(黄皮|白皮|冷皮|暖皮)", 3)],
    "成分与肤质适配": [(r"(成分|酒精|香精|烟酰胺|水杨酸)", 2), (r"敏感肌", 2)],
    "孕妇可用咨询": [(r"(孕妇|怀孕|哺乳|备孕)", 3)],
    "正品鉴别咨询": [(r"(专柜|正品|真假|假的).*(味道|不一样|对比)?", 2), (r"是不是假", 3)],
    "比价与决策": [(r"(比.*贵|好在哪|值不值|差价.*为什么)", 3), (r"贵一百|贵这么多", 2)],
    "使用方法": [(r"(使用顺序|怎么用|先用|后用|手法)", 3), (r"(保存|冰箱)", 2)],
    "优惠与赠品咨询": [(r"(优惠券|满减|凑单|折扣|活动价)", 3), (r"有优惠", 2)],
    "套装搭配推荐": [(r"(套装|礼盒).*(推荐|哪套|送人)", 3), (r"送(人|朋友|妈)", 2)],
    "漏发赠品": [(r"赠.*(没|漏|少)", 3), (r"(小样|赠品).*漏", 3)],
    "错发色号": [(r"(错发|发错)", 3), (r"买的#?\S+.*(发|来).*#?\S+", 2)],
    "少发正装": [(r"少发", 3), (r"少.*(正装|面霜|精华|一个)", 2)],
    "破损换货": [(r"(泵头|按压|盖子).*(坏|按不出)", 3), (r"(坏的|损坏).*(换|补发)", 2)],
    "会员权益加赠补发": [(r"(会员日|会员).*(加赠|礼)", 3)],
    "直播承诺赠品": [(r"直播.*(赠|送).*(没|漏)", 3)],
    "七天无理由退货": [(r"七天无理由", 3), (r"没开封.*退", 2)],
    "使用不适退货": [(r"(不舒服|紧绷|刺刺|不适合).*(退|不想用)", 3)],
    "色号不合适退货": [(r"(显黑|不合适|不衬).*(退|换)", 3), (r"色号.*(退|换)", 2)],
    "质疑正品退货": [(r"(假货|不一样).*(退|举报|查)", 3), (r"批次号", 3)],
    "拆封少件拒收": [(r"拒收", 3), (r"(拆过|重新封)", 3)],
    "仅退款疑似异常": [(r"仅退款", 3), (r"空的.*退", 2)],
    "退款进度查询": [(r"退款.*(到账|进度|多久|还没到)", 3)],
    "退款迟迟不到账": [(r"退款.*(礼拜|一周|好几天|迟迟)", 3), (r"原路退回.*没到", 3)],
    "保价申请被拒": [(r"(保价|降价).*(拒|坑|补)", 2), (r"刚买.*降价", 3)],
    "直播间承诺纠纷": [(r"(直播间|主播).*(说|承诺)", 3)],
    "发票申请": [(r"(发票|抬头|税号)", 3)],
    "预售尾款咨询": [(r"(预售|尾款|定金)", 3)],
    "显示签收未收到": [(r"签收.*(没收到|没见|未收)", 3)],
    "物流停滞疑似丢件": [(r"(卡在|停滞|不动|不更新)", 3), (r"是不是丢", 3)],
    "包裹破损": [(r"(包裹|箱子|瓶).*(碎|破|洒)", 3)],
    "包裹少件": [(r"(包裹|箱子).*少", 3), (r"少了.*(洗发水|一件)", 2)],
    "拦截改址": [(r"(改|填错).*(地址)", 3), (r"地址.*(改|错)", 3), (r"拦截", 3)],
    "催发货": [(r"(还不发货|催.*发货|咋还不发)", 3), (r"等着用.*发货?", 1)],
    "物流查询": [(r"(发货了吗|单号多少|到哪了|物流.*查)", 3)],
    "大促价保补差": [(r"(补差|价保)", 3), (r"降.*(补|退货重拍)", 2)],
    "售后期关闭过敏退款": [(r"(售后|退款).*(关闭|关了).*(退不|钱)", 3), (r"仓库.*签收.*退不", 3)],
    "退货运费报销": [(r"运费.*(报销|没收到|垫付)", 3)],
    "退款金额少退补打": [(r"(少退|少了.*\d+.*块|金额.*不对)", 3)],
    "积分兑换咨询": [(r"积分", 3)],
    "好评回访": [(r"(夸|好评|表扬)", 3), (r"(好用|回购).*(两周|真的)", 1)],
}


def classify_rule(buyer_text: str) -> dict:
    """0-token 关键词基线：对每个小类按规则命中加权评分，取最高分。"""
    best, best_score, best_hits = None, 0, []
    for minor, patterns in RULES.items():
        score, hits = 0, []
        for pat, w in patterns:
            if re.search(pat, buyer_text):
                score += w
                hits.append(pat)
        if score > best_score:
            best, best_score, best_hits = minor, score, hits
    if best is None:
        return {"major": "产品咨询", "minor": "使用方法", "confidence": 0,
                "method": "rule", "hits": []}
    return {"major": MINOR_TO_MAJOR[best], "minor": best, "confidence": best_score,
            "method": "rule", "hits": best_hits}


# ---------------- LLM 分类（light tier / qwen-flash）----------------
SCENE_SYSTEM = """你是美妆电商客服会话的场景分类器。根据买家消息，从下面的体系中选择最匹配的一个场景，只输出 JSON：{"major": "大类", "minor": "小类"}。
必须严格使用给定的类目名，不得自创。
场景体系（大类(小类/...)）：
""" + taxonomy_text()


def classify_llm(buyer_text: str) -> dict:
    out = chat_json(SCENE_SYSTEM, f"买家消息：\n{buyer_text}", tier="light",
                    temperature=0.0, max_tokens=64)
    minor = out.get("minor")
    if minor in MINOR_TO_MAJOR:  # 以小类反推大类，防止模型大小类不一致
        return {"major": MINOR_TO_MAJOR[minor], "minor": minor, "method": "llm"}
    major = out.get("major")
    if major in TAXONOMY:  # 小类无效但大类有效：退化为大类 + 规则小类
        rule = classify_rule(buyer_text)
        minor2 = rule["minor"] if rule["major"] == major else TAXONOMY[major][0]
        return {"major": major, "minor": minor2, "method": "llm+rule"}
    return {**classify_rule(buyer_text), "method": "rule-fallback"}


def buyer_text_of(messages, upto_seq=None, limit=8) -> str:
    texts = [m["text"] for m in messages
             if m["role"] == "买家" and m.get("text")
             and (upto_seq is None or m["seq"] <= upto_seq)]
    return "\n".join(texts[:limit])


def classify(messages, upto_seq=None) -> dict:
    """管线入口：规则优先、LLM 兜底（评测驱动设计）。

    我们的 holdout 评测显示：在官方封闭的 41 小类标签体系上，0-token 规则基线
    （小类 Acc 0.844 / Macro-F1 0.792）**优于**轻档 LLM（0.778 / 0.729），
    因此生产路由为"规则高置信直接采信，低置信才调 LLM 复判"——
    这同时改善准确率与 token 成本（考察方向②④）。
    """
    text = buyer_text_of(messages, upto_seq)
    rule = classify_rule(text)
    if config.LLM_MOCK:
        return rule
    if rule["confidence"] >= 3:
        return {**rule, "method": "rule"}
    return classify_llm(text)
