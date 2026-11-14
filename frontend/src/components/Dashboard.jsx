import React, { useCallback, useEffect, useState } from 'react'
import { api, RISK_META } from '../api.js'
import WorkflowCanvas from './WorkflowCanvas.jsx'

const STATUS_META = {
  '待处理': { color: '#f5222d', bg: '#fff1f0' },
  '处理中': { color: '#fa8c16', bg: '#fff7e6' },
  '已解决': { color: '#52c41a', bg: '#f6ffed' },
  '已验证': { color: '#1890ff', bg: '#e6f4ff' },
}

const NEXT_STATUS = { '待处理': '处理中', '处理中': '已解决', '已解决': '已验证' }

function KpiCard({ label, value, sub, color }) {
  return (
    <div className="kpi-card" style={{ borderTopColor: color || '#1890ff' }}>
      <div className="kpi-value" style={{ color }}>{value}</div>
      <div className="kpi-label">{label}</div>
      {sub && <div className="kpi-sub">{sub}</div>}
    </div>
  )
}

function RiskBar({ label, count, total, color }) {
  const pct = total > 0 ? (count / total * 100) : 0
  return (
    <div className="risk-bar-row">
      <span className="rb-label">{label}</span>
      <div className="rb-track">
        <div className="rb-fill" style={{ width: `${pct}%`, background: color }} />
      </div>
      <span className="rb-count">{count}</span>
    </div>
  )
}

export default function Dashboard({ onJumpToSession }) {
  const [data, setData] = useState(null)
  const [commitments, setCommitments] = useState(null)
  const [loading, setLoading] = useState(true)
  const [tab, setTab] = useState('overview')   // overview | workflow

  const reload = useCallback(() => {
    api.dashboard().then(setData).catch(console.error)
    api.commitments('open').then(setCommitments).catch(() => setCommitments({ items: [], total_open: 0 }))
  }, [])

  useEffect(() => {
    reload()
    setLoading(false)
  }, [reload])

  const advance = (ev) => {
    const next = NEXT_STATUS[ev.status]
    if (!next) return
    api.setRiskStatus(ev.session_id, next).then(reload).catch(console.error)
  }

  const closeCommitment = (id) => {
    api.closeCommitment(id).then(() => {
      api.commitments('open').then(setCommitments).catch(() => {})
    }).catch(console.error)
  }

  if (loading) return <div className="dashboard loading">加载看板数据…</div>
  if (!data) return <div className="dashboard loading">数据加载失败</div>

  if (tab === 'workflow') {
    return (
      <div className="dashboard dashboard-workflow">
        <div className="dash-header">
          <h2>🧩 处置流程编排</h2>
          <span className="dash-subtitle">拖拽配置客服处置工作流 · 保存后按流程执行</span>
          <div className="dash-tabs">
            <button className={tab === 'overview' ? 'active' : ''} onClick={() => setTab('overview')}>📊 监控总览</button>
            <button className={tab === 'workflow' ? 'active' : ''} onClick={() => setTab('workflow')}>🧩 流程编排</button>
          </div>
        </div>
        <WorkflowCanvas />
      </div>
    )
  }

  const rd = data.risk_distribution
  const total = data.session_total

  return (
    <div className="dashboard">
      <div className="dash-header">
        <h2>📊 看板</h2>
        <span className="dash-subtitle">主管视角 · 实时监控 · 闭环跟踪</span>
        <div className="dash-tabs">
          <button className={tab === 'overview' ? 'active' : ''} onClick={() => setTab('overview')}>📊 监控总览</button>
          <button className={tab === 'workflow' ? 'active' : ''} onClick={() => setTab('workflow')}>🧩 流程编排</button>
        </div>
      </div>

      {/* KPI 指标卡片 */}
      <div className="kpi-row">
        <KpiCard label="总会话" value={total} color="#1890ff" />
        <KpiCard label="紧急/高危" value={rd.critical + rd.high}
                 sub={`紧急 ${rd.critical} · 高危 ${rd.high}`} color="#f5222d" />
        <KpiCard label="关注" value={rd.medium} color="#fa8c16" />
        <KpiCard label="未结工单" value={data.open_tickets} color="#722ed1" />
        <KpiCard label="情绪预警（风险≥45）" value={data.escalation_alert_count ?? 0}
                 sub={`升级风险提前预警 · Top ${(data.escalation_alerts?.[0]?.score) ?? '-'}`} color="#fa541c" />
        <KpiCard label="不良反应·合规" value={data.compliance_overview?.adverse_total ?? 0}
                 sub={`未完结 ${data.compliance_overview?.open ?? 0} · 严重档 ${data.compliance_overview?.levels?.['严重'] ?? 0} · 聚集档 ${data.compliance_overview?.levels?.['较大社会影响'] ?? 0}`}
                 color="#cf1322" />
        <KpiCard label="LLM 调用" value={data.llm_usage?.calls || 0}
                 sub={`${((data.llm_usage?.prompt_tokens || 0) + (data.llm_usage?.completion_tokens || 0)).toLocaleString()} tokens · 均延迟 ${data.llm_usage?.avg_latency_ms ?? 0}ms`}
                 color="#13c2c2" />
      </div>

      <div className="dash-grid">
        {/* 风险分布 */}
        <section className="dash-card">
          <h3>风险等级分布</h3>
          <RiskBar label="正常" count={rd.normal} total={total} color="#52c41a" />
          <RiskBar label="关注" count={rd.medium} total={total} color="#faad14" />
          <RiskBar label="高风险" count={rd.high} total={total} color="#fa541c" />
          <RiskBar label="紧急" count={rd.critical} total={total} color="#f5222d" />
          <div className="risk-summary-line">
            <span>高风险占比 <b>{total ? (((rd.high + rd.critical) / total) * 100).toFixed(1) : 0}%</b></span>
            <span>需关注以上 <b>{rd.medium + rd.high + rd.critical}</b> 个会话</span>
          </div>
        </section>

        {/* 场景情绪概览 */}
        <section className="dash-card">
          <h3>场景风险热力</h3>
          <div className="scene-heat">
            {data.emotion_by_scene.map(s => (
              <div className="scene-heat-row" key={s.scene}>
                <span className="sh-name">{s.scene}</span>
                <div className="sh-bar-track">
                  <div className="sh-bar-fill" style={{
                    width: `${Math.min(s.avg_risk / 3 * 100, 100)}%`,
                    background: s.avg_risk > 1.5 ? '#f5222d' : s.avg_risk > 0.8 ? '#fa8c16' : '#52c41a'
                  }} />
                </div>
                <span className="sh-count">{s.count}会话</span>
                {s.adverse > 0 && <span className="sh-adverse">⚠{s.adverse}</span>}
              </div>
            ))}
          </div>
        </section>

        {/* 合规时钟（不良反应法定报告倒计时） */}
        <section className="dash-card">
          <h3>⚖️ 合规时钟 <span className="dash-badge">{data.compliance_clock?.length ?? 0}</span></h3>
          <div className="clock-list">
            {(data.compliance_clock || []).slice(0, 6).map((c) => (
              <div className={`clock-row ${c.days_left != null && c.days_left <= 3 ? 'urgent' : ''}`} key={c.session_id}>
                <span className={`cd-level ${c.level === '严重' ? 'sev' : c.level === '较大社会影响' ? 'soc' : ''}`}>
                  {c.level}档
                </span>
                <span className="clock-id">{c.session_id}</span>
                <span className="clock-days">
                  {c.days_left == null ? '计时待确认' : `剩 ${c.days_left} 天`}
                </span>
                <span className="clock-status">{c.status}</span>
              </div>
            ))}
            {!data.compliance_clock?.length && <div className="waiting">暂无不良反应工单</div>}
          </div>
          <div className="clock-note">法定 30/15/3 日内报告（药监局 2022 年第 16 号公告第二十三条）</div>
        </section>

        {/* 情绪预警（升级风险提前预警） */}
        <section className="dash-card">
          <h3>⏰ 情绪预警 <span className="dash-badge">{data.escalation_alert_count ?? 0}</span></h3>
          <div className="alert-list">
            {(data.escalation_alerts || []).slice(0, 6).map((a) => (
              <div className="alert-row" key={a.session_id}>
                <span className="alert-score" style={{
                  background: a.score >= 70 ? '#f5222d' : a.score >= 45 ? '#fa8c16' : '#faad14',
                }}>{a.score}</span>
                <span className="alert-id">{a.session_id}</span>
                <span className="alert-scene">{a.scene}</span>
                <button className="et-jump" onClick={() => onJumpToSession(a.session_id)}>查看</button>
              </div>
            ))}
            {!data.escalation_alerts?.length && <div className="waiting">暂无预警</div>}
          </div>
          <div className="clock-note">升级风险分为 0-token 本地层估算（前 60% 对话即可预警，平均提前 1.2 轮）</div>
        </section>

        {/* 服务承诺台账（跨会话） */}
        <section className="dash-card">
          <h3>📌 服务承诺台账 <span className="dash-badge">{commitments?.total_open ?? 0}</span></h3>
          <div className="commitment-list">
            {(commitments?.items || []).map((c) => (
              <div
                className={`commitment-row ${String(c.status).startsWith('已到期') ? 'expired' : ''}`}
                key={c.id}
                title="点击查看该会话"
                onClick={() => onJumpToSession(c.session_id)}
              >
                <div className="cm-main">
                  <div className="cm-line1">
                    <span className="cm-promise">「{c.promise}」</span>
                    <span className="cm-snippet">{c.snippet}</span>
                  </div>
                  <div className="cm-meta">
                    {c.buyer_nick || '买家'} · {c.session_id}
                    {c.scene_minor ? ` · ${c.scene_minor}` : ''}
                    {' · '}承诺时限 {c.deadline_at || '待确认'}
                    {' · '}<span className="cm-go">点击查看会话 ›</span>
                  </div>
                </div>
                <div className="cm-right">
                  <span className={`cm-status ${String(c.status).startsWith('已到期') ? 'expired' : 'pending'}`}>
                    {String(c.status).replace('（建议核查兑现情况）', '')}
                  </span>
                  <button
                    className="cm-close"
                    onClick={(e) => { e.stopPropagation(); closeCommitment(c.id) }}
                  >关闭</button>
                </div>
              </div>
            ))}
            {!commitments?.items?.length && <div className="waiting">暂无未关闭承诺</div>}
          </div>
          <div className="clock-note">跨会话台账 · 办结即关闭；仅作服务自查，不作处罚依据</div>
        </section>

        {/* 工单积压 */}
        <section className="dash-card">
          <h3>工单积压统计</h3>
          <div className="ticket-stats">
            {data.ticket_backlog.map((t, i) => (
              <div className="ts-row" key={i}>
                <span className="ts-type">{t.ticket_type}</span>
                <span className={`ts-status ${t.status === '已完结' ? 'done' : 'open'}`}>{t.status}</span>
                <span className="ts-n">{t.n}</span>
              </div>
            ))}
          </div>
        </section>

        {/* 风险事件列表（核心） */}
        <section className="dash-card wide">
          <h3>风险事件跟踪 <span className="dash-badge">{data.risk_events.length}</span></h3>
          <div className="event-table">
            <div className="et-header">
              <span>等级</span><span>会话</span><span>买家</span><span>场景</span>
              <span>触发信号</span><span>工单</span><span>状态</span><span></span>
            </div>
            {data.risk_events.map(ev => {
              const rm = RISK_META[ev.risk_level]
              const sm = STATUS_META[ev.status] || STATUS_META['待处理']
              return (
                <div className="et-row" key={ev.session_id}>
                  <span className="et-level" style={{ background: rm.color }}>{rm.label}</span>
                  <span className="et-id">
                    {(data.bot_handoff_ids || []).includes(ev.session_id) && (
                      <span className="et-bot" title="该买家先与智能客服沟通过">🤖</span>
                    )}
                    {ev.session_id}
                  </span>
                  <span>{ev.buyer_nick}</span>
                  <span className="et-scene">{ev.scene}</span>
                  <span className="et-signals">{ev.risk_names.slice(0, 2).join('、')}</span>
                  <span>{ev.ticket_status || '无工单'}</span>
                  <span className="et-status" style={{ color: sm.color, background: sm.bg }}>{ev.status}</span>
                  <span className="et-actions">
                    {NEXT_STATUS[ev.status] && (
                      <button className="et-flow" onClick={() => advance(ev)}>
                        → {NEXT_STATUS[ev.status]}
                      </button>
                    )}
                    <button className="et-jump" onClick={() => onJumpToSession(ev.session_id)}>查看</button>
                  </span>
                </div>
              )
            })}
          </div>
        </section>
      </div>
    </div>
  )
}
