import React, { useEffect, useState } from 'react'
import { api } from '../../api.js'

export default function BotHandoffButton({ sessionId, onOpenBot }) {
  const [summary, setSummary] = useState(null)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    setOpen(false)
    if (!sessionId) { setSummary(null); return }
    api.botSummary(sessionId)
      .then(setSummary)
      .catch(() => setSummary({ exists: false }))
  }, [sessionId])

  if (!summary?.exists) return null
  const s = summary.summary

  return (
    <div className="bot-fab-wrap">
      {open && (
        <div className="bot-pop">
          <div className="bot-pop-head">
            <span>前置智能客服</span>
            <button onClick={() => setOpen(false)}>×</button>
          </div>
          <div className="bot-pop-body">
            <div>已沟通 <b>{s.turns}</b> 轮后转人工{s.handoff_reason ? `（${s.handoff_reason}）` : ''}</div>
            <div className="bot-pop-meta">
              交接情绪 <b>{s.emotion}</b> · 风险 <b>{s.risk_level} {s.risk_score}</b>
            </div>
            <div className="bot-pop-meta">
              场景 {s.scene?.major}/{s.scene?.minor}
            </div>
            {s.source === 'demo' && <div className="bot-pop-demo">演示数据</div>}
            <button className="bot-pop-open" onClick={() => onOpenBot?.(sessionId)}>
              查看完整记录与交接简报 →
            </button>
          </div>
        </div>
      )}
      <button className={`bot-fab ${open ? 'on' : ''}`} title="前置智能客服交接信息"
        onClick={() => setOpen(v => !v)}>
        🤖
      </button>
    </div>
  )
}
