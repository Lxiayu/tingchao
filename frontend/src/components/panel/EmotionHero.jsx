import React from 'react'
import { EMOTION_META, RISK_META, RISK_TEXT } from '../../api.js'
import { PLATFORM_LABEL, fmtSla } from './utils.js'

function Sparkline({ data, forecast }) {
  if (!data || data.length < 2) return null
  const w = 460, h = 44
  const all = forecast?.length ? [...data, ...forecast] : data
  const n = Math.max(all.length - 1, 1)
  const px = (i) => (i / n) * (w - 12) + 6
  const py = (v) => h - 6 - Math.max(0, Math.min(1, v)) * (h - 12)
  const pts = data.map((v, i) => `${px(i)},${py(v)}`)
  const fpts = forecast?.length
    ? [`${px(data.length - 1)},${py(data[data.length - 1])}`,
       ...forecast.map((v, i) => `${px(data.length + i)},${py(v)}`)]
    : null
  const last = data[data.length - 1]
  const color = last < 0.35 ? '#f5222d' : last < 0.55 ? '#fa8c16' : '#52c41a'
  return (
    <svg className="eh-spark" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
      {[0.25, 0.5, 0.75].map((r) => (
        <line key={r} x1="6" x2={w - 6} y1={py(r)} y2={py(r)}
          stroke="#f1e9ef" strokeWidth="1" strokeDasharray="2 4" />
      ))}
      <polyline points={pts.join(' ')} fill="none" stroke={color}
        strokeWidth="2.4" strokeLinejoin="round" strokeLinecap="round" />
      {fpts && (
        <polyline points={fpts.join(' ')} fill="none" stroke="#c9b8c5"
          strokeWidth="2" strokeDasharray="4 3" />
      )}
      {data.map((v, i) => <circle key={i} cx={px(i)} cy={py(v)} r="2.4" fill={color} />)}
      {forecast?.map((v, i) => (
        <circle key={`f${i}`} cx={px(data.length + i)} cy={py(v)} r="1.9" fill="#c9b8c5" />
      ))}
    </svg>
  )
}

export default function EmotionHero({ analysis, trajectory, session, replaySeq, onExitReplay, analyzing }) {
  const a = analysis?.analysis
  const sec = analysis?.risk?.final != null
    ? RISK_TEXT[analysis.risk.final] : (trajectory?.risk_level ?? 0)
  const risk = RISK_META[sec] || RISK_META[0]
  const emo = a?.emotion ? (EMOTION_META[a.emotion] || EMOTION_META['中性']) : null
  const scene = a?.scene || trajectory?.session
  const platform = session?.platform
  const remaining = session?.remaining_sec
  const responded = session?.reply_status === 'responded'
  const curve = a?.emotion_curve || []
  const forecast = analysis?.forecast?.forecast

  return (
    <section className="emotion-hero" style={{ borderTopColor: risk.color }}>
      <div className="eh-head">
        <div className="eh-emoji">{emo?.icon || '💬'}</div>
        <div className="eh-main">
          <div className="eh-line">
            <span className="eh-name" style={{ color: emo?.color || 'var(--ink-2)' }}>
              {a?.emotion || (analyzing ? '分析中' : '等待分析')}
            </span>
            {a && <span className="eh-score">情绪分 {a.score ?? '—'}</span>}
            {a && (
              <span className={`eh-trend t-${a.trend || '平稳'}`}>
                {a.trend === '下降' ? '↓' : a.trend === '上升' ? '↑' : '→'} {a.trend || '平稳'}
              </span>
            )}
          </div>
          <div className="eh-sub">
            {scene?.major ? `${scene.major} / ${scene.minor}` : '场景识别中'}
            {a?.emotion_curve?.length > 1 && <span className="eh-sub-dot">逐句曲线 · 0 token</span>}
          </div>
          {/* 当前轮情绪：决策模型（Piccolo）单 token 读出，与上面的会话级
              情绪是两个问题——会话级看全程，当前轮只看买家最后一句。
              官方语料里多数会话末句已缓和，所以两者经常不同，这不是矛盾。 */}
          {a?.emotion_current && (
            <div className="eh-sub eh-current">
              当前轮 {a.emotion_current}
              {a.emotion_current_confidence != null &&
                <span className="eh-sub-dot">
                  决策模型 · {(a.emotion_current_confidence * 100).toFixed(0)}%
                </span>}
            </div>
          )}
        </div>
        <div className="eh-badges">
          <span className="eh-risk" style={{ background: risk.color }}>{risk.label}</span>
          <span className={`eh-platform ${platform || ''}`}>
            {PLATFORM_LABEL[platform] || platform || '—'}
            <b className={replaySeq == null && !responded && remaining != null && remaining <= 60 ? 'warn' : ''}>
              {replaySeq != null ? '回放中' : responded ? '已回复' : fmtSla(remaining)}
            </b>
          </span>
        </div>
      </div>

      {curve.length > 1
        ? <Sparkline data={curve} forecast={forecast} />
        : <div className="eh-curve-empty">{analyzing ? '情绪曲线生成中…' : '暂无足够买家消息绘制曲线'}</div>}

      <div className="eh-foot">
        <span>{analysis?.forecast?.risk ? `升级风险 ${analysis.forecast.risk.level} · ${analysis.forecast.risk.score}` : ''}</span>
        {replaySeq != null && (
          <button className="eh-replay" onClick={onExitReplay}>
            回放 {replaySeq} · 回到最新
          </button>
        )}
        {replaySeq == null && a?.summary && (
          <span className="eh-summary" title={a.summary}>{a.summary}</span>
        )}
      </div>
    </section>
  )
}
