import React, { useEffect, useState } from 'react'
import { api, RISK_META } from '../api.js'

// 现场试聊：模拟买家真人进线 → 机器人接待 → 一键转人工生成简报
function LiveTrial() {
  const [history, setHistory] = useState([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [hint, setHint] = useState(null)
  const [brief, setBrief] = useState(null)
  const [briefBusy, setBriefBusy] = useState(false)

  const send = async () => {
    const text = input.trim()
    if (!text || busy) return
    const next = [...history, { role: '买家', text }]
    setHistory(next)
    setInput('')
    setBusy(true)
    setHint(null)
    setBrief(null)
    try {
      const out = await api.botMessage({ history: next })
      setHistory([...next, { role: '智能客服', text: out.bot_reply }])
      setHint(out.handoff)
    } catch {
      /* 错误提示由 api.js 统一 toast */
    } finally {
      setBusy(false)
    }
  }

  const genBrief = async () => {
    if (!history.length || briefBusy) return
    setBriefBusy(true)
    try {
      setBrief(await api.botHandoff({ history }))
    } catch {
      /* toast */
    } finally {
      setBriefBusy(false)
    }
  }

  const EXAMPLES = [
    '我的快递三天没更新了，到底还发不发？',
    '用了你们的面霜过敏了，脸上红肿刺痒',
    '我要投诉！再不给个说法我就打12315',
  ]

  return (
    <div className="bh-live">
      <div className="bh-live-head">🧪 现场试聊 <span className="tag-fusion">模拟买家进线 · 机器人接待</span></div>
      <div className="bh-live-examples">
        {EXAMPLES.map((t, i) => (
          <button key={i} className="bh-live-eg" onClick={() => setInput(t)}>{t}</button>
        ))}
      </div>
      {history.length > 0 && (
        <div className="bh-live-log">
          {history.map((m, i) => (
            <div key={i} className={`msg ${m.role === '买家' ? 'buyer' : 'agent'}`}>
              <div className="msg-meta">{m.role === '买家' ? '买家（你扮演）' : '智能客服'}</div>
              <div className="bubble">{m.text}</div>
            </div>
          ))}
        </div>
      )}
      <div className="bh-live-input">
        <input
          value={input}
          placeholder="以买家身份输入一句话，回车发送…"
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') send() }}
          disabled={busy}
        />
        <button onClick={send} disabled={busy || !input.trim()}>
          {busy ? '机器人回复中…' : '发送'}
        </button>
      </div>
      {hint && (
        <div className={`bh-handoff-hint ${hint.should ? 'warn' : ''}`}>
          {hint.should
            ? <>⚠️ 建议立即转人工 —— {hint.reason}</>
            : <>机器人可继续接待（未触发转人工规则）</>}
          <button className="bh-handoff-btn" onClick={genBrief} disabled={briefBusy}>
            {briefBusy ? '生成中…' : '生成交接简报 →'}
          </button>
        </div>
      )}
      {brief && (
        <div className="bh-brief bh-live-brief">
          <div className="bh-brief-head">📋 交接简报（现场生成）</div>
          <div className="bh-grid">
            <div><label>当前情绪</label><span>{brief.emotion} · {brief.emotion_score}</span></div>
            <div><label>场景</label><span>{brief.scene?.major} / {brief.scene?.minor}</span></div>
            <div><label>升级风险</label><span>{brief.risk?.level} · {brief.risk?.score}</span></div>
            <div><label>买家消息</label><span>{brief.buyer_turns} 条</span></div>
          </div>
          <div className="bh-section"><label>建议开场白（可直接使用）</label>
            <div className="bh-opening">{brief.suggested_opening}</div>
          </div>
          {brief.compliance_hint && (
            <div className="bh-section"><label>合规提示</label>
              <div className="bh-compliance">{brief.compliance_hint}</div>
            </div>
          )}
          <div className="bh-note">{brief.note}</div>
        </div>
      )}
    </div>
  )
}

// 前置智能客服子页面：中栏展示机器人接待记录 + 人工交接简报 + 现场试聊
export default function BotHandoffView({ sessionId, onClose }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    setLoading(true)
    ;(async () => {
      try {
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
          <span className="chat-buyer">🤖 前置智能客服</span>
          <button className="bot-reset" onClick={onClose}>← 返回会话</button>
        </div>
        <div className="chat-scroll">
          <LiveTrial />
          <div className="placeholder"><div className="ph-icon">📭</div><p>该会话暂无前置智能客服记录（可用上方试聊现场生成）</p></div>
        </div>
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
        <LiveTrial />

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
