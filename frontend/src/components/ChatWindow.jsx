import React, { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'

// 情绪色块：根据分数返回颜色
function emotionColor(score) {
  if (score == null) return null
  if (score < 0.35) return '#f5222d'   // 红：愤怒/强烈负面
  if (score < 0.55) return '#fa8c16'   // 橙：不满/焦虑
  return '#52c41a'                      // 绿：正常/正面
}

// 图片消息证据卡（官方未提供图片文件，以证据卡呈现并关联处理建议）
function ImageEvidenceCard({ path }) {
  const name = (path || '').split('/').pop() || 'image'
  const isDamage = name.includes('破损')
  const isShade = name.includes('色号')
  const isSkin = name.includes('过敏') || name.includes('红') || name.includes('疹')
  const label = isDamage ? '📦 破损证据' : isShade ? '🎨 色号对比' : isSkin ? '⚠️ 皮肤状况' : '🖼️ 买家上传'
  const hint = isDamage ? '可用于物流破损核实 · 建议归档'
    : isShade ? '可用于错发色号比对 · 建议归档'
    : isSkin ? '关联不良反应记录 · 法规要求留存'
    : '买家上传图片'
  return (
    <div className={`evidence-card ${isSkin ? 'skin' : ''}`}>
      <div className="ev-icon">{label}</div>
      <div className="ev-hint">{hint}</div>
      <div className="ev-path">{name}</div>
    </div>
  )
}

export default function ChatWindow({ messages, allCount, replaySeq, setReplaySeq, onAnalyzeUpto, session, analysis, onLearned, onSent }) {
  const scrollRef = useRef(null)
  const [draft, setDraft] = useState('')
  const [lastAiReply, setLastAiReply] = useState('')   // 采纳/参考的 AI 建议（用于编辑对比）
  const [learnTip, setLearnTip] = useState('')
  const [sent, setSent] = useState([])

  useEffect(() => {
    if (!session) { setSent([]); return }
    api.sentMessages(session.session_id)
      .then(d => setSent(d.items || []))
      .catch(() => setSent([]))
  }, [session?.session_id])

  useEffect(() => {
    scrollRef.current?.scrollTo(0, scrollRef.current.scrollHeight)
  }, [messages, sent])

  // 右栏点“针对某条消息” → 对话区滚动并高亮
  useEffect(() => {
    const handler = (e) => {
      const seq = e.detail
      const el = scrollRef.current?.querySelector(`[data-seq="${seq}"]`)
      if (!el) return
      el.scrollIntoView({ block: 'center', behavior: 'smooth' })
      el.classList.add('focus')
      setTimeout(() => el.classList.remove('focus'), 1800)
    }
    window.addEventListener('focus-message', handler)
    return () => window.removeEventListener('focus-message', handler)
  }, [])

  // 回复建议一键填入
  useEffect(() => {
    const handler = (e) => {
      setDraft(e.detail)
      setLastAiReply(e.detail)
      setLearnTip('')
    }
    window.addEventListener('use-reply', handler)
    return () => window.removeEventListener('use-reply', handler)
  }, [])

  // 发送 = 落库 + 学习信号；消息立即进入对话，倒计时停止
  const onSend = async () => {
    const text = draft.trim()
    if (!text || !session) return
    const aiText = lastAiReply
    try {
      const res = await api.sendReply({
        session_id: session.session_id,
        text,
        source: aiText ? 'ai_suggestion' : 'manual',
        ai_text: aiText,
        edited: !!aiText && aiText.trim() !== text,
      })
      setSent(prev => [...prev, { ...res.message, role: '客服', text }])
      setDraft('')
      setLastAiReply('')
      onSent?.()
    } catch {
      return
    }
    api.recordEdit({
      session_id: session.session_id,
      scene_minor: session.scene_minor,
      emotion: analysis?.analysis?.emotion || '',
      ai_text: aiText,
      sent_text: text,
      style: aiText ? 'AI 建议' : '',
    }).then(res => {
      setLearnTip(res.rule ? `🧠 已学到新规则：${res.rule}` : '已记录（本次与 AI 建议一致）')
      if (res.rule) onLearned?.()
    }).catch(() => {})
  }

  if (!session) {
    return (
      <main className="chat-window empty">
        <div className="placeholder">
          <div className="ph-icon">💬</div>
          <p>从左侧接待列表选择一个会话开始</p>
          <p className="ph-sub">高风险会话已自动排序置顶</p>
        </div>
      </main>
    )
  }

  const inReplay = replaySeq != null
  const maxSeq = allCount
  const curve = analysis?.analysis?.emotion_curve || []
  const shownMessages = inReplay
    ? messages
    : [...messages, ...sent.map(s => ({
        seq: `s${s.id}`, role: '客服', text: s.text,
        sent_at: s.created_at, content_type: '文本', isSent: true,
      }))]

  // 构建买家消息 → 情绪分的映射（curve 按买家文本消息顺序排列）
  // 相邻降幅 >0.25 标记为情绪急降点（emotion shift，0-token 规则检测）
  let buyerIdx = 0
  const msgEmotionMap = {}
  const dropSeqs = new Set()
  for (const m of messages) {
    if (m.role === '买家' && m.text && m.content_type !== '图片') {
      if (buyerIdx < curve.length) {
        msgEmotionMap[m.seq] = curve[buyerIdx]
        if (buyerIdx > 0 && curve[buyerIdx] - curve[buyerIdx - 1] < -0.25) {
          dropSeqs.add(m.seq)
        }
      }
      buyerIdx++
    }
  }

  const stepReplay = (delta) => {
    const cur = inReplay ? replaySeq : maxSeq
    const next = Math.max(1, Math.min(maxSeq, cur + delta))
    setReplaySeq(next)
    onAnalyzeUpto(next)
  }

  return (
    <main className="chat-window">
      <div className="chat-header">
        <div>
          <span className="chat-buyer">{session.buyer_nick}</span>
          <span className="chat-scene">{session.scene_major} / {session.scene_minor}</span>
        </div>
        <div className="replay-controls">
          <span className="replay-label">会话回放</span>
          <button onClick={() => stepReplay(-1)}>◀</button>
          <span className="replay-pos">{inReplay ? replaySeq : maxSeq}/{maxSeq}</span>
          <button onClick={() => stepReplay(1)}>▶</button>
          {inReplay && (
            <button className="replay-reset" onClick={() => { setReplaySeq(null); onAnalyzeUpto(undefined) }}>
              显示全部
            </button>
          )}
        </div>
      </div>
      <div className="chat-scroll" ref={scrollRef}>
        {shownMessages.map(m => {
          const isCurrent = inReplay && m.seq === replaySeq
          const emoScore = msgEmotionMap[m.seq]
          const emoClr = emotionColor(emoScore)
          return (
            <div key={m.seq} data-seq={m.seq}
                 className={`msg ${m.role === '买家' ? 'buyer' : 'agent'} ${isCurrent ? 'current' : ''}`}>
              <div className="msg-meta">
                <span className={`msg-avatar ${m.role === '买家' ? 'buyer' : 'agent'}`}>
                  {m.role === '买家' ? (m.buyer_nick || '客').slice(0, 1) : '✦'}
                </span>
                <span className="msg-name">{m.role === '买家' ? m.buyer_nick : '客服'}</span>
                <span className="msg-time">{m.isSent ? '刚刚' : (m.sent_at || '').slice(11, 16)}</span>
                {/* P3.2: 情绪色块标注（仅买家文本消息） */}
                {emoClr && (
                  <span className="emo-dot" style={{ background: emoClr }} title={`情绪分 ${emoScore?.toFixed(2)}`} />
                )}
                {dropSeqs.has(m.seq) && (
                  <span className="emo-drop" title="情绪急降点：负面信号集中出现">↘ 急降</span>
                )}
              </div>
              <div className="bubble">
                {m.content_type === '图片'
                  ? <ImageEvidenceCard path={m.image_path} />
                  : m.text}
              </div>
            </div>
          )
        })}
      </div>
      <div className="chat-input">
        <textarea
          value={draft}
          onChange={e => setDraft(e.target.value)}
          placeholder="输入回复，或点击右侧素材「插入并编辑」…"
        />
        <div className="input-actions">
          {analysis?.analysis?.emotion && (
            <span className="strategy-hint">
              💡 {analysis.analysis.strategy?.slice(0, 40)}
            </span>
          )}
          <button className="send" onClick={onSend}>发送</button>
        </div>
        {learnTip && <div className="learn-tip">{learnTip}</div>}
      </div>
    </main>
  )
}
