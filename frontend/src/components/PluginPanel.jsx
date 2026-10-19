import React, { useEffect, useState } from 'react'
import { api, RISK_META, RISK_TEXT, EMOTION_META } from '../api.js'

function Sparkline({ data, forecast }) {
  if (!data || data.length < 2) return null
  const w = 180, h = 40
  const all = forecast?.length ? [...data, ...forecast] : data
  const n = Math.max(all.length - 1, 1)
  const px = (i) => (i / n) * (w - 8) + 4
  const py = (v) => h - 4 - Math.max(0, Math.min(1, v)) * (h - 8)
  const pts = data.map((v, i) => `${px(i)},${py(v)}`)
  const fpts = forecast?.length
    ? [`${px(data.length - 1)},${py(data[data.length - 1])}`,
       ...forecast.map((v, i) => `${px(data.length + i)},${py(v)}`)]
    : null
  const last = data[data.length - 1]
  const color = last < 0.35 ? '#f5222d' : last < 0.55 ? '#fa8c16' : '#52c41a'
  return (
    <svg width={w} height={h} className="sparkline">
      <polyline points={pts.join(' ')} fill="none" stroke={color} strokeWidth="2" />
      {fpts && (
        <polyline points={fpts.join(' ')} fill="none" stroke="#bfbfbf"
          strokeWidth="2" strokeDasharray="4 3" />
      )}
      {data.map((v, i) => <circle key={i} cx={px(i)} cy={py(v)} r="2.5" fill={color} />)}
      {forecast?.map((v, i) => (
        <circle key={`f${i}`} cx={px(data.length + i)} cy={py(v)} r="2" fill="#bfbfbf" />
      ))}
    </svg>
  )
}

export default function PluginPanel({ trajectory, analysis, analyzing, learnVersion, onOpenBot }) {
  const [ticketDone, setTicketDone] = useState(null)
  const [escDone, setEscDone] = useState(null)
  const [pending, setPending] = useState('')
  const [imageResult, setImageResult] = useState(null)
  const [imageBusy, setImageBusy] = useState(false)
  const [rehearsal, setRehearsal] = useState(null)
  const [rehearsalBusy, setRehearsalBusy] = useState(false)
  const [rules, setRules] = useState(null)
  const [botSummary, setBotSummary] = useState(null)

  // 前置智能客服记录摘要（存在时在插件区提示人工客服）
  const botSessionId = trajectory?.session?.session_id
  useEffect(() => {
    if (!botSessionId) return
    api.botSummary(botSessionId)
      .then(setBotSummary)
      .catch(() => setBotSummary({ exists: false }))
  }, [botSessionId])

  // 本店偏好规则（越改越懂你）：会话/学习信号变化时刷新
  // 注意：hook 必须在提前返回之前调用，否则 hooks 数量随渲染变化会导致 React 崩溃
  const sceneMinor = analysis?.analysis?.scene?.minor || ''
  const emotion = analysis?.analysis?.emotion || ''
  useEffect(() => {
    api.learningRules(sceneMinor, emotion)
      .then(setRules)
      .catch(() => setRules({ rules: [], stats: null }))
  }, [sceneMinor, emotion, learnVersion])

  if (!trajectory) {
    return (
      <aside className="plugin-panel">
        <div className="panel-header">🤖 AI 共情助手</div>
        <div className="plugin-empty">选择会话后，这里将展示买家全轨迹与 AI 分析</div>
      </aside>
    )
  }

  const ov = trajectory.buyer_overview
  const a = analysis?.analysis
  const emo = a?.emotion ? EMOTION_META[a.emotion] || EMOTION_META['中性'] : null
  const finalRisk = analysis?.risk?.final
  const riskRank = finalRisk != null ? RISK_TEXT[finalRisk] : trajectory.risk_level
  const riskMeta = RISK_META[riskRank]
  const sessionId = trajectory.session.session_id
  const prefill = analysis?.action_assist?.ticket_prefill
  const escalation = analysis?.action_assist?.escalation
  const compliance = analysis?.action_assist?.compliance
  const promises = analysis?.action_assist?.promises

  const useReply = (text) => window.dispatchEvent(new CustomEvent('use-reply', { detail: text }))

  const onPickImage = async (e) => {
    const file = e.target.files?.[0]
    if (!file) return
    setImageBusy(true)
    setImageResult(null)
    try {
      setImageResult(await api.analyzeImage(file))
    } catch (err) {
      setImageResult({ error: String(err) })
    } finally {
      setImageBusy(false)
      e.target.value = ''
    }
  }

  const runRehearsal = async () => {
    const candidates = (a?.replies || []).map(r => ({ style: r.style, text: r.text }))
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

  const submitTicket = () => {
    if (!prefill || ticketDone || pending) return
    setPending('ticket')
    api.submitTicket(sessionId, prefill)
      .then(setTicketDone)
      .catch((e) => setTicketDone({ ok: false, error: String(e) }))
      .finally(() => setPending(''))
  }

  const doEscalate = () => {
    if (escDone || pending) return
    setPending('esc')
    api.escalate(sessionId, finalRisk || 'high', escalation?.escalate_to || '客诉主管')
      .then(setEscDone)
      .catch((e) => setEscDone({ ok: false, error: String(e) }))
      .finally(() => setPending(''))
  }

  const exportPack = () => {
    const blob = new Blob([JSON.stringify(compliance.report_pack, null, 2)],
      { type: 'application/json' })
    const link = document.createElement('a')
    link.href = URL.createObjectURL(blob)
    link.download = `不良反应上报字段包_${sessionId}.json`
    link.click()
    URL.revokeObjectURL(link.href)
  }

  return (
    <aside className="plugin-panel">
      <div className="panel-header">
        <span>🤖 AI 共情助手</span>
        {analyzing && <span className="analyzing">分析中…</span>}
      </div>
      <div className="plugin-scroll">

        {/* 风险横幅 */}
        <div className="risk-banner" style={{ background: riskMeta.color }}>
          风险等级：{riskMeta.label}
          {a?.core_issue && <div className="core-issue">{a.core_issue}</div>}
        </div>

        {/* 情绪仪表盘 */}
        <section className="card">
          <div className="card-title">情绪仪表盘</div>
          {a ? (
            <>
              <div className="emotion-row">
                <span className="emotion-icon">{emo.icon}</span>
                <span className="emotion-name" style={{ color: emo.color }}>{a.emotion}</span>
                <span className="emotion-score">情绪分 {a.score}</span>
                <span className={`trend t-${a.trend}`}>
                  {a.trend === '下降' ? '↓' : a.trend === '上升' ? '↑' : '→'} {a.trend}
                </span>
              </div>
              <Sparkline data={a.emotion_curve} forecast={analysis?.forecast?.forecast} />
              {a.emotion_curve?.length > 1 && (
                <div className="zero-token-hint">逐句曲线由本地情感层生成 · 0 LLM token</div>
              )}

              {/* 情绪时光机：升级风险分解 + 外推 + 反事实（0 token 规则估算） */}
              {analysis?.forecast && (
                <div className="forecast-block">
                  <div className="fc-row">
                    <span className="fc-label">升级风险</span>
                    <span className={`fc-level fc-${analysis.forecast.risk.level}`}>
                      {analysis.forecast.risk.level} · {analysis.forecast.risk.score}
                    </span>
                    {analysis.forecast.forecast?.length > 0 && (
                      <span className="fc-next">
                        预测下 {analysis.forecast.forecast.length} 轮：{analysis.forecast.forecast.join(' → ')}
                      </span>
                    )}
                  </div>
                  {analysis.forecast.risk.factors?.length > 0 && (
                    <div className="fc-factors">
                      {analysis.forecast.risk.factors.slice(0, 4).map((f, i) => (
                        <span className="fc-factor" key={i} title={f.evidence}>
                          {f.name} <b>+{f.weight}</b>
                        </span>
                      ))}
                    </div>
                  )}
                  {analysis.forecast.counterfactual?.applicable && (
                    <div className="fc-cf">🔁 {analysis.forecast.counterfactual.note}</div>
                  )}
                  <div className="fc-note">{analysis.forecast.note}</div>
                </div>
              )}
              {a.scene && (
                <div className="scene-chip">
                  🏷️ {a.scene.major} / {a.scene.minor}
                  <span className="scene-meta">
                    {a.scene.method === 'llm' || a.scene.method === 'llm+rule'
                      ? `LLM 复判（${a.scene.method}）`
                      : `规则基线 · 置信 ${a.scene.confidence ?? '-'}`}
                  </span>
                </div>
              )}
              {a.summary && <div className="summary">📋 {a.summary}</div>}
            </>
          ) : <div className="waiting">等待 AI 分析…</div>}
        </section>

        {/* 买家全轨迹卡片 */}
        <section className="card">
          <div className="card-title">买家全轨迹 <span className="tag-fusion">多源融合</span></div>
          <div className="overview-grid">
            <div><b>{ov.session_count}</b><span>进线</span></div>
            <div><b>{ov.order_count}</b><span>订单</span></div>
            <div><b>¥{ov.total_paid}</b><span>累计消费</span></div>
            <div><b>{ov.open_tickets}</b><span>未结工单</span></div>
          </div>
          {trajectory.current_orders.map(o => (
            <div className="mini-item" key={o.order_id}>
              🛒 {o.product_name}
              <div className="mini-sub">¥{o.paid_amount} · {o.status} · {o.courier || '未发货'}</div>
            </div>
          ))}
          {trajectory.current_tickets.map(t => (
            <div className="mini-item" key={t.ticket_id}>
              📄 {t.ticket_type}工单 <span className={`ticket-status ${t.status === '已完结' ? 'done' : 'open'}`}>{t.status}</span>
              <div className="mini-sub">{t.ticket_id} · 处理人 {t.handler || '-'}</div>
            </div>
          ))}
        </section>

        {/* 服务时间线 */}
        <section className="card">
          <div className="card-title">服务轨迹时间线</div>
          <div className="timeline">
            {trajectory.timeline.map((e, i) => (
              <div className={`tl-item tl-${e.type}`} key={i}>
                <span className="tl-time">{(e.time || '').slice(5, 16)}</span>
                <span className="tl-label">{e.label}</span>
              </div>
            ))}
          </div>
        </section>

        {/* 风险信号 */}
        {(trajectory.risk_signals.length > 0 || a?.reasons?.length > 0) && (
          <section className="card">
            <div className="card-title">风险信号</div>
            {trajectory.risk_signals.map((r, i) => (
              <div className="risk-item" key={i}>
                <span className="risk-tag" style={{ background: RISK_META[r.level_rank].color }}>
                  {r.name}
                </span>
                <div className="risk-evidence">{r.evidence}</div>
              </div>
            ))}
            {a?.reasons?.map((r, i) => (
              <div className="risk-item llm" key={`l${i}`}>
                <span className="risk-tag ai">AI 判定</span>
                <div className="risk-evidence">{r}</div>
              </div>
            ))}
          </section>
        )}

        {/* 回复建议 */}
        <section className="card">
          <div className="card-title">
            ✨ 情绪自适应回复建议
            {a?.replies?.length > 0 && (
              <button className="rehearsal-btn" disabled={rehearsalBusy} onClick={runRehearsal}>
                {rehearsalBusy ? '预演中…' : '🎬 预演对比'}
              </button>
            )}
          </div>
          {a?.strategy && <div className="strategy">策略：{a.strategy}</div>}

          {/* SOP 处理步骤 */}
          {a?.sop_steps?.length > 0 && (
            <div className="sop-steps">
              <div className="sop-label">📋 标准处理流程</div>
              {a.sop_steps.map((step, i) => (
                <div className="sop-step" key={i}>
                  <span className="sop-num">{i + 1}</span>
                  <span className="sop-text">{step}</span>
                </div>
              ))}
            </div>
          )}

          {a?.replies?.length ? a.replies.map((r, i) => (
            <div className="reply-card" key={i}>
              <div className="reply-head">
                <span className="reply-style">{r.style}</span>
                {r.compliance?.checked && (
                  <span className={`compliance-badge ${r.compliance.rewritten ? 'rewritten' : 'ok'}`}>
                    {r.compliance.rewritten
                      ? `⚠ 已合规改写（${r.compliance.hits.join('、')}）`
                      : '✓ 合规校验通过'}
                  </span>
                )}
              </div>
              <div className="reply-text">{r.text}</div>
              {analysis?.local_layer?.rag_sources?.length > 0 && (
                <div className="reply-source">
                  依据：{analysis.local_layer.rag_sources[0].source.replace(/^\d+_/, '')}
                </div>
              )}
              <button className="reply-adopt-btn" onClick={() => useReply(r.text)}>采纳回复</button>
            </div>
          )) : (
            <div className="waiting">
              {analysis?.pending_llm
                ? '⚡ 本地层已就绪（0 token）· AI 精修回复生成中…'
                : '等待 AI 分析…'}
            </div>
          )}

          {/* 彩排结果：买家 persona 预演（反事实模拟，仅候选间相对比较） */}
          {rehearsal?.error && <div className="action-error">✗ 预演失败：{rehearsal.error}</div>}
          {rehearsal?.items?.length > 0 && (
            <div className="rehearsal-panel">
              <div className="rs-head">
                🎬 预演结果
                <span className="tag-fusion">买家反应模拟</span>
              </div>
              {rehearsal.items.map((it) => (
                <div className={`rs-item ${it.index === rehearsal.recommended_index ? 'best' : ''}`} key={it.index}>
                  <div className="rs-title">
                    {rehearsal.styles?.[it.index] || `第 ${it.index + 1} 版`}
                    {it.index === rehearsal.recommended_index && <span className="rs-badge">推荐</span>}
                  </div>
                  {it.samples > 0 ? (
                    <>
                      <div className="rs-metrics">
                        <span>预演情绪 <b>{it.emotion_after}</b></span>
                        <span>情绪分 <b>{it.emotion_score}</b></span>
                        <span className={it.escalation_prob >= 0.5 ? 'rs-warn' : 'rs-ok'}>
                          升级概率 <b>{Math.round((it.escalation_prob ?? 0) * 100)}%</b>
                        </span>
                      </div>
                      {it.concern && <div className="rs-concern">买家最在意：{it.concern}</div>}
                      {it.sample_replies?.[0] && (
                        <div className="rs-reply">买家可能的回应：「{it.sample_replies[0]}」</div>
                      )}
                    </>
                  ) : <div className="rs-none">无有效预演样本</div>}
                </div>
              ))}
              <div className="rs-reason">{rehearsal.recommendation_reason}</div>
              <div className="rs-note">{rehearsal.note}</div>
            </div>
          )}
        </section>

        {/* 建议操作 */}
        {a?.actions?.length > 0 && (
          <section className="card">
            <div className="card-title">⚡ 建议操作</div>
            <div className="action-list">
              {a.actions.map((act, i) => (
                <div className="action-item" key={i}>
                  <span className="action-icon">{act.tool === 'escalate_to_human' ? '🚨' : act.tool === 'refund' ? '💰' : act.tool === 'send_compensation' ? '🎁' : '📝'}</span>
                  <span className="action-label">{act.label}</span>
                </div>
              ))}
            </div>
          </section>
        )}

        {/* 工单预填（行动辅助核心） */}
        {analysis?.action_assist?.ticket_prefill && (
          <section className="card ticket-prefill-card">
            <div className="card-title">
              📝 工单预填
              <span className={`prefill-mode ${analysis.action_assist.ticket_prefill.mode}`}>
                {analysis.action_assist.ticket_prefill.mode === 'new' ? '新建' : '跟进'}
              </span>
            </div>
            {/* 混合层：AI 情况简述（复用已有 LLM 输出，0 额外 token） */}
            {a?.core_issue && (
              <div className="prefill-ai-brief">
                <span className="ai-tag">AI</span> {a.core_issue}
              </div>
            )}
            {analysis.action_assist.ticket_prefill.mode === 'follow_up' && (
              <div className="prefill-followup">
                已有工单 {analysis.action_assist.ticket_prefill.existing_ticket_id}（{analysis.action_assist.ticket_prefill.existing_status}）
              </div>
            )}
            <div className="prefill-grid">
              <div className="prefill-field"><label>工单类型</label><span>{analysis.action_assist.ticket_prefill.ticket_type}</span></div>
              <div className="prefill-field"><label>售后原因</label><span>{analysis.action_assist.ticket_prefill.reason}</span></div>
              {analysis.action_assist.ticket_prefill.product_name && (
                <div className="prefill-field"><label>商品</label><span>{analysis.action_assist.ticket_prefill.product_name}</span></div>
              )}
              {analysis.action_assist.ticket_prefill.order_id && (
                <div className="prefill-field"><label>关联订单</label><span>{analysis.action_assist.ticket_prefill.order_id}</span></div>
              )}
              {Object.entries(analysis.action_assist.ticket_prefill.detail || {}).map(([k, v]) => (
                <div className="prefill-field" key={k}><label>{k}</label><span>{v}</span></div>
              ))}
            </div>
            <div className="prefill-flags">
              {analysis.action_assist.ticket_prefill.urgent === 1 && <span className="flag urgent">加急</span>}
              {analysis.action_assist.ticket_prefill.abnormal === 1 && <span className="flag abnormal">异常标记</span>}
            </div>
            {ticketDone?.ok ? (
              <div className="action-done">
                ✓ 工单已创建 {ticketDone.ticket_id} · 状态：{ticketDone.status}（已同步风险看板）
              </div>
            ) : ticketDone ? (
              <div className="action-error">✗ 提交失败：{ticketDone.error}，请重试</div>
            ) : (
              <button className="prefill-submit-btn" disabled={!!pending} onClick={submitTicket}>
                {pending === 'ticket' ? '提交中…' : '确认提交工单'}
              </button>
            )}
          </section>
        )}

        {/* 风险升级路径 */}
        {analysis?.action_assist?.escalation && analysis.action_assist.escalation.level !== '关注' && (
          <section className={`card escalation-card ${analysis.action_assist.escalation.level === '紧急' ? 'critical' : 'high'}`}>
            <div className="card-title">🚨 升级路径 · {analysis.action_assist.escalation.level}</div>
            <div className="esc-target">升级至：{analysis.action_assist.escalation.escalate_to}</div>
            <div className="esc-sla">SLA：{analysis.action_assist.escalation.sla}</div>
            {analysis.action_assist.escalation.triggered_by?.length > 0 && (
              <div className="esc-triggers">
                触发：{analysis.action_assist.escalation.triggered_by.join('、')}
              </div>
            )}
            {/* 混合层：AI 判定依据（复用 LLM reasons，0 额外 token） */}
            {a?.reasons?.length > 0 && (
              <div className="esc-ai-reasons">
                <span className="ai-tag">AI</span> {a.reasons[0]}
              </div>
            )}
            <div className="esc-actions">
              {analysis.action_assist.escalation.immediate_actions.map((act, i) => (
                <div className="esc-action" key={i}>▸ {act}</div>
              ))}
            </div>
            {escDone?.ok ? (
              <div className="action-done">
                ✓ 已升级至 {escDone.target} · {escDone.status}（已同步风险看板）
              </div>
            ) : escDone ? (
              <div className="action-error">✗ 升级失败：{escDone.error}，请重试</div>
            ) : (
              <button className="esc-btn" disabled={!!pending} onClick={doEscalate}>
                {pending === 'esc' ? '提交中…' : '立即升级'}
              </button>
            )}
          </section>
        )}

        {/* 前置智能客服提示（机器人接待过 → 提醒人工 + 入口） */}
        {botSummary?.exists && (
          <section className="card bot-hint-card">
            <div className="card-title">
              🤖 前置智能客服
              <span className="tag-fusion">已交接</span>
            </div>
            <div className="bh-summary">
              该买家先与智能客服沟通了 <b>{botSummary.summary.turns}</b> 轮后转人工
              {botSummary.summary.handoff_reason && <>（{botSummary.summary.handoff_reason}）</>}
            </div>
            <div className="bh-summary-meta">
              交接时情绪 <b>{botSummary.summary.emotion}</b> · 升级风险{' '}
              <b>{botSummary.summary.risk_level} {botSummary.summary.risk_score}</b> · 场景{' '}
              {botSummary.summary.scene?.major}/{botSummary.summary.scene?.minor}
            </div>
            <button className="bh-open-btn" onClick={() => onOpenBot?.(botSessionId)}>
              查看前置记录与交接简报 →
            </button>
            {botSummary.summary.source === 'demo' && <div className="bh-demo-tag">演示数据</div>}
          </section>
        )}

        {/* 法规合规助手（不良反应 → 法定报告义务）：置于工作流末端，
            客服先处理顾客问题，合规留痕作为处理闭环的收尾环节 */}
        {compliance && (
          <section className="card compliance-card">
            <div className="card-title">
              ⚖️ 法规合规助手
              <span className="tag-fusion">不良反应监测</span>
            </div>
            {(() => {
              const legal = compliance.legal
              const noTimer = legal.days_left == null
              const overdue = !noTimer && legal.days_left < 0
              const urgent = overdue || (!noTimer && legal.days_left <= 3)
              return (
                <>
                  <div className={`compliance-deadline ${urgent ? 'urgent' : ''}`}>
                    <div className="cd-top">
                      <span className="cd-level">{legal.level}档</span>
                      <span className="cd-days">
                        {noTimer
                          ? '法定计时待确认'
                          : overdue
                            ? `已超期 ${-legal.days_left} 天 · 需立即补报`
                            : `距法定报告时限还剩 ${legal.days_left} 天`}
                      </span>
                    </div>
                    {!noTimer && (
                      <div className="cd-bar">
                        <div className="cd-bar-fill"
                          style={{ width: `${Math.min(100, Math.max(0, legal.days_left / legal.deadline_days * 100))}%` }} />
                      </div>
                    )}
                    <div className="cd-meta">
                      法定 {legal.deadline_days} 日内报告 · 起算 {legal.started_at || '待确认'}
                    </div>
                    <div className="cd-basis">{legal.basis}</div>
                    {legal.countdown_note && (
                      <div className="cd-basis">{legal.countdown_note}</div>
                    )}
                    {legal.disclaimer && (
                      <div className="cd-disclaimer">⚠ {legal.disclaimer}</div>
                    )}
                  </div>
                  <div className="compliance-fields">
                    <div className="cf-head">
                      第 24 条记录字段采集
                      <b> {compliance.collected_n}/{compliance.total_n}</b>
                    </div>
                    {compliance.fields.map(f => (
                      <div key={f.legal} className={`cf-row ${f.collected ? 'done' : 'miss'}`}>
                        <span className="cf-legal">{f.legal}</span>
                        <span className="cf-value">{f.collected ? f.value : '待采集'}</span>
                      </div>
                    ))}
                  </div>
                  <button className="compliance-export-btn" onClick={exportPack}>
                    导出上报字段包（JSON）
                  </button>
                  <div className="cd-cite">{legal.cite}</div>
                </>
              )
            })()}
          </section>
        )}

        {/* 服务承诺台账（自查） */}
        {promises?.total > 0 && (
          <section className="card promise-card">
            <div className="card-title">
              📌 服务承诺台账
              <span className="tag-fusion">自查</span>
            </div>
            {promises.items.map((p, i) => (
              <div className={`promise-item ${p.status.startsWith('已到期') ? 'expired' : ''}`} key={i}>
                <div className="pm-head">
                  <span className="pm-seq">第 {p.seq} 条</span>
                  <span className="pm-promise">「{p.promise}」</span>
                  <span className={`pm-status ${p.status.startsWith('已到期') ? 'expired' : 'pending'}`}>
                    {p.status}
                  </span>
                </div>
                <div className="pm-snippet">…{p.snippet}…</div>
                <div className="pm-deadline">承诺时限：{p.deadline_at}</div>
              </div>
            ))}
            <div className="pm-note">{promises.note}</div>
          </section>
        )}

        {/* 图片证据解析（多模态 · Qwen-VL） */}
        <section className="card vision-card">
          <div className="card-title">
            📷 图片证据解析
            <span className="tag-fusion">Qwen-VL 多模态</span>
          </div>
          <input type="file" accept="image/*" className="vision-input" onChange={onPickImage} />
          {imageBusy && <div className="waiting">解析中…</div>}
          {imageResult && !imageResult.error && (
            <div className="vision-result">
              <div className="vr-grid">
                <div><label>证据类型</label><span>{imageResult.category}</span></div>
                <div><label>证据质量</label>
                  <span className={imageResult.evidence_quality === '疑似合成或修图' ? 'vr-warn' : ''}>
                    {imageResult.evidence_quality}
                  </span>
                </div>
              </div>
              <div className="vr-desc">{imageResult.description}</div>
              {imageResult.risk_hint && <div className="vr-risk">⚠ 风险提示：{imageResult.risk_hint}</div>}
              {imageResult.suggested_action && <div className="vr-action">▸ {imageResult.suggested_action}</div>}
            </div>
          )}
          {imageResult?.error && <div className="action-error">✗ {imageResult.error}</div>}
        </section>

        {/* 越改越懂你：本店偏好规则 */}
        <section className="card learning-card">
          <div className="card-title">
            🧠 越改越懂我
            <span className="tag-fusion">本店偏好规则</span>
          </div>
          {rules?.rules?.length ? (
            <>
              {rules.rules.map((r, i) => (
                <div className="lr-item" key={i}>
                  <span className="lr-tag">{r.scene_minor}·{r.emotion}</span>
                  <span className="lr-text">{r.rule_text}</span>
                </div>
              ))}
              {rules.stats && (
                <div className="lr-stats">
                  已发送 {rules.stats.edit_total} 次 · 编辑率 {Math.round((rules.stats.edit_rate || 0) * 100)}%
                  · 沉淀规则 {rules.stats.rule_count} 条
                </div>
              )}
              <div className="lr-note">
                规则来自客服对 AI 建议的真实编辑（PRELUDE/CIPHER 路线，免微调），
                仅用于本店话术适配，不画像消费者。
              </div>
            </>
          ) : (
            <div className="waiting">还没有沉淀规则——在输入框修改 AI 建议后发送，这里会长出本店偏好。</div>
          )}
        </section>

        {/* RAG 知识来源 */}
        {analysis?.local_layer?.rag_sources?.length > 0 && (
          <section className="card rag-card">
            <div className="card-title">📚 知识参考 <span className="tag-fusion">RAG 检索 · 0 LLM token</span></div>
            <div className="rag-sources">
              {analysis.local_layer.rag_sources.map((s, i) => (
                <span className="rag-chip" key={i}>{s.source.replace(/^\d+_/, '')} ({(s.score * 100).toFixed(0)}%)</span>
              ))}
            </div>
          </section>
        )}
      </div>
    </aside>
  )
}
