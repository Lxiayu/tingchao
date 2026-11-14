import React, { useState } from 'react'

const STEPS = [
  { icon: '🌊', title: '听潮 Tide', sub: '数据共情者 · 让客服在爆发前一刻，读懂人心',
    body: '多源数据融合 · 情绪轨迹 · 共情回复 · 风险闭环 · 法规合规' },
  { icon: '⚡', title: '本地层秒出', sub: '0 token · 毫秒级',
    body: '情绪曲线 / 场景识别 / 升级风险 / 工单预填 / 合规卡\n点开会话立即呈现，LLM 精修异步补齐' },
  { icon: '🎬', title: '三大创新', sub: '可预演 · 可进化 · 可编排',
    body: '回复彩排室：三档回复先预演买家反应\n越改越懂你 + 案例记忆：本店经验越用越多\n流程编排：拖拽或一句话生成处置流程' },
  { icon: '⚖️', title: '合规即基础设施', sub: '不良反应法定报告',
    body: '按药监局第 16 号公告自动分级计时（30/15/3 日）\n字段对齐第 24 条记录要求，可一键导出上报包' },
]

export default function IntroOverlay({ onClose }) {
  const [i, setI] = useState(0)
  const s = STEPS[i]
  const last = i === STEPS.length - 1
  return (
    <div className="intro-mask" onClick={onClose}>
      <div className="intro-card" onClick={(e) => e.stopPropagation()}>
        <div className="intro-icon">{s.icon}</div>
        <div className="intro-title">{s.title}</div>
        <div className="intro-sub">{s.sub}</div>
        <div className="intro-body">{s.body.split('\n').map((l, k) => <div key={k}>{l}</div>)}</div>
        <div className="intro-dots">
          {STEPS.map((_, k) => <span key={k} className={k === i ? 'on' : ''} onClick={() => setI(k)} />)}
        </div>
        <div className="intro-btns">
          <button className="intro-skip" onClick={onClose}>跳过</button>
          {last
            ? <button className="intro-next" onClick={onClose}>开始使用 →</button>
            : <button className="intro-next" onClick={() => setI(i + 1)}>下一步 →</button>}
        </div>
      </div>
    </div>
  )
}
