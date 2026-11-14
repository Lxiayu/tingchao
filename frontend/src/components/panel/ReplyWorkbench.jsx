import React, { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { ROUTE_LABEL, focusMessage, truncate, useReply } from './utils.js'
import PhraseLibrary from './PhraseLibrary.jsx'

function ComplianceBadge({ compliance }) {
  if (!compliance?.checked) return null
  return (
    <span className={`rw-compliance ${compliance.rewritten ? 'warn' : 'ok'}`}>
      {compliance.rewritten
        ? `已合规改写（${compliance.hits.join('、')}）`
        : '合规通过'}
    </span>
  )
}

function Grounding({ grounding }) {
  if (!grounding) return null
  if (!grounding.passed) {
    return (
      <div className="rw-grounding warn">
        待核实：{grounding.ungrounded.join('、')}
      </div>
    )
  }
  if (grounding.claims?.length) {
    return <div className="rw-grounding ok">数字有依据：{grounding.claims.join('、')}</div>
  }
  return null
}

function CloudCard({ reply, index }) {
  return (
    <div className={`rw-item cloud ${index === 0 ? 'top' : ''}`}>
      <div className="rw-item-head">
        <span className="rw-style">{reply.style || `方案 ${index + 1}`}</span>
        <ComplianceBadge compliance={reply.compliance} />
      </div>
      <div className="rw-item-text">{reply.text}</div>
      <Grounding grounding={reply.grounding} />
      <div className="rw-item-actions">
        <button className="rw-insert" onClick={() => useReply(reply.text)}>
          {reply.grounding && !reply.grounding.passed ? '插入并核实' : '插入并编辑'}
        </button>
      </div>
    </div>
  )
}

function LocalCard({ item, index }) {
  const missing = item.missing || []
  const slots = Object.entries(item.slots || {}).slice(0, 3)
  return (
    <div className={`rw-item local ${index === 0 ? 'top' : ''}`}>
      <div className="rw-item-text">{item.text}</div>
      <div className="rw-item-meta">
        <span className="rw-src">{item.source}</span>
        <span>匹配 {item.match}</span>
        {missing.length
          ? <span className="rw-missing">缺 {missing.join('、')}</span>
          : <span className="rw-ok">槽位齐</span>}
      </div>
      {item.why && <div className="rw-item-why">{item.why}</div>}
      {slots.length > 0 && (
        <div className="rw-slots">
          {slots.map(([k, v]) => <span key={k} className="rw-slot">{k} {v}</span>)}
        </div>
      )}
      <div className="rw-item-actions">
        <button className="rw-insert" onClick={() => useReply(item.text)}>
          {missing.length ? '插入并补全' : '插入并编辑'}
        </button>
      </div>
    </div>
  )
}

export default function ReplyWorkbench({ suggestion, analysis, analyzing, sessionId, replaySeq }) {
  const [tab, setTab] = useState('local')
  const [rehearsal, setRehearsal] = useState(null)
  const [rehearsalBusy, setRehearsalBusy] = useState(false)

  const a = analysis?.analysis
  const route = suggestion?.route || ''
  const status = suggestion?.status || ''
  const items = suggestion?.items || []
  const cloudReplies = a?.replies || []
  const target = suggestion?.target
  const scene = suggestion?.scene || {}
  const stage = suggestion?.stage

  useEffect(() => {
    setTab(route === 'cloud' ? 'cloud' : 'local')
    setRehearsal(null)
  }, [sessionId, replaySeq])

  useEffect(() => {
    if (route === 'cloud') setTab('cloud')
  }, [route])

  const runRehearsal = async () => {
    const candidates = cloudReplies.map(r => ({ style: r.style, text: r.text }))
    if (!candidates.length || rehearsalBusy) return
    setRehearsalBusy(true)
    setRehearsal(null)
    try {
      setRehearsal(await api.rehearse(sessionId, candidates))
    } catch (err) {
      setRehearsal({ error: String(err) })
    } finally {
      setRehearsalBusy(false)
    }
  }

  if (!suggestion) {
    return (
      <section className="reply-workbench">
        <div className="rw-head"><span className="rw-title">情绪工作台</span></div>
        <div className="rw-body"><div className="rw-waiting">正在读取本会话素材…</div></div>
      </section>
    )
  }

  if (status === 'handled') {
    return (
      <section className="reply-workbench">
        <div className="rw-head">
          <span className="rw-title">情绪工作台</span>
          <span className="rw-route handled">已回复</span>
        </div>
        <div className="rw-body">
          <div className="rw-handled">
            <b>没有待回复的买家消息</b>
            {suggestion.last_agent?.text && (
              <div className="rw-handled-last">
                最后回复（{suggestion.last_agent.sent_at?.slice(11, 16)}）：
                {truncate(suggestion.last_agent.text, 54)}
              </div>
            )}
          </div>
        </div>
      </section>
    )
  }

  if (status === 'empty') {
    return (
      <section className="reply-workbench">
        <div className="rw-head">
          <span className="rw-title">情绪工作台</span>
          <span className="rw-route handled">回放点</span>
        </div>
        <div className="rw-body"><div className="rw-waiting">回放点尚无买家消息。</div></div>
      </section>
    )
  }

  const missing = Array.from(new Set(items.flatMap(i => i.missing || [])))
  const clarifyQuestion = missing.length
    ? `麻烦您提供一下${missing.join('、')}，我马上帮您核实~`
    : '方便您具体描述一下遇到的问题吗？我马上帮您处理~'
  const hasCloud = route === 'cloud' || cloudReplies.length > 0
  const effectiveTab = tab === 'cloud' && !hasCloud ? 'local' : tab

  return (
    <section className="reply-workbench">
      <div className="rw-head">
        <span className="rw-title">情绪工作台</span>
        <span className={`rw-route ${route}`}>{ROUTE_LABEL[route] || route}</span>
      </div>

      <div className="rw-context">
        {target && (
          <button className="rw-target" onClick={() => focusMessage(target.seq)}
            title={target.text}>
            针对 {target.sent_at?.slice(11, 16)}「{truncate(target.text, 30)}」
          </button>
        )}
        <span className="rw-tag">{scene.major}/{scene.minor}</span>
        {stage && <span className="rw-tag stage">{stage}</span>}
      </div>

      {a?.strategy && (
        <div className="rw-strategy" title={a.strategy}>策略：{truncate(a.strategy, 52)}</div>
      )}

      {route === 'clarify' && (
        <div className="rw-clarify">
          <div className="rw-clarify-title">先补信息，再给方案</div>
          <div className="rw-clarify-q">{clarifyQuestion}</div>
          <button className="rw-insert secondary" onClick={() => useReply(clarifyQuestion)}>
            插入澄清句
          </button>
        </div>
      )}

      <div className="rw-tabs">
        {hasCloud && (
          <button className={`rw-tab ${effectiveTab === 'cloud' ? 'on' : ''}`}
            onClick={() => setTab('cloud')}>
            云端 {cloudReplies.length || 3} 版
          </button>
        )}
        <button className={`rw-tab ${effectiveTab === 'local' ? 'on' : ''}`}
          onClick={() => setTab('local')}>
          本店素材 {items.length}
        </button>
        <button className={`rw-tab ${effectiveTab === 'phrase' ? 'on' : ''}`}
          onClick={() => setTab('phrase')}>话术库</button>
      </div>

      <div className="rw-body">
        {effectiveTab === 'cloud' && (
          <>
            {cloudReplies.length > 0 ? (
              <>
                <div className="rw-cloud-head">
                  <span>云端增强 · 三种语气</span>
                  <button className="rw-rehearse" disabled={rehearsalBusy} onClick={runRehearsal}>
                    {rehearsalBusy ? '预演中…' : '预演对比'}
                  </button>
                </div>
                {cloudReplies.map((r, i) => <CloudCard key={i} reply={r} index={i} />)}
                {analysis?.local_layer?.rag_sources?.length > 0 && (
                  <div className="rw-source">
                    依据：{analysis.local_layer.rag_sources
                      .map(s => s.source.replace(/^\d+_/, '')).join(' · ')}
                  </div>
                )}
              </>
            ) : (
              <div className="rw-waiting">
                {analyzing ? '云端增强中… 本店素材可先用' : '本次未触发云端增强'}
              </div>
            )}
          </>
        )}

        {effectiveTab === 'local' && (
          items.length > 0 ? (
            items.map((it, i) => <LocalCard key={it.template_id || i} item={it} index={i} />)
          ) : (
            <div className="rw-waiting">
              {route === 'clarify'
                ? '没有足够信息匹配素材，先插入上面的澄清句。'
                : '本会话暂无匹配素材，可直接手写回复。'}
            </div>
          )
        )}

        {effectiveTab === 'phrase' && <PhraseLibrary />}

        {rehearsal?.error && <div className="action-error">预演失败：{rehearsal.error}</div>}
        {rehearsal?.items?.length > 0 && (
          <div className="rw-rehearsal">
            <div className="rw-rehearsal-head">预演结果（仅候选间相对比较）</div>
            {rehearsal.items.map((it) => (
              <div className={`rw-rehearsal-item ${it.index === rehearsal.recommended_index ? 'best' : ''}`} key={it.index}>
                <b>{rehearsal.styles?.[it.index] || `第 ${it.index + 1} 版`}</b>
                {it.index === rehearsal.recommended_index && <span className="rw-best">推荐</span>}
                <span>预演情绪 {it.emotion_after} · 升级概率 {Math.round((it.escalation_prob ?? 0) * 100)}%</span>
              </div>
            ))}
            <div className="rw-rehearsal-note">{rehearsal.note}</div>
          </div>
        )}
      </div>

      {a?.sop_steps?.length > 0 && (
        <details className="rw-sop">
          <summary>标准处理步骤（{a.sop_steps.length}）</summary>
          {a.sop_steps.map((s, i) => (
            <div className="rw-sop-step" key={i}><b>{i + 1}</b>{s}</div>
          ))}
        </details>
      )}
    </section>
  )
}
