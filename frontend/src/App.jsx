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
  const [sessionsAt, setSessionsAt] = useState(0)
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
  const [toasts, setToasts] = useState([])
  const [sentVersion, setSentVersion] = useState(0)   // 发送后刷新队列/状态

  const notify = useCallback((text, type = 'error') => {
    const id = Date.now() + Math.random()
    setToasts(t => [...t, { id, text, type }])
    setTimeout(() => setToasts(t => t.filter(x => x.id !== id)), 4200)
  }, [])

  // 全局接口错误提示（api.js 通过 CustomEvent 冒泡，避免错误只进 console）
  useEffect(() => {
    const onToast = (e) => notify(e.detail?.text || '请求失败',
                                   e.detail?.type || 'error')
    window.addEventListener('tc-toast', onToast)
    return () => window.removeEventListener('tc-toast', onToast)
  }, [notify])

  useEffect(() => {
    api.sessions()
      .then(d => { setSessions(d); setSessionsAt(Date.now()) })
      .catch(() => notify('会话列表加载失败，请检查后端是否已启动'))
    api.health().then(setHealth).catch(() => {})
  }, [notify])

  // 顶栏模型徽标点击后在 qwen-plus / qwen-flash 间轮换，切完重新拉 health。
  // 这是路演时做 A/B 和成本对比的入口，不用重启、不用改 .env。
  const cycleMainModel = () => {
    const opts = (health && health.main_model_options) || ['qwen-plus', 'qwen-flash']
    const cur = (health && health.main_model) || opts[0]
    const next = opts[(opts.indexOf(cur) + 1) % opts.length]
    api.setMainModel(next)
      .then(() => api.health())
      .then(setHealth)
      .then(() => notify(`主档模型已切换：${next}`, 'success'))
      .catch(() => notify('模型切换失败'))
  }

  // 产品介绍：?intro=1 强制展示；?intro=0 关闭；首次访问自动展示一次
  useEffect(() => {
    const force = new URLSearchParams(window.location.search).get('intro')
    if (force === '1') { setShowIntro(true); return }
    if (force === '0') return
    if (!localStorage.getItem('tingchao_intro_seen')) {
      setShowIntro(true)
      localStorage.setItem('tingchao_intro_seen', '1')
    }
  }, [])

  // 请求代际号：防止快速切换会话/回放步进时旧响应覆盖新状态
  const reqGen = useRef(0)
  const fullTimer = useRef(null)

  const selectSession = useCallback(async (id) => {
    const gen = ++reqGen.current
    setCurrent(id)
    setAnalysis(null)
    setReplaySeq(null)
    setView('workbench') // 从看板跳转时自动切回工作台
    let msgs, traj, sug
    try {
      [msgs, traj, sug] = await Promise.all([
        api.messages(id), api.trajectory(id),
        api.suggestions(id).catch(() => null),
      ])
    } catch {
      notify('会话加载失败，请稍后重试')
      return
    }
    if (gen !== reqGen.current) return
    setMessages(msgs)
    setTrajectory(traj)
    setAnalyzing(true)
    // 本地层秒出（0 token）：情绪曲线/规则场景/风险/工单预填/合规卡立即可见
    api.analyzeFast(id)
      .then(d => { if (gen === reqGen.current) setAnalysis(d) })
      .catch(() => {})
    // 只有路由判定为云端增强的会话才调用 LLM；本地可发/需澄清不浪费云调用
    if (!sug || sug.route === 'cloud') {
      api.analyze(id)
        .then(d => { if (gen === reqGen.current) setAnalysis(d) })
        .catch(() => { if (gen === reqGen.current) notify('AI 精修分析失败（本地层结果仍可用）') })
        .finally(() => { if (gen === reqGen.current) setAnalyzing(false) })
    } else {
      setAnalyzing(false)
    }
  }, [notify])

  const runAnalyze = useCallback((uptoSeq) => {
    if (!current) return
    const gen = ++reqGen.current
    setAnalyzing(true)
    const proceed = (sug) => {
      const needCloud = !sug || sug.route === 'cloud'
      if (uptoSeq != null) {
        // 回放：本地层立即出（毫秒级），仅云端路由才防抖调用 LLM
        api.analyzeFast(current, uptoSeq)
          .then(d => { if (gen === reqGen.current) setAnalysis(d) })
          .catch(() => {})
        if (!needCloud) { setAnalyzing(false); return }
        clearTimeout(fullTimer.current)
        fullTimer.current = setTimeout(() => {
          api.analyze(current, uptoSeq)
            .then(d => { if (gen === reqGen.current) setAnalysis(d) })
            .catch(() => {})
            .finally(() => { if (gen === reqGen.current) setAnalyzing(false) })
        }, 500)
        return
      }
      if (!needCloud) { setAnalyzing(false); return }
      api.analyze(current, uptoSeq)
        .then(d => { if (gen === reqGen.current) setAnalysis(d) })
        .catch(() => notify('AI 分析失败，请稍后重试'))
        .finally(() => { if (gen === reqGen.current) setAnalyzing(false) })
    }
    api.suggestions(current, uptoSeq).then(proceed).catch(() => proceed(null))
  }, [current, notify])

  const visibleMessages = replaySeq == null ? messages : messages.filter(m => m.seq <= replaySeq)

  const refreshSessions = useCallback(() => {
    api.sessions()
      .then(d => { setSessions(d); setSessionsAt(Date.now()) })
      .catch(() => {})
    setSentVersion(v => v + 1)
  }, [])

  const exitReplay = useCallback(() => {
    if (current) selectSession(current)
  }, [current, selectSession])

  return (
    <div className="app">
      {showIntro && <IntroOverlay onClose={() => setShowIntro(false)} />}
      <div className="toast-stack">
        {toasts.map(t => <div key={t.id} className={`toast ${t.type}`}>{t.text}</div>)}
      </div>
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">✦</span>
          <span className="brand-text">
            <span className="brand-title">听潮</span>
            <span className="brand-sub">数据共情者 · 智能客服工作台 · L'Oréal Beauty Tech Hackathon</span>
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
            <button
              className={`mode-badge clickable ${health.llm_mock ? 'mock' : 'live'}`}
              onClick={cycleMainModel}
              title="点击切换主档模型（qwen-plus / qwen-flash），用于 A/B 与成本对比">
              {health.llm_mock ? '演示模式（本地规则层）'
                                : `Qwen 已接入 · ${health.main_model || 'qwen-flash'}`}
              {!health.llm_mock && <span className="badge-swap">⇄</span>}
            </button>
          )}
          <button className="intro-trigger" onClick={() => setShowIntro(true)}>✦ 产品介绍</button>
          <span className="shop-name">测试美妆旗舰店</span>
        </div>
      </header>

      {view === 'dashboard' ? (
        <Dashboard onJumpToSession={selectSession} />
      ) : (
        <div className="columns">
          <SessionList sessions={sessions} sessionsAt={sessionsAt}
                       current={current} onSelect={selectSession} />
          {botView ? (
            <BotHandoffView sessionId={botView} onClose={() => setBotView(null)} />
          ) : <ChatWindow
            key={`chat-${current || 'empty'}`}
            messages={visibleMessages}
            allCount={messages.length}
            replaySeq={replaySeq}
            setReplaySeq={setReplaySeq}
            onAnalyzeUpto={runAnalyze}
            session={sessions.find(s => s.session_id === current)}
            analysis={analysis}
            onLearned={() => setLearnVersion(v => v + 1)}
            onSent={refreshSessions}
          />}
          <PluginPanel
            key={`plugin-${current || 'empty'}`}
            trajectory={trajectory} analysis={analysis} analyzing={analyzing}
            learnVersion={learnVersion} onOpenBot={setBotView}
            session={sessions.find(s => s.session_id === current)}
            replaySeq={replaySeq} onExitReplay={exitReplay}
            sentVersion={sentVersion} />
        </div>
      )}
    </div>
  )
}
