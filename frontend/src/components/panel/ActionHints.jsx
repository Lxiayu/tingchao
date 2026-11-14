import React from 'react'

export default function ActionHints({ prefill, escalation, compliance, promises, onOpen }) {
  const chips = []
  if (prefill) {
    chips.push({
      key: 'ticket', icon: '📝', label: '工单待处理',
      meta: prefill.mode === 'follow_up' ? '跟进' : '新建', tone: 'ticket',
    })
  }
  if (escalation && escalation.level !== '关注') {
    chips.push({
      key: 'escalation', icon: '🚨', label: '需升级',
      meta: escalation.level, tone: escalation.level === '紧急' ? 'urgent' : 'warn',
    })
  }
  if (compliance) {
    const days = compliance.legal?.days_left
    chips.push({
      key: 'compliance', icon: '⚖️', label: '合规登记',
      meta: days == null ? '待确认' : (days < 0 ? `超期 ${-days} 天` : `剩 ${days} 天`),
      tone: days != null && days <= 3 ? 'urgent' : 'warn',
    })
  }
  if (promises?.total > 0) {
    chips.push({
      key: 'promises', icon: '📌', label: '服务承诺',
      meta: `${promises.total} 条待兑现`, tone: 'promise',
    })
  }
  if (!chips.length) return null

  return (
    <div className="action-hints">
      {chips.map(c => (
        <button key={c.key} className={`ah-chip ${c.tone}`} onClick={() => onOpen(c.key)}>
          <span>{c.icon}</span>
          <b>{c.label}</b>
          <em>{c.meta}</em>
        </button>
      ))}
    </div>
  )
}
