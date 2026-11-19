import React, { useEffect, useState } from 'react'
import { api } from '../api.js'
import EmotionHero from './panel/EmotionHero.jsx'
import ReplyWorkbench from './panel/ReplyWorkbench.jsx'
import ActionHints from './panel/ActionHints.jsx'
import PanelMore from './panel/PanelMore.jsx'
import ContextDrawer from './panel/ContextDrawer.jsx'
import BotHandoffButton from './panel/BotHandoffButton.jsx'

const DEFAULT_PANEL_W = 560
const MIN_PANEL_W = 500
const MAX_PANEL_W = 820

function initialPanelWidth() {
  const saved = parseInt(localStorage.getItem('panelWidth') || '', 10)
  const vw = typeof window !== 'undefined' ? window.innerWidth : 1440
  const auto = Math.min(600, Math.max(MIN_PANEL_W, Math.round(vw * 0.39)))
  if (saved) return Math.min(MAX_PANEL_W, Math.max(MIN_PANEL_W, saved))
  return auto
}

function PanelResizer({ onChange }) {
  const [dragging, setDragging] = useState(false)
  useEffect(() => {
    if (!dragging) return
    const onMove = (e) => {
      const w = Math.min(MAX_PANEL_W, Math.max(MIN_PANEL_W, window.innerWidth - e.clientX))
      onChange(w)
    }
    const onUp = () => setDragging(false)
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    document.body.classList.add('col-resizing')
    return () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
      document.body.classList.remove('col-resizing')
    }
  }, [dragging, onChange])
  return (
    <div className={`panel-resizer${dragging ? ' dragging' : ''}`}
         title="拖拽调整右栏宽度 · 双击恢复默认"
         onMouseDown={(e) => { e.preventDefault(); setDragging(true) }}
         onDoubleClick={() => onChange(DEFAULT_PANEL_W)} />
  )
}

const RAIL_ITEMS = [
  { key: 'trajectory', icon: '🧭', label: '轨迹' },
  { key: 'ticket', icon: '📝', label: '工单' },
  { key: 'escalation', icon: '🚨', label: '升级' },
  { key: 'compliance', icon: '⚖️', label: '合规' },
  { key: 'promises', icon: '📌', label: '承诺' },
  { key: 'closing', icon: '🎀', label: '结束语' },
]

function PanelRail({ active, onToggle, badges }) {
  return (
    <nav className="panel-rail" aria-label="深度信息">
      {RAIL_ITEMS.map(item => {
        const badge = badges[item.key]
        return (
          <button key={item.key}
            className={`rail-btn ${active === item.key ? 'on' : ''} ${badge?.urgent ? 'urgent' : ''}`}
            onClick={() => onToggle(item.key)}
            title={item.label}>
            <span className="rail-icon">{item.icon}</span>
            <span className="rail-label">{item.label}</span>
            {badge?.text != null && <span className="rail-badge">{badge.text}</span>}
            {badge?.dot && !badge?.text && <span className="rail-dot" />}
          </button>
        )
      })}
    </nav>
  )
}

export default function PluginPanel({
  trajectory, analysis, analyzing, learnVersion, onOpenBot,
  session, replaySeq, onExitReplay, sentVersion = 0,
}) {
  const [panelWidth, setPanelWidth] = useState(initialPanelWidth)
  const [suggestion, setSuggestion] = useState(null)
  const [drawer, setDrawer] = useState(null)

  useEffect(() => {
    localStorage.setItem('panelWidth', String(panelWidth))
  }, [panelWidth])

  const sessionId = trajectory?.session?.session_id

  useEffect(() => {
    setDrawer(null)
    setSuggestion(null)
  }, [sessionId])

  useEffect(() => {
    if (!sessionId) return
    let alive = true
    api.suggestions(sessionId, replaySeq ?? undefined)
      .then(d => { if (alive) setSuggestion(d) })
      .catch(() => { if (alive) setSuggestion(null) })
    return () => { alive = false }
  }, [sessionId, sentVersion, replaySeq])

  const panelStyle = { width: panelWidth, flexShrink: 0 }

  if (!trajectory) {
    return (
      <aside className="plugin-panel" style={panelStyle}>
        <PanelResizer onChange={setPanelWidth} />
        <div className="panel-header">共情助手</div>
        <div className="plugin-empty">选择会话后，这里显示情绪曲线、回复素材与待办。</div>
      </aside>
    )
  }

  const a = analysis?.analysis
  const prefill = analysis?.action_assist?.ticket_prefill
  const escalation = analysis?.action_assist?.escalation
  const compliance = analysis?.action_assist?.compliance
  const promises = analysis?.action_assist?.promises
  const finalRisk = analysis?.risk?.final
  const sceneMinor = a?.scene?.minor || trajectory?.session?.scene_minor || ''
  const coreIssue = a?.core_issue || ''
  const replayAt = suggestion?.target?.sent_at || null

  const complianceDays = compliance?.legal?.days_left
  const badges = {
    ticket: prefill ? { dot: true } : null,
    escalation: escalation && escalation.level !== '关注'
      ? { dot: true, urgent: escalation.level === '紧急' } : null,
    compliance: compliance
      ? { dot: true, urgent: complianceDays != null && complianceDays <= 3 } : null,
    promises: promises?.total > 0 ? { text: promises.total } : null,
  }

  const onToggleDrawer = (key) => setDrawer(d => (d === key ? null : key))

  return (
    <aside className="plugin-panel" style={panelStyle}>
      <PanelResizer onChange={setPanelWidth} />
      <div className="panel-header">
        <span>共情助手</span>
        {analyzing && <span className="analyzing">分析中…</span>}
      </div>

      <div className="plugin-body">
        <div className="plugin-scroll">
          <EmotionHero
            analysis={analysis} trajectory={trajectory} session={session}
            replaySeq={replaySeq} onExitReplay={onExitReplay} analyzing={analyzing} />

          <ReplyWorkbench
            suggestion={suggestion} analysis={analysis} analyzing={analyzing}
            sessionId={sessionId} replaySeq={replaySeq} />

          <ActionHints
            prefill={prefill} escalation={escalation}
            compliance={compliance} promises={promises}
            onOpen={onToggleDrawer} />

          <PanelMore
            trajectory={trajectory} analysis={analysis}
            sceneMinor={sceneMinor} learnVersion={learnVersion}
            replayAt={replayAt} />
        </div>

        <PanelRail active={drawer} onToggle={onToggleDrawer} badges={badges} />
      </div>

      <ContextDrawer
        open={drawer != null}
        tab={drawer}
        onClose={() => setDrawer(null)}
        trajectory={trajectory}
        replayAt={replayAt}
        sessionId={sessionId}
        prefill={prefill}
        coreIssue={coreIssue}
        sceneMinor={sceneMinor}
        escalation={escalation}
        finalRisk={finalRisk}
        reasons={a?.reasons}
        compliance={compliance}
        promises={promises} />

      <BotHandoffButton sessionId={sessionId} onOpenBot={onOpenBot} />
    </aside>
  )
}
