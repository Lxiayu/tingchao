import React, { useEffect, useState, useCallback } from 'react'
import SessionList from './components/SessionList.jsx'
import ChatWindow from './components/ChatWindow.jsx'
import PluginPanel from './components/PluginPanel.jsx'
import Dashboard from './components/Dashboard.jsx'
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
  const [health, setHealth] = useState(null)

  useEffect(() => {
    api.sessions().then(setSessions).catch(console.error)
    api.health().then(setHealth).catch(() => {})
  }, [])

  const selectSession = useCallback(async (id) => {
    setCurrent(id)
    setAnalysis(null)
    setReplaySeq(null)
    setView('workbench') // 从看板跳转时自动切回工作台
    const [msgs, traj] = await Promise.all([api.messages(id), api.trajectory(id)])
    setMessages(msgs)
    setTrajectory(traj)
    setAnalyzing(true)
    api.analyze(id).then(setAnalysis).catch(console.error).finally(() => setAnalyzing(false))
  }, [])

  const runAnalyze = useCallback((uptoSeq) => {
    if (!current) return
    setAnalyzing(true)
    api.analyze(current, uptoSeq).then(setAnalysis).catch(console.error).finally(() => setAnalyzing(false))
  }, [current])

  const visibleMessages = replaySeq == null ? messages : messages.filter(m => m.seq <= replaySeq)

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">🪞 数据共情者 · 智能客服工作台</div>
        <div className="topbar-right">
          {/* 视图切换 */}
          <div className="view-tabs">
            <button className={`view-tab ${view === 'workbench' ? 'active' : ''}`}
                    onClick={() => setView('workbench')}>💬 工作台</button>
            <button className={`view-tab ${view === 'dashboard' ? 'active' : ''}`}
                    onClick={() => setView('dashboard')}>📊 预警看板</button>
          </div>
          {health && (
            <span className={`mode-badge ${health.llm_mock ? 'mock' : 'live'}`}>
              {health.llm_mock ? 'Mock 模式' : 'Qwen 已接入'}
            </span>
          )}
          <span className="shop-name">测试美妆旗舰店</span>
        </div>
      </header>

      {view === 'dashboard' ? (
        <Dashboard onJumpToSession={selectSession} />
      ) : (
        <div className="columns">
          <SessionList sessions={sessions} current={current} onSelect={selectSession} />
          <ChatWindow
            key={current || 'empty'}
            messages={visibleMessages}
            allCount={messages.length}
            replaySeq={replaySeq}
            setReplaySeq={setReplaySeq}
            onAnalyzeUpto={runAnalyze}
            session={sessions.find(s => s.session_id === current)}
            analysis={analysis}
          />
          {/* key 随会话/分析状态重置，避免"已提交"状态跨会话残留 */}
          <PluginPanel
            key={`${current || 'empty'}-${analysis ? 'a' : 'l'}`}
            trajectory={trajectory} analysis={analysis} analyzing={analyzing} />
        </div>
      )}
    </div>
  )
}
