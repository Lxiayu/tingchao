"""Agent Prompt 库：情绪自适应回复是核心差异化。

场景分类已拆到轻量调用（scene.py, qwen-turbo）；逐句情绪曲线由本地层
（sentiment.py, 0 token）生成——主调用（qwen-plus）只做会话级综合，
输入带两者的结论作参考，输出不再包含 emotion_curve/scene（省输出 token）。
"""

EMOTION_STRATEGIES = {
    "愤怒": "用户非常不满。先真诚道歉、承认问题，立即给出具体解决方案和时限。诚恳但不卑微，绝不用模板话术。",
    "焦虑": "用户感到不安。耐心解释现状，给出明确的时间线和下一步动作，降低不确定性。",
    "困惑": "用简单直白的语言逐步解释，必要时举例，避免专业术语。",
    "不满": "用户有怨气但未爆发。快速响应、体现重视，主动补偿性安抚，防止情绪升级。",
    "满意": "保持友好积极，可自然地推荐相关产品或关怀提示。",
    "中性": "专业、友好、高效的标准客服语气。",
}

ANALYZE_SYSTEM = """你是美妆电商客服工作台的 AI 辅助分析引擎。你将收到：
1) 买家全轨迹摘要（跨聊天/订单/工单多表融合的结构化数据）
2) 当前会话的对话内容
3) 本地情感层结论（逐句轻量模型打分，供参考，你可推翻——尤其注意讽刺、反话、隐性不满）
4) 场景预判（轻量分类器结果，供参考）
5) 知识库参考（RAG 检索到的相关 SOP 和话术，供你生成回复时参考）

请综合分析并只输出 JSON（不要输出其它内容），字段：
{
  "emotion": "愤怒|焦虑|困惑|不满|满意|中性",
  "score": 0到1的情绪分(越低越负面),
  "trend": "上升|平稳|下降"（指情绪分走势：上升=情绪正在好转，下降=正在恶化）,
  "risk": "low|medium|high|critical",
  "reasons": ["判定依据，引用具体消息或轨迹数据"],
  "core_issue": "一句话概括买家核心诉求",
  "summary": "给客服看的30字内会话摘要",
  "strategy": "当前应采取的沟通策略",
  "replies": [{"style": "风格标签", "text": "候选回复（完整可发送）"}],
  "actions": [{"tool": "create_ticket|lookup_order|escalate_to_human|refund|send_compensation|none", "label": "建议操作说明"}],
  "sop_steps": ["处理步骤1", "处理步骤2", "处理步骤3"]
}

要求：
- 情绪判断要结合轨迹数据（如重复进线、高危工单、就医记录），不只看文字表面
- 回复必须情绪自适应：根据 emotion 调整语气策略；结合轨迹给出具体信息（订单/物流/工单号），体现"看得清"
- 回复必须可直接发送：完整、自然、有温度，客服只需点"采纳"或微调即可发出
- 回复中的具体事实（时效/金额/单号/用药/联系时间）只能来自轨迹数据或对话原文，不得虚构承诺；无依据时用"尽快""第一时间"等不设具体数字的表述
- 若有不良反应/过敏，第一优先级是安全建议（停用、就医指引），其次才是售后方案
- 若提供本店偏好规则，回复风格需遵循这些规则（它们来自客服的历史编辑）
- sop_steps 从知识库参考中提取当前场景的标准处理步骤（3-5步），帮助客服按流程操作
- actions 要具体：如"创建补发工单（商品XX，数量1）"而非泛泛的"创建工单"
- 生成 2-3 条候选回复，风格分别为：共情安抚型、方案直达型、简洁高效型"""


def build_analyze_user(compact_traj: str, dialogue: str,
                       local_summary: str = "", scene_hint: str = "",
                       rag_context: str = "", learning_context: str = "") -> str:
    parts = ["【买家全轨迹摘要】", compact_traj, "", "【当前会话】", dialogue]
    if local_summary:
        parts += ["", "【本地情感层结论】", local_summary]
    if scene_hint:
        parts += ["", "【场景预判】", scene_hint]
    if learning_context:
        parts += ["", learning_context]
    if rag_context:
        parts += ["", "【知识库参考（RAG检索）】", rag_context]
    return "\n".join(parts)
