import React, { useEffect, useState, useCallback, useRef } from 'react'
import SessionList from './components/SessionList.jsx'
import ChatWindow from './components/ChatWindow.jsx'
import PluginPanel from './components/PluginPanel.jsx'
import Dashboard from './components/Dashboard.jsx'
import BotHandoffView from './components/BotHandoffView.jsx'
import IntroOverlay from './components/IntroOverlay.jsx'
import { api } from './api.js'

export default function App() {
  const [view, setView] = useState('workbench') // 'workbench' | 'dashboard'
  const [sessions, setSessions] = useState([])
  const [current, setCurrent] = useState(null)
  const [messages, setMessages] = useState([])
  const [trajectory, setTrajectory] = useState(null)
  const [analysis, setAnalysis] = useState(null)
  const [analyzing, setAnalyzing] = useState(false)
  const [replaySeq, setReplaySeq] = useState(null)
  const [learnVersion, setLearnVersion] = useState(0)   // 偏好规则更新信号
  const [botView, setBotView] = useState(null)           // 前置智能客服子页面（会话 ID）
  const [health, setHealth] = useState(null)
  const [showIntro, setShowIntro] = useState(false)

  useEffect(() => {
    api.sessions().then(setSessions).catch(console.error)
    api.health().then(setHealth).catch(() => {})
  }, [])

  // 录屏/演示：URL 带 ?intro=1 时展示产品开场（便于录制片头），默认不打扰
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get('intro') === '1') setShowIntro(true)
  }, [])

  // 请求代际号：防止快速切换会话/回放步进时旧响应覆盖新状态
  const reqGen = useRef(0)

  const selectSession = useCallback(async (id) => {
    const gen = ++reqGen.current
    setCurrent(id)
    setAnalysis(null)
    setReplaySeq(null)
    setView('workbench') // 从看板跳转时自动切回工作台
    const [msgs, traj] = await Promise.all([api.messages(id), api.trajectory(id)])
    if (gen !== reqGen.current) return
    setMessages(msgs)
    setTrajectory(traj)
    setAnalyzing(true)
    // 本地层秒出（0 token）：情绪曲线/规则场景/风险/工单预填/合规卡立即可见
    api.analyzeFast(id)
      .then(d => { if (gen === reqGen.current) setAnalysis(d) })
      .catch(console.error)
    // LLM 精修层：异步补齐共情回复与摘要
    api.analyze(id)
      .then(d => { if (gen === reqGen.current) setAnalysis(d) })
      .catch(console.error)
      .finally(() => { if (gen === reqGen.current) setAnalyzing(false) })
  }, [])

  const runAnalyze = useCallback((uptoSeq) => {
    if (!current) return
    const gen = ++reqGen.current
    setAnalyzing(true)
    if (uptoSeq != null) {
      api.analyzeFast(current, uptoSeq)
        .then(d => { if (gen === reqGen.current) setAnalysis(d) })
        .catch(console.error)
    }
    api.analyze(current, uptoSeq)
      .then(d => { if (gen === reqGen.current) setAnalysis(d) })
      .catch(console.error)
      .finally(() => { if (gen === reqGen.current) setAnalyzing(false) })
  }, [current])

  const visibleMessages = replaySeq == null ? messages : messages.filter(m => m.seq <= replaySeq)

  return (
    <div className="app">
      {showIntro && <IntroOverlay onClose={() => setShowIntro(false)} />}
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">✦</span>
          <span className="brand-text">
            <span className="brand-title">数据共情者</span>
            <span className="brand-sub">智能客服工作台 · L'Oréal Beauty Tech Hackathon</span>
          </span>
        </div>
        <div className="topbar-right">
          {/* 视图切换 */}
          <div className="view-tabs">
            <button className={`view-tab ${view === 'workbench' ? 'active' : ''}`}
                    onClick={() => setView('workbench')}>💬 工作台</button>
            <button className={`view-tab ${view === 'dashboard' ? 'active' : ''}`}
                    onClick={() => setView('dashboard')}>📊 看板</button>
          </div>
          {health && (
            <span className={`mode-badge ${health.llm_mock ? 'mock' : 'live'}`}>
              {health.llm_mock ? 'Mock 模式' : 'Qwen 已接入'}
            </span>
          )}
          <button className="intro-trigger" onClick={() => setShowIntro(true)}>✦ 产品介绍</button>
          <span className="shop-name">测试美妆旗舰店</span>
        </div>
      </header>

      {view === 'dashboard' ? (
        <Dashboard onJumpToSession={selectSession} />
      ) : (
        <div className="columns">
          <SessionList sessions={sessions} current={current} onSelect={selectSession} />
          {botView ? (
            <BotHandoffView sessionId={botView} onClose={() => setBotView(null)} />
          ) : <ChatWindow
            key={current || 'empty'}
            messages={visibleMessages}
            allCount={messages.length}
            replaySeq={replaySeq}
            setReplaySeq={setReplaySeq}
            onAnalyzeUpto={runAnalyze}
            session={sessions.find(s => s.session_id === current)}
            analysis={analysis}
            onLearned={() => setLearnVersion(v => v + 1)}
          />}
          {/* key 随会话/分析状态重置，避免"已提交"状态跨会话残留 */}
          <PluginPanel
            key={`${current || 'empty'}-${analysis ? 'a' : 'l'}`}
            trajectory={trajectory} analysis={analysis} analyzing={analyzing}
            learnVersion={learnVersion} onOpenBot={setBotView} />
        </div>
      )}
    </div>
  )
}
