import React, { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { toast, truncate, useReply } from './utils.js'

const TITLES = {
  trajectory: '买家全轨迹',
  ticket: '工单预填',
  escalation: '风险升级路径',
  compliance: '法律合规',
  promises: '服务承诺台账',
  closing: '结束语',
}

function TrajectoryPanel({ trajectory, replayAt }) {
  if (!trajectory) return <div className="pd-empty">暂无轨迹数据</div>
  const ov = trajectory.buyer_overview || {}
  const timeline = (trajectory.timeline || [])
    .filter(e => !replayAt || (e.time || '') <= replayAt)
  return (
    <>
      <div className="overview-grid">
        <div><b>{ov.session_count ?? 0}</b><span>进线</span></div>
        <div><b>{ov.order_count ?? 0}</b><span>订单</span></div>
        <div><b>¥{ov.total_paid ?? 0}</b><span>累计消费</span></div>
        <div><b>{ov.open_tickets ?? 0}</b><span>未结工单</span></div>
      </div>
      {(trajectory.current_orders || []).map(o => (
        <div className="mini-item" key={o.order_id}>
          🛒 {o.product_name}
          <div className="mini-sub">¥{o.paid_amount} · {o.status} · {o.courier || '未发货'}</div>
        </div>
      ))}
      {(trajectory.current_tickets || []).map(t => (
        <div className="mini-item" key={t.ticket_id}>
          📄 {t.ticket_type}工单
          <span className={`ticket-status ${t.status === '已完结' ? 'done' : 'open'}`}>{t.status}</span>
          <div className="mini-sub">{t.ticket_id} · 处理人 {t.handler || '-'}</div>
        </div>
      ))}
      <h4 className="pd-subtitle">服务时间线{replayAt ? '（截至回放点）' : ''}</h4>
      <div className="timeline">
        {timeline.map((e, i) => (
          <div className={`tl-item tl-${e.type}`} key={i}>
            <span className="tl-time">{(e.time || '').slice(5, 16)}</span>
            <span className="tl-label">{e.label}</span>
          </div>
        ))}
      </div>
    </>
  )
}

function ClosingPanel() {
  const [items, setItems] = useState([])

  useEffect(() => {
    api.closings().then(d => setItems(d.items || [])).catch(() => {})
  }, [])

  return (
    <>
      <p className="pd-note">
        电商平台要求会话以客服最后一句结束。买家说完最后一句后，
        点一条插入输入框，可再编辑后发送。
      </p>
      <p className="pd-note dim">
        这些是 stage=收尾 的模板，跨多个场景，文本相似度分不出高下，
        所以不交给模型排序——按当下情境点选即可。
      </p>
      <h4 className="pd-subtitle">可点选的结束语（{items.length}）</h4>
      {items.map(it => (
        <div className="mini-item closing-row" key={it.template_id}>
          <button className="closing-insert" onClick={() => useReply(it.text)}
                  title="插入并编辑">
            {it.text}
          </button>
          <div className="mini-sub">
            {it.scene_minor || '通用'} · {it.source} · {it.template_id}
          </div>
        </div>
      ))}
    </>
  )
}

function TicketPanel({ sessionId, prefill, coreIssue, sceneMinor }) {
  const [form, setForm] = useState(null)
  const [remark, setRemark] = useState('')
  const [done, setDone] = useState(null)
  const [pending, setPending] = useState(false)

  useEffect(() => {
    setForm(prefill ? JSON.parse(JSON.stringify(prefill)) : null)
    setRemark('')
    setDone(null)
  }, [prefill, sessionId])

  const blank = () => setForm({
    mode: 'new',
    ticket_type: sceneMinor || '售后处理',
    reason: coreIssue || '',
    detail: {},
  })

  const setField = (k, v) => setForm(f => ({ ...f, [k]: v }))
  const setDetail = (k, v) => setForm(f => ({ ...f, detail: { ...(f?.detail || {}), [k]: v } }))

  const submit = () => {
    if (!form || done || pending) return
    setPending(true)
    api.submitTicket(sessionId, { ...form, remark })
      .then(setDone)
      .catch(e => setDone({ ok: false, error: String(e) }))
      .finally(() => setPending(false))
  }

  if (!form) {
    return (
      <div className="pd-empty">
        <p>当前会话未触发工单预填。</p>
        <button className="pd-btn" onClick={blank}>手动新建工单</button>
      </div>
    )
  }

  return (
    <section className="card ticket-prefill-card">
      <div className="card-title">
        工单信息
        <span className={`prefill-mode ${form.mode}`}>
          {form.mode === 'new' ? '新建' : '跟进'}
        </span>
        <span className="prefill-edit-hint">可直接修改</span>
      </div>
      {coreIssue && <div className="prefill-ai-brief"><span className="ai-tag">AI</span> {coreIssue}</div>}
      {form.mode === 'follow_up' && (
        <div className="prefill-followup">
          已有工单 {form.existing_ticket_id}（{form.existing_status}）
        </div>
      )}
      <div className="prefill-grid">
        <div className="prefill-field"><label>工单类型</label>
          <input value={form.ticket_type || ''} onChange={e => setField('ticket_type', e.target.value)} />
        </div>
        <div className="prefill-field"><label>售后原因</label>
          <input value={form.reason || ''} onChange={e => setField('reason', e.target.value)} />
        </div>
        {form.product_name && (
          <div className="prefill-field"><label>商品</label>
            <input value={form.product_name} onChange={e => setField('product_name', e.target.value)} />
          </div>
        )}
        {form.order_id && (
          <div className="prefill-field"><label>关联订单</label>
            <input value={form.order_id} onChange={e => setField('order_id', e.target.value)} />
          </div>
        )}
        {Object.entries(form.detail || {}).map(([k, v]) => (
          <div className="prefill-field" key={k}><label>{k}</label>
            <input value={v ?? ''} onChange={e => setDetail(k, e.target.value)} />
          </div>
        ))}
      </div>
      <textarea className="prefill-remark" rows={2} value={remark}
        placeholder="备注（随工单一起提交，如：已电话联系买家 / 补偿方案 / 特殊情况说明）"
        onChange={e => setRemark(e.target.value)} />
      <div className="prefill-flags">
        {form.urgent === 1 && <span className="flag urgent">加急</span>}
        {form.abnormal === 1 && <span className="flag abnormal">异常标记</span>}
      </div>
      {done?.ok ? (
        <div className="action-done">✓ 工单已创建 {done.ticket_id} · 状态：{done.status}</div>
      ) : done ? (
        <div className="action-error">✗ 提交失败：{done.error}</div>
      ) : (
        <button className="prefill-submit-btn" disabled={pending} onClick={submit}>
          {pending ? '提交中…' : '确认提交工单'}
        </button>
      )}
    </section>
  )
}

function EscalationPanel({ sessionId, escalation, finalRisk, reasons }) {
  const [done, setDone] = useState(null)
  const [pending, setPending] = useState(false)

  useEffect(() => { setDone(null) }, [sessionId])

  if (!escalation || escalation.level === '关注') {
    return <div className="pd-empty">当前风险等级无需升级。{reasons?.[0] && <p>{reasons[0]}</p>}</div>
  }

  const doEscalate = () => {
    if (done || pending) return
    setPending(true)
    api.escalate(sessionId, finalRisk || 'high', escalation.escalate_to || '客诉主管')
      .then(setDone)
      .catch(e => setDone({ ok: false, error: String(e) }))
      .finally(() => setPending(false))
  }

  return (
    <section className={`card escalation-card ${escalation.level === '紧急' ? 'critical' : 'high'}`}>
      <div className="card-title">升级路径 · {escalation.level}</div>
      <div className="esc-target">升级至：{escalation.escalate_to}</div>
      <div className="esc-sla">SLA：{escalation.sla}</div>
      {escalation.triggered_by?.length > 0 && (
        <div className="esc-triggers">触发：{escalation.triggered_by.join('、')}</div>
      )}
      {reasons?.[0] && <div className="esc-ai-reasons"><span className="ai-tag">AI</span> {reasons[0]}</div>}
      <div className="esc-actions">
        {escalation.immediate_actions.map((act, i) => (
          <div className="esc-action" key={i}>▸ {act}</div>
        ))}
      </div>
      {done?.ok ? (
        <div className="action-done">✓ 已升级至 {done.target} · {done.status}</div>
      ) : done ? (
        <div className="action-error">✗ 升级失败：{done.error}</div>
      ) : (
        <button className="esc-btn" disabled={pending} onClick={doEscalate}>
          {pending ? '提交中…' : '立即升级'}
        </button>
      )}
    </section>
  )
}

function CompliancePanel({ compliance }) {
  if (!compliance) return <div className="pd-empty">未触发不良反应合规流程。</div>
  const legal = compliance.legal
  const noTimer = legal.days_left == null
  const overdue = !noTimer && legal.days_left < 0
  const urgent = overdue || (!noTimer && legal.days_left <= 3)

  const exportPack = () => {
    const blob = new Blob([JSON.stringify(compliance.report_pack, null, 2)],
      { type: 'application/json' })
    const link = document.createElement('a')
    link.href = URL.createObjectURL(blob)
    link.download = `不良反应上报字段包_${Date.now()}.json`
    link.click()
    URL.revokeObjectURL(link.href)
  }

  return (
    <section className="card compliance-card">
      <div className="card-title">法规合规助手 <span className="tag-fusion">不良反应监测</span></div>
      <div className={`compliance-deadline ${urgent ? 'urgent' : ''}`}>
        <div className="cd-top">
          <span className="cd-level">{legal.level}档</span>
          <span className="cd-days">
            {noTimer ? '法定计时待确认'
              : overdue ? `已超期 ${-legal.days_left} 天 · 需立即补报`
              : `距法定报告时限还剩 ${legal.days_left} 天`}
          </span>
        </div>
        {!noTimer && (
          <div className="cd-bar">
            <div className="cd-bar-fill"
              style={{ width: `${Math.min(100, Math.max(0, legal.days_left / legal.deadline_days * 100))}%` }} />
          </div>
        )}
        <div className="cd-meta">法定 {legal.deadline_days} 日内报告 · 起算 {legal.started_at || '待确认'}</div>
        {legal.platform_transfer && (
          <div className="cd-meta">
            平台转交：第二十一条 7 日内转交经营者
            {legal.platform_transfer.days_left != null &&
              ` · 剩余 ${Math.max(0, legal.platform_transfer.days_left)} 天`}
          </div>
        )}
        <div className="cd-basis">{legal.basis}</div>
        {legal.countdown_note && <div className="cd-basis">{legal.countdown_note}</div>}
        {legal.disclaimer && <div className="cd-disclaimer">⚠ {legal.disclaimer}</div>}
      </div>
      <div className="compliance-fields">
        <div className="cf-head">第 24 条记录字段采集 <b>{compliance.collected_n}/{compliance.total_n}</b></div>
        {compliance.fields.map(f => (
          <div key={f.legal} className={`cf-row ${f.collected ? 'done' : 'miss'}`}>
            <span className="cf-legal">{f.legal}</span>
            <span className="cf-value">{f.collected ? f.value : '待采集'}</span>
          </div>
        ))}
      </div>
      <button className="compliance-export-btn" onClick={exportPack}>导出上报字段包（JSON）</button>
      {compliance.report_draft && (
        <button className="compliance-export-btn compliance-draft-btn"
          onClick={() => {
            navigator.clipboard?.writeText(compliance.report_draft)
            toast('报告草稿已复制到剪贴板')
          }}>复制报告草稿（文本）</button>
      )}
      <div className="cd-cite">{legal.cite}</div>
    </section>
  )
}

function PromisePanel({ sessionId, promises }) {
  const [closed, setClosed] = useState(new Set())
  const [globalOpen, setGlobalOpen] = useState(null)
  const [pendingId, setPendingId] = useState(null)

  useEffect(() => {
    setClosed(new Set())
    api.commitments('open').then(d => setGlobalOpen(d.total_open)).catch(() => {})
  }, [sessionId])

  if (!promises?.total) {
    return (
      <div className="pd-empty">
        本会话无进行中的服务承诺。
        <p>全局未关闭承诺：{globalOpen ?? '—'} 条</p>
      </div>
    )
  }

  const close = (p) => {
    if (!p.id || pendingId) return
    setPendingId(p.id)
    api.closeCommitment(p.id)
      .then(() => {
        setClosed(s => new Set(s).add(p.id))
        setGlobalOpen(n => (typeof n === 'number' ? Math.max(0, n - 1) : n))
        toast('承诺已关闭（全局台账同步）')
      })
      .catch(() => {})
      .finally(() => setPendingId(null))
  }

  return (
    <section className="card promise-card">
      <div className="card-title">
        服务承诺台账
        <span className="tag-fusion">跨会话 · 未关闭 {globalOpen ?? '—'}</span>
      </div>
      {promises.items.map((p, i) => {
        const isClosed = closed.has(p.id) || p.status === '已关闭'
        const expired = !isClosed && String(p.status).startsWith('已到期')
        return (
          <div className={`promise-item ${expired ? 'expired' : ''}`} key={p.id || i}>
            <div className="pm-head">
              <span className="pm-seq">第 {p.seq} 条</span>
              <span className="pm-promise">「{p.promise}」</span>
              <span className={`pm-status ${isClosed ? 'closed' : expired ? 'expired' : 'pending'}`}>
                {isClosed ? '已关闭' : p.status.replace('（建议核查兑现情况）', '')}
              </span>
            </div>
            <div className="pm-snippet">…{truncate(p.snippet, 80)}…</div>
            <div className="pm-deadline">
              承诺时限：{p.deadline_at}
              {!isClosed && p.id && (
                <button className="pm-close" disabled={pendingId === p.id} onClick={() => close(p)}>
                  {pendingId === p.id ? '关闭中…' : '办结关闭'}
                </button>
              )}
            </div>
          </div>
        )
      })}
      <div className="pm-note">{promises.note}</div>
    </section>
  )
}

export default function ContextDrawer({
  open, tab, onClose, trajectory, replayAt, sessionId,
  prefill, coreIssue, sceneMinor, escalation, finalRisk, reasons, compliance, promises,
}) {
  const active = tab || 'trajectory'

  useEffect(() => {
    if (!open) return
    const onKey = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  return (
    <aside className={`panel-drawer ${open ? 'open' : ''}`} aria-hidden={!open}>
      <button className="pd-retract" onClick={onClose} title="收回" aria-label="收回抽屉">
        ›
      </button>
      <div className="pd-head">
        <span>{TITLES[active]}</span>
      </div>
      <div className="pd-body">
        {active === 'trajectory' && <TrajectoryPanel trajectory={trajectory} replayAt={replayAt} />}
        {active === 'ticket' && (
          <TicketPanel sessionId={sessionId} prefill={prefill}
            coreIssue={coreIssue} sceneMinor={sceneMinor} />
        )}
        {active === 'escalation' && (
          <EscalationPanel sessionId={sessionId} escalation={escalation}
            finalRisk={finalRisk} reasons={reasons} />
        )}
        {active === 'compliance' && <CompliancePanel compliance={compliance} />}
        {active === 'promises' && <PromisePanel sessionId={sessionId} promises={promises} />}
        {active === 'closing' && <ClosingPanel />}
      </div>
    </aside>
  )
}
