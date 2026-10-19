import React, { useState } from 'react'
import { RISK_META } from '../api.js'

export default function SessionList({ sessions, current, onSelect }) {
  const [filter, setFilter] = useState('all')
  const [kw, setKw] = useState('')

  const filtered = sessions.filter(s => {
    if (filter === 'risk' && s.risk_level < 2) return false
    if (kw && !(`${s.buyer_nick}${s.scene_major}${s.scene_minor}`.includes(kw))) return false
    return true
  })

  return (
    <aside className="session-list">
      <div className="panel-header">
        <span>接待列表</span>
        <span className="count">{filtered.length}</span>
      </div>
      <div className="list-tools">
        <input placeholder="搜索买家/场景..." value={kw} onChange={e => setKw(e.target.value)} />
        <div className="filter-tabs">
          <button className={filter === 'all' ? 'on' : ''} onClick={() => setFilter('all')}>全部</button>
          <button className={filter === 'risk' ? 'on' : ''} onClick={() => setFilter('risk')}>
            ⚠ 高风险 {sessions.filter(s => s.risk_level >= 2).length}
          </button>
        </div>
      </div>
      <div className="list-scroll">
        {filtered.map(s => {
          const meta = RISK_META[s.risk_level]
          return (
            <div
              key={s.session_id}
              className={`session-item ${current === s.session_id ? 'active' : ''}`}
              onClick={() => onSelect(s.session_id)}
            >
              <div className="row1">
                <span className="avatar" style={{ background: `${meta.color}18`, color: meta.color }}>
                  {(s.buyer_nick || '客').slice(0, 1)}
                </span>
                <span className="nick">{s.buyer_nick}</span>
                <span className="risk-dot" style={{ background: meta.color }} title={meta.label} />
              </div>
              <div className="row2">
                <span className="scene">{s.scene_minor}</span>
                {s.has_image ? <span className="img-tag">图</span> : null}
              </div>
              <div className="row3">{s.last_message}</div>
              {s.risk_level >= 2 && (
                <div className="risk-names">{s.risk_names.join(' · ')}</div>
              )}
            </div>
          )
        })}
      </div>
    </aside>
  )
}
