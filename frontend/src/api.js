const BASE = '/api'

function notifyError(text) {
  window.dispatchEvent(new CustomEvent('tc-toast', { detail: { type: 'error', text } }))
}

async function get(path) {
  let res
  try {
    res = await fetch(BASE + path)
  } catch (e) {
    notifyError(`网络不可达：${path}（请确认后端已启动）`)
    throw e
  }
  if (!res.ok) {
    notifyError(`接口异常：${path}（HTTP ${res.status}）`)
    throw new Error(`${res.status} ${path}`)
  }
  return res.json()
}

async function post(path, body) {
  let res
  try {
    res = await fetch(BASE + path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
  } catch (e) {
    notifyError(`网络不可达：${path}（请确认后端已启动）`)
    throw e
  }
  if (!res.ok) {
    notifyError(`接口异常：${path}（HTTP ${res.status}）`)
    throw new Error(`${res.status} ${path}`)
  }
  return res.json()
}

export const api = {
  health: () => get('/health'),
  setMainModel: (model) => post('/llm/main-model', { model }),
  sessions: () => get('/sessions'),
  closings: () => get('/closings'),
  queue: (filter = 'all', limit = 50) =>
    get(`/queue?filter=${encodeURIComponent(filter)}&limit=${limit}`),
  sentMessages: (id) => get(`/sessions/${id}/sent-messages`),
  suggestions: (id, uptoSeq) =>
    get(`/sessions/${id}/suggestions${uptoSeq ? `?upto_seq=${uptoSeq}` : ''}`),
  sendReply: (payload) => post('/actions/send-reply', payload),
  routingMetrics: () => get('/metrics/routing'),
  messages: (id) => get(`/sessions/${id}/messages`),
  trajectory: (id) => get(`/sessions/${id}/trajectory`),
  analyze: (id, uptoSeq) =>
    get(`/sessions/${id}/analyze${uptoSeq ? `?upto_seq=${uptoSeq}` : ''}`),
  analyzeFast: (id, uptoSeq) =>
    get(`/sessions/${id}/analyze/fast${uptoSeq ? `?upto_seq=${uptoSeq}` : ''}`),
  dashboard: () => get('/dashboard/detail'),
  submitTicket: (sessionId, prefill) =>
    post('/actions/ticket-submit', { session_id: sessionId, prefill }),
  escalate: (sessionId, level, target) =>
    post('/actions/escalate', { session_id: sessionId, level, target }),
  setRiskStatus: (sessionId, status) =>
    post('/actions/risk-status', { session_id: sessionId, status }),
  analyzeImage: (file) => {
    const fd = new FormData()
    fd.append('file', file)
    return fetch(`${BASE}/vision/analyze`, { method: 'POST', body: fd }).then((r) => {
      if (!r.ok) throw new Error(`${r.status} /vision/analyze`)
      return r.json()
    })
  },
  rehearse: (sessionId, candidates) =>
    post(`/sessions/${sessionId}/rehearsal`, { candidates }),
  recordEdit: (payload) => post('/actions/record-edit', payload),
  botMessage: (payload) => post('/bot/message', payload),
  botHandoff: (history) => post('/bot/handoff', { history }),
  botRecord: (id) => get(`/sessions/${id}/bot-handoff`),
  workflow: (id) => get(`/workflow${id ? `?id=${id}` : ''}`),
  workflowDefault: () => get('/workflow?default=1'),
  workflowList: () => get('/workflow/list'),
  saveWorkflow: (flow) => post('/workflow', flow),
  selectWorkflow: (payload) => post('/workflow/select', payload),
  deleteWorkflow: (payload) => post('/workflow/delete', payload),
  resetWorkflow: () => post('/workflow/reset', {}),
  evalWorkflow: (payload) => post('/workflow/evaluate', payload),
  aiGenerateFlow: (payload) => post('/workflow/ai-generate', payload),
  botSummary: (id) => get(`/sessions/${id}/bot-summary`),
  phrases: (q = '', category = '') =>
    get(`/phrases?q=${encodeURIComponent(q)}&category=${encodeURIComponent(category)}`),
  savePhrase: (payload) => post('/phrases', payload),
  deletePhrase: (id) => fetch(`/api/phrases/${encodeURIComponent(id)}`, { method: 'DELETE' }).then((r) => {
    if (!r.ok) throw new Error(`${r.status} /phrases`)
    return r.json()
  }),
  memoryCases: (sceneMinor = '') =>
    get(`/memory/cases?scene_minor=${encodeURIComponent(sceneMinor)}`),
  memoryStats: () => get('/memory/stats'),
  memoryConsolidate: () => post('/memory/consolidate', {}),
  commitments: (status = 'open') => get(`/commitments?status=${status}`),
  closeCommitment: (id) => post(`/commitments/${id}/close`, {}),
  reopenCommitment: (id) => post(`/commitments/${id}/reopen`, {}),
  learningRules: (sceneMinor = '', emotion = '') =>
    get(`/learning/rules?scene_minor=${encodeURIComponent(sceneMinor)}&emotion=${encodeURIComponent(emotion)}`),
}

export const RISK_META = {
  0: { label: '正常', color: '#52c41a' },
  1: { label: '关注', color: '#faad14' },
  2: { label: '高风险', color: '#fa541c' },
  3: { label: '紧急', color: '#f5222d' },
}

export const RISK_TEXT = { low: 0, medium: 1, high: 2, critical: 3 }

export const EMOTION_META = {
  愤怒: { color: '#f5222d', icon: '😠' },
  焦虑: { color: '#fa8c16', icon: '😟' },
  不满: { color: '#fa541c', icon: '😒' },
  困惑: { color: '#722ed1', icon: '😕' },
  满意: { color: '#52c41a', icon: '😊' },
  中性: { color: '#8c8c8c', icon: '😐' },
}
