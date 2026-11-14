import React, { useEffect, useState } from 'react'
import { api, RISK_META } from '../../api.js'
import { toast, truncate } from './utils.js'

export default function PanelMore({ trajectory, analysis, sceneMinor, learnVersion, replayAt }) {
  const [rules, setRules] = useState(null)
  const [memoryCases, setMemoryCases] = useState(null)
  const [memoryStats, setMemoryStats] = useState(null)
  const [memoryBusy, setMemoryBusy] = useState(false)
  const [imageResult, setImageResult] = useState(null)
  const [imageBusy, setImageBusy] = useState(false)

  const a = analysis?.analysis
  const emotion = a?.emotion || ''

  useEffect(() => {
    api.learningRules(sceneMinor, emotion).then(setRules)
      .catch(() => setRules({ rules: [], stats: null }))
  }, [sceneMinor, emotion, learnVersion])

  useEffect(() => {
    api.memoryCases(sceneMinor).then(setMemoryCases).catch(() => setMemoryCases({ cases: [] }))
    api.memoryStats().then(setMemoryStats).catch(() => {})
  }, [sceneMinor])

  const consolidate = () => {
    if (memoryBusy) return
    setMemoryBusy(true)
    api.memoryConsolidate()
      .then(() => {
        api.memoryCases(sceneMinor).then(setMemoryCases).catch(() => {})
        api.memoryStats().then(setMemoryStats).catch(() => {})
        toast('复盘完成：重复案例已合并')
      })
      .catch(() => {})
      .finally(() => setMemoryBusy(false))
  }

  const pickImage = async (e) => {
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

  const timeline = (trajectory?.timeline || [])
    .filter(e => !replayAt || (e.time || '') <= replayAt)
  const riskSignals = trajectory?.risk_signals || []
  const riskReasons = a?.reasons || []
  const actions = a?.actions || []
  const ragSources = analysis?.local_layer?.rag_sources || []
  const ragCovered = analysis?.local_layer?.rag_covered
  const cases = memoryCases?.cases || []
  const ruleItems = rules?.rules || []

  const counts = [
    riskSignals.length + riskReasons.length > 0
      ? `风险 ${riskSignals.length + riskReasons.length}` : '',
    actions.length > 0 ? `建议 ${actions.length}` : '',
    ragSources.length + cases.length > 0
      ? `知识 ${ragSources.length + cases.length}` : '',
  ].filter(Boolean)

  return (
    <details className="panel-more">
      <summary>
        <span>更多</span>
        <span className="pm-hint">轨迹 / 风险 / 证据 / 知识</span>
        <span className="pm-counts">{counts.join(' · ')}</span>
      </summary>
      <div className="pm-body">

        <section className="pm-section">
          <h4>服务轨迹时间线{replayAt ? '（截至回放点）' : ''}</h4>
          {timeline.length > 0 ? (
            <div className="timeline">
              {timeline.map((e, i) => (
                <div className={`tl-item tl-${e.type}`} key={i}>
                  <span className="tl-time">{(e.time || '').slice(5, 16)}</span>
                  <span className="tl-label">{e.label}</span>
                </div>
              ))}
            </div>
          ) : <div className="rw-waiting">暂无轨迹事件</div>}
        </section>

        {(riskSignals.length > 0 || riskReasons.length > 0) && (
          <section className="pm-section">
            <h4>风险信号</h4>
            {riskSignals.map((r, i) => (
              <div className="risk-item" key={i}>
                <span className="risk-tag" style={{ background: RISK_META[r.level_rank]?.color || '#faad14' }}>
                  {r.name}
                </span>
                <div className="risk-evidence">{r.evidence}</div>
              </div>
            ))}
            {riskReasons.map((r, i) => (
              <div className="risk-item llm" key={`l${i}`}>
                <span className="risk-tag ai">AI 判定</span>
                <div className="risk-evidence">{r}</div>
              </div>
            ))}
          </section>
        )}

        {actions.length > 0 && (
          <section className="pm-section">
            <h4>建议操作</h4>
            <div className="action-list">
              {actions.map((act, i) => (
                <div className="action-item" key={i}>
                  <span className="action-icon">
                    {act.tool === 'escalate_to_human' ? '🚨'
                      : act.tool === 'refund' ? '💰'
                      : act.tool === 'send_compensation' ? '🎁' : '📝'}
                  </span>
                  <span className="action-label">{act.label}</span>
                </div>
              ))}
            </div>
          </section>
        )}

        <section className="pm-section">
          <h4>图片证据解析 <span className="pm-tag">Qwen-VL</span></h4>
          <input type="file" accept="image/*" className="vision-input" onChange={pickImage} />
          {imageBusy && <div className="rw-waiting">解析中…</div>}
          {imageResult && !imageResult.error && (
            <div className="vision-result compact">
              <div className="vr-grid">
                <div><label>类型</label><span>{imageResult.category}</span></div>
                <div><label>质量</label>
                  <span className={imageResult.evidence_quality === '疑似合成或修图' ? 'vr-warn' : ''}>
                    {imageResult.evidence_quality}
                  </span>
                </div>
              </div>
              <div className="vr-desc">{truncate(imageResult.description, 120)}</div>
              {imageResult.risk_hint && <div className="vr-risk">⚠ {imageResult.risk_hint}</div>}
              {imageResult.suggested_action && <div className="vr-action">▸ {imageResult.suggested_action}</div>}
            </div>
          )}
          {imageResult?.error && <div className="action-error">解析失败：{imageResult.error}</div>}
        </section>

        <section className="pm-section">
          <h4>越改越懂我 <span className="pm-tag">本店偏好规则</span></h4>
          {ruleItems.length > 0 ? (
            <>
              {ruleItems.map((r, i) => (
                <div className="lr-item" key={i}>
                  <span className="lr-tag">{r.scene_minor}·{r.emotion}</span>
                  <span className="lr-text">{r.rule_text}</span>
                </div>
              ))}
              {rules?.stats && (
                <div className="lr-stats">
                  已发送 {rules.stats.edit_total} 次 · 编辑率 {Math.round((rules.stats.edit_rate || 0) * 100)}%
                  · 规则 {rules.stats.rule_count} 条
                </div>
              )}
            </>
          ) : (
            <div className="rw-waiting">在输入框修改 AI 建议后发送，这里会沉淀本店偏好。</div>
          )}
        </section>

        <section className="pm-section">
          <h4>知识参考与案例</h4>
          {ragSources.length > 0 && (
            <div className="rag-sources">
              {ragSources.map((s, i) => (
                <span className="rag-chip" key={i}>
                  {s.source.replace(/^\d+_/, '')} ({(s.score * 100).toFixed(0)}%)
                </span>
              ))}
            </div>
          )}
          {ragCovered === false && (
            <div className="rag-uncovered">本次知识库未覆盖该场景，回复已按“不给具体政策数字”约束。</div>
          )}
          {cases.length > 0 ? (
            cases.slice(0, 3).map(c => (
              <div className="mc-item" key={c.id}>
                <div className="mc-head">
                  <span className="mc-tag">{c.scene_minor}·{c.emotion}</span>
                  <span className="mc-hits">命中 {c.hits}</span>
                </div>
                <div className="mc-issue">诉求：{truncate(c.core_issue, 60)}</div>
                <div className="mc-resolution">处置：{truncate(c.resolution, 80)}</div>
              </div>
            ))
          ) : (
            <div className="rw-waiting">暂无已验证案例。</div>
          )}
          <div className="mc-foot">
            <span>共 {memoryStats?.total ?? 0} 条 · 已验证 {memoryStats?.verified ?? 0} 条</span>
            <button className="mc-consolidate" onClick={consolidate} disabled={memoryBusy}>
              {memoryBusy ? '复盘中…' : '复盘合并'}
            </button>
          </div>
          <div className="mc-note">只存“场景 → 处置方案”，不存买家个人特征。</div>
        </section>

      </div>
    </details>
  )
}
