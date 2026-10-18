"""量化评估体系（技术方案 §五，对应官方考察方向②"鼓励可量化评估标准"）。

- split.py    ：138 会话按官方 scene_minor 分层抽样 → dev/holdout（固定种子，可复现）
- metrics.py  ：Accuracy / Macro-F1 / 混淆统计（手写实现，零额外依赖）
- run_scene.py：场景识别评测（rule 基线 vs qwen-flash），GT = 官方 scene_major/minor 标签
- run_risk.py ：高危会话识别评测（仅凭聊天文本预测），GT = 工单反推（加急/异常/不良反应）
- report.py   ：汇总生成 markdown 评测报告（PPT 素材）
"""
