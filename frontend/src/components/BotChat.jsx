import React, { useState } from 'react'
import { api, RISK_META } from '../api.js'

// 情绪色
function emotionColor(score) {
  if (score == null) return '#8c8c8c'
  if (score < 0.35) return '#f5222d'
  if (score < 0.55) return '#fa8c16'
  return '#52c41a'
}

export default function BotChat() {
  const [history, setHistory] = useState([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [trig, setTrig] = useState(null)
  const [brief, setBrief] = useState(null)

  const send = async () => {
    const text = input.trim()
    if (!text || busy) return
    const next = [...history, { role: '买家', text }]
    setHistory(next)
    setInput('')
    setBusy(true)
    try {
      const r = await api.botMessage(next)
      setHistory([...next, { role: '机器人', text: r.bot_reply }])
      setTrig(r.handoff?.should ? r.handoff : null)
    } catch (e) {
      console.error(e)
    } finally {
      setBusy(false)
    }
  }

  const doHandoff = async () => {
    if (busy) return
    setBusy(true)
    try {
      setBrief(await api.botHandoff(history))
    } catch (e) {
      console.error(e)
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="chat-window bot-chat">
      <div className="chat-header">
        <div>
          <span className="chat-buyer">🤖 智能客服（前置接待）</span>
          <span className="chat-scene">买家第一触点 · 命中风险即刻转人工</span>
        </div>
        {history.length > 0 && (
          <button className="bot-reset" onClick={() => { setHistory([]); setBrief(null); setTrig(null) }}>
            重新开始
          </button>
        )}
      </div>

      <div className="chat-scroll">
        {history.length === 0 && (
          <div className="placeholder">
            <div className="ph-icon">🤖</div>
            <p>这是消费者第一触点：智能客服机器人</p>
            <p className="ph-sub">试试输入"用你们面膜过敏了，我人在医院"或"不行我就走12315"</p>
          </div>
        )}
        {history.map((m, i) => (
          <div key={i} className={`msg ${m.role === '买家' ? 'buyer' : 'agent'}`}>
            <div className="msg-meta">{m.role}</div>
            <div className="bubble">{m.text}</div>
          </div>
        ))}
        {busy && <div className="msg agent"><div className="bubble">思考中…</div></div>}
      </div>

      {/* 转人工提示 */}
      {trig?.should && !brief && (
        <div className="bot-handoff-bar">
          <span>⚠ 检测到{trig.reason}，建议立即转人工</span>
          <button onClick={doHandoff} disabled={busy}>
            {busy ? '生成中…' : '转人工 · 生成交接简报'}
          </button>
        </div>
      )}

      {/* 交接简报 */}
      {brief && (
        <div className="handoff-brief">
          <div className="hb-head">📋 人工客服交接简报 <span className="tag-fusion">0-token 本地层生成</span></div>
          <div className="hb-grid">
            <div><label>当前情绪</label>
              <span style={{ color: emotionColor(brief.emotion_score) }}>
                {brief.emotion} · {brief.emotion_score}
              </span>
            </div>
            <div><label>场景</label><span>{brief.scene.major} / {brief.scene.minor}</span></div>
            <div><label>升级风险</label>
              <span className={`fc-level fc-${brief.risk.level}`}>{brief.risk.level} · {brief.risk.score}</span>
            </div>
            <div><label>买家消息</label><span>{brief.buyer_turns} 条</span></div>
          </div>
          {brief.risk.factors?.length > 0 && (
            <div className="hb-factors">
              {brief.risk.factors.slice(0, 3).map((f, i) => (
                <span className="fc-factor" key={i}>{f.name} +{f.weight}</span>
              ))}
            </div>
          )}
          <div className="hb-section"><label>建议开场白（可直接使用）</label>
            <div className="hb-opening">{brief.suggested_opening}</div>
          </div>
          {brief.compliance_hint && (
            <div className="hb-section"><label>合规提示</label>
              <div className="hb-compliance">{brief.compliance_hint}</div>
            </div>
          )}
          {brief.promises?.total > 0 && (
            <div className="hb-section"><label>已提取的服务承诺</label>
              {brief.promises.items.slice(0, 3).map((p, i) => (
                <div className="hb-promise" key={i}>「{p.promise}」{p.snippet}</div>
              ))}
            </div>
          )}
          <div className="hb-note">{brief.note}</div>
        </div>
      )}

      <div className="chat-input">
        <textarea
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send() } }}
          placeholder="以买家身份输入…"
        />
        <div className="input-actions">
          <button className="send" onClick={send} disabled={busy || !input.trim()}>发送</button>
        </div>
      </div>
    </main>
  )
}
