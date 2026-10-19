import React, { useEffect, useState } from 'react'
import { RISK_META } from '../api.js'

// 前置智能客服子页面：中栏展示机器人接待记录 + 人工交接简报
export default function BotHandoffView({ sessionId, onClose }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    setLoading(true)
    ;(async () => {
      try {
        const { api } = await import('../api.js')
        setData(await api.botRecord(sessionId))
      } catch (e) {
        console.error(e)
      } finally {
        setLoading(false)
      }
    })()
  }, [sessionId])

  if (loading) return <main className="chat-window"><div className="placeholder">加载前置客服记录…</div></main>
  if (!data?.exists) {
    return (
      <main className="chat-window">
        <div className="chat-header">
          <span className="chat-buyer">🤖 前置智能客服记录</span>
          <button className="bot-reset" onClick={onClose}>← 返回会话</button>
        </div>
        <div className="placeholder"><div className="ph-icon">🤖</div><p>该会话没有前置智能客服记录</p></div>
      </main>
    )
  }

  const b = data.brief
  const riskRank = { 低: 1, 中: 2, 高: 3 }[b.risk?.level] ?? 1
  const riskMeta = RISK_META[riskRank]

  return (
    <main className="chat-window bot-handoff-view">
      <div className="chat-header">
        <div>
          <span className="chat-buyer">🤖 前置智能客服 · 已交接</span>
          <span className="chat-scene">{data.turns} 轮对话 · 来源：{data.source === 'demo' ? '演示数据' : data.source}</span>
        </div>
        <button className="bot-reset" onClick={onClose}>← 返回会话</button>
      </div>

      <div className="chat-scroll">
        {/* 交接摘要 */}
        <div className="bh-brief">
          <div className="bh-brief-head">📋 交接简报 <span className="tag-fusion">0-token 本地层生成</span></div>
          <div className="bh-grid">
            <div><label>当前情绪</label><span>{b.emotion} · {b.emotion_score}</span></div>
            <div><label>场景</label><span>{b.scene?.major} / {b.scene?.minor}</span></div>
            <div><label>升级风险</label>
              <span className="bh-risk" style={{ background: riskMeta.color }}>{b.risk?.level} · {b.risk?.score}</span>
            </div>
            <div><label>买家消息</label><span>{b.buyer_turns} 条</span></div>
          </div>
          {b.risk?.factors?.length > 0 && (
            <div className="bh-factors">
              {b.risk.factors.slice(0, 4).map((f, i) => (
                <span className="fc-factor" key={i}>{f.name} +{f.weight}</span>
              ))}
            </div>
          )}
          {b.handoff_reason?.reason && (
            <div className="bh-reason">转人工原因：{b.handoff_reason.reason}</div>
          )}
          <div className="bh-section"><label>建议开场白（可直接使用）</label>
            <div className="bh-opening">{b.suggested_opening}</div>
          </div>
          {b.compliance_hint && (
            <div className="bh-section"><label>合规提示</label>
              <div className="bh-compliance">{b.compliance_hint}</div>
            </div>
          )}
          {b.promises?.total > 0 && (
            <div className="bh-section"><label>已提取的服务承诺</label>
              {b.promises.items.slice(0, 4).map((p, i) => (
                <div className="bh-promise" key={i}>「{p.promise}」…{p.snippet}…</div>
              ))}
            </div>
          )}
          <div className="bh-note">{b.note}</div>
        </div>

        {/* 前置对话记录 */}
        <div className="bh-transcript-head">💬 前置对话记录</div>
        {data.transcript.map((m, i) => (
          <div key={i} className={`msg ${m.role === '买家' ? 'buyer' : 'agent'}`}>
            <div className="msg-meta">{m.role === '买家' ? '买家' : '智能客服'}</div>
            <div className="bubble">{m.text}</div>
          </div>
        ))}
      </div>
    </main>
  )
}
