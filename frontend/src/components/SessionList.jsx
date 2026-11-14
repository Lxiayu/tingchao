import React, { useEffect, useState } from 'react'
import { RISK_META } from '../api.js'
import { PLATFORM_LABEL, fmtSla } from './panel/utils.js'

export default function SessionList({ sessions, sessionsAt, current, onSelect }) {
  const [filter, setFilter] = useState('all')
  const [kw, setKw] = useState('')
  const [nowTick, setNowTick] = useState(Date.now())

  useEffect(() => {
    const t = setInterval(() => setNowTick(Date.now()), 1000)
    return () => clearInterval(t)
  }, [])

  const elapsed = sessionsAt ? Math.max(0, (nowTick - sessionsAt) / 1000) : 0
  const pendingCount = sessions.filter(s => s.reply_status === 'pending').length
  const riskCount = sessions.filter(s => s.risk_level >= 2).length

  const filtered = sessions.filter(s => {
    if (filter === 'pending' && s.reply_status !== 'pending') return false
    if (filter === 'risk' && s.risk_level < 2) return false
    if (kw && !(`${s.buyer_nick}${s.scene_major}${s.scene_minor}`.includes(kw))) return false
    return true
  }).sort((a, b) => (b.last_message_at || '').localeCompare(a.last_message_at || ''))

  return (
    <aside className="session-list">
      <div className="panel-header">
        <span>接待列表</span>
        <span className="count">{filtered.length}</span>
      </div>
      <div className="list-tools">
        <input placeholder="搜索买家/场景..." value={kw} onChange={e => setKw(e.target.value)} />
        <div className="filter-tabs">
          <button className={filter === 'all' ? 'on' : ''} onClick={() => setFilter('all')}>
            全部
          </button>
          <button className={filter === 'pending' ? 'on' : ''} onClick={() => setFilter('pending')}>
            待回 <b>{pendingCount}</b>
          </button>
          <button className={filter === 'risk' ? 'on' : ''} onClick={() => setFilter('risk')}>
            ⚠ {riskCount}
          </button>
        </div>
      </div>
      <div className="list-scroll">
        {filtered.map(s => {
          const meta = RISK_META[s.risk_level] || RISK_META[0]
          const pending = s.reply_status === 'pending'
          const remaining = s.remaining_sec != null ? s.remaining_sec - elapsed : null
          const slaClass = !pending ? 'done'
            : remaining == null ? ''
            : remaining <= 0 ? 'overdue' : remaining <= 60 ? 'soon' : ''
          return (
            <div
              key={s.session_id}
              data-session-id={s.session_id}
              className={`session-item ${current === s.session_id ? 'active' : ''} ${slaClass}`}
              onClick={() => onSelect(s.session_id)}
            >
              <div className="row1">
                <span className={`platform-badge ${s.platform || ''}`}>
                  {PLATFORM_LABEL[s.platform] || s.platform || '—'}
                </span>
                <span className="avatar" style={{ background: `${meta.color}18`, color: meta.color }}>
                  {(s.buyer_nick || '客').slice(0, 1)}
                </span>
                <span className="nick">{s.buyer_nick}</span>
                <span className={`sla-pill ${slaClass}`}>
                  {pending ? (remaining != null ? fmtSla(remaining) : '待回') : '已回复'}
                </span>
              </div>
              <div className="row2">
                <span className="scene">{s.scene_minor}</span>
                {s.has_image ? <span className="img-tag">图</span> : null}
                <span className="risk-dot" style={{ background: meta.color }} title={meta.label} />
              </div>
              <div className="row3">{s.last_message}</div>
              {s.risk_level >= 2 && s.risk_names?.length > 0 && (
                <div className="risk-names">{s.risk_names.join(' · ')}</div>
              )}
            </div>
          )
        })}
        {filtered.length === 0 && <div className="list-empty">没有符合条件的会话</div>}
      </div>
    </aside>
  )
}
