import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ReactFlow, ReactFlowProvider, Background, Controls, MiniMap, addEdge,
  useNodesState, useEdgesState, Handle, Position, MarkerType,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { api } from '../api.js'

// ─── 节点视觉（参考 MaaPipelineEditor 的多节点样式） ──────────
const NODE_STYLE = {
  trigger: { color: '#389e0d', bg: '#f6ffed', border: '#b7eb8f', icon: '▶', tag: '触发' },
  condition: { color: '#d46b08', bg: '#fffbe6', border: '#ffd591', icon: '◆', tag: '条件' },
  action: { color: '#0958d9', bg: '#f0f7ff', border: '#91caff', icon: '⚡', tag: '动作' },
}

function BaseNode({ data, type, children, sourceHandles = true }) {
  const st = NODE_STYLE[type]
  return (
    <div className={`wf-node wf-${type} ${data._hit ? 'hit' : ''} ${data._selected ? 'sel' : ''}`}
         style={{ background: st.bg, borderColor: data._hit ? '#52c41a' : st.border }}>
      <div className="wf-node-head" style={{ background: st.color }}>
        <span>{st.icon}</span><span>{st.tag}</span>
      </div>
      <div className="wf-node-body">
        <div className="wf-node-title">{data.label || (type === 'trigger' ? '买家进线' : '未命名')}</div>
        {children}
      </div>
      {sourceHandles && (
        <>
          {type === 'condition' ? (
            <>
              <Handle id="yes" type="source" position={Position.Right}
                      style={{ top: '38%', background: '#52c41a' }} />
              <Handle id="no" type="source" position={Position.Bottom}
                      style={{ background: '#ff4d4f' }} />
              <span className="wf-edge-yes">是</span>
              <span className="wf-edge-no">否</span>
            </>
          ) : (
            <Handle type="source" position={Position.Right} style={{ background: st.color }} />
          )}
        </>
      )}
    </div>
  )
}

function TriggerNode({ data }) {
  return (
    <div>
      <Handle type="target" position={Position.Left} style={{ background: '#389e0d' }} />
      <BaseNode data={data} type="trigger">
        <div className="wf-node-sub">会话接入时触发</div>
      </BaseNode>
    </div>
  )
}

function ConditionNode({ data }) {
  const val = Array.isArray(data.value) ? data.value.join('、') : String(data.value ?? '')
  return (
    <div>
      <Handle type="target" position={Position.Left} style={{ background: '#d46b08' }} />
      <BaseNode data={data} type="condition">
        <div className="wf-node-sub">{data.field} {data.op} {val.slice(0, 22)}</div>
      </BaseNode>
    </div>
  )
}

function ActionNode({ data }) {
  return (
    <div>
      <Handle type="target" position={Position.Left} style={{ background: '#0958d9' }} />
      <BaseNode data={data} type="action">
        <div className="wf-node-chip">{data.action}</div>
      </BaseNode>
    </div>
  )
}

const nodeTypes = { trigger: TriggerNode, condition: ConditionNode, action: ActionNode }

const FIELD_OPTIONS = [
  ['emotion_score', '情绪分'], ['scene_minor', '场景（小类）'],
  ['risk_score', '升级风险分'], ['risk_level', '风险等级'], ['risk_signals', '风险信号'],
]
const OP_OPTIONS = ['<', '<=', '>', '>=', '==', 'in']
const ACTION_OPTIONS = [
  ['reply', '情绪自适应回复'], ['ticket', '工单预填'], ['law', '法规登记（不良反应）'],
  ['escalate', '升级主管'], ['human', '转人工'], ['qa', '质检记录'],
]

// 节点面板（MPE 风格：从面板拖入画布）
const PALETTE = [
  { kind: 'condition', label: '情绪分 < 0.35', data: { field: 'emotion_score', op: '<', value: 0.35 } },
  { kind: 'condition', label: '升级风险 ≥ 45', data: { field: 'risk_score', op: '>=', value: 45 } },
  { kind: 'condition', label: '场景属不良反应/风控', data: { field: 'scene_minor', op: 'in', value: ['过敏就医', '泛红刺痒', '闷痘爆痘'] } },
  { kind: 'condition', label: '命中风险信号', data: { field: 'risk_signals', op: 'in', value: ['舆情威胁信号'] } },
  { kind: 'action', label: '情绪自适应回复', data: { action: 'reply' } },
  { kind: 'action', label: '工单预填', data: { action: 'ticket' } },
  { kind: 'action', label: '法规登记', data: { action: 'law' } },
  { kind: 'action', label: '升级主管', data: { action: 'escalate' } },
  { kind: 'action', label: '转人工', data: { action: 'human' } },
  { kind: 'action', label: '质检记录', data: { action: 'qa' } },
]

let seq = 0
const newId = (p) => `${p}_${Date.now().toString(36)}${(seq++).toString(36)}`

function toRf(flow) {
  return (flow.nodes || []).map((n) => ({
    id: n.id, type: n.type, position: { x: n.x || 0, y: n.y || 0 },
    data: { ...n, _hit: false },
  }))
}
function toRfEdges(flow) {
  return (flow.edges || []).map((e) => ({
    id: e.id, source: e.source, target: e.target,
    sourceHandle: e.label === '是' ? 'yes' : e.label === '否' ? 'no' : undefined,
    label: e.label, markerEnd: { type: MarkerType.ArrowClosed },
  }))
}
function toDef(nodes, edges, name) {
  return {
    name: name || '自定义流程',
    nodes: nodes.map((n) => ({
      id: n.id, type: n.type, x: Math.round(n.position.x), y: Math.round(n.position.y),
      ...(n.type === 'condition'
        ? { label: n.data.label, field: n.data.field, op: n.data.op, value: n.data.value }
        : n.type === 'action'
          ? { label: n.data.label, action: n.data.action }
          : { label: n.data.label }),
    })),
    edges: edges.map((e) => ({
      id: e.id, source: e.source, target: e.target,
      ...(e.sourceHandle ? { label: e.sourceHandle === 'yes' ? '是' : '否' } : {}),
    })),
  }
}

// 自动排版：从触发节点 BFS 分层
function autoLayout(nodes, edges) {
  const outE = {}
  edges.forEach((e) => { (outE[e.source] = outE[e.source] || []).push(e.target) })
  const depth = {}
  const start = nodes.find((n) => n.type === 'trigger')
  if (!start) return nodes
  depth[start.id] = 0
  const q = [start.id]
  while (q.length) {
    const cur = q.shift()
    ;(outE[cur] || []).forEach((t) => {
      if (depth[t] == null) { depth[t] = depth[cur] + 1; q.push(t) }
    })
  }
  const byDepth = {}
  nodes.forEach((n) => {
    const d = depth[n.id] ?? 9
    ;(byDepth[d] = byDepth[d] || []).push(n)
  })
  return nodes.map((n) => {
    const d = depth[n.id] ?? 9
    const row = byDepth[d] || []
    const i = row.indexOf(n)
    return { ...n, position: { x: 60 + d * 260, y: 60 + i * 130 } }
  })
}

function Editor() {
  const [flowName, setFlowName] = useState('')
  const [nodes, setNodes, onNodesChange] = useNodesState([])
  const [edges, setEdges, onEdgesChange] = useEdgesState([])
  const [selectedId, setSelectedId] = useState(null)
  const [sessions, setSessions] = useState([])
  const [trialSid, setTrialSid] = useState('')
  const [trial, setTrial] = useState(null)
  const [msg, setMsg] = useState('')
  const [showJson, setShowJson] = useState(false)
  const [paletteFilter, setPaletteFilter] = useState('')
  const clipboard = useRef(null)
  const history = useRef({ past: [], future: [] })
  const skipHistory = useRef(false)

  const snapshot = useCallback(() => {
    history.current.past.push(JSON.stringify({ nodes, edges }))
    if (history.current.past.length > 60) history.current.past.shift()
    history.current.future = []
  }, [nodes, edges])

  const commit = (fn) => {
    snapshot()
    skipHistory.current = false
    fn()
  }

  const undo = useCallback(() => {
    const h = history.current
    if (!h.past.length) return
    h.future.push(JSON.stringify({ nodes, edges }))
    const prev = JSON.parse(h.past.pop())
    setNodes(prev.nodes); setEdges(prev.edges)
  }, [nodes, edges, setNodes, setEdges])

  const redo = useCallback(() => {
    const h = history.current
    if (!h.future.length) return
    h.past.push(JSON.stringify({ nodes, edges }))
    const next = JSON.parse(h.future.pop())
    setNodes(next.nodes); setEdges(next.edges)
  }, [nodes, edges, setNodes, setEdges])

  // ─── 加载 ───
  useEffect(() => {
    api.workflow().then((f) => {
      setFlowName(f.name || '')
      setNodes(toRf(f))
      setEdges(toRfEdges(f))
    }).catch(console.error)
    api.sessions().then((ss) => setSessions(ss.slice(0, 40))).catch(console.error)
  }, [setNodes, setEdges])

  // ─── 快捷键 ───
  useEffect(() => {
    const onKey = (e) => {
      const tag = (e.target?.tagName || '').toLowerCase()
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !e.shiftKey) { e.preventDefault(); undo() }
      else if ((e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === 'y' || (e.shiftKey && e.key.toLowerCase() === 'z'))) { e.preventDefault(); redo() }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'c') copySelection()
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'v') pasteClipboard()
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'd') { e.preventDefault(); duplicateSelection() }
      else if (e.key === 'Delete' || e.key === 'Backspace') {
        const sel = nodes.filter((n) => n.selected)
        if (sel.length) { e.preventDefault(); commit(() => {
          setNodes((ns) => ns.filter((n) => !n.selected))
          setEdges((es) => es.filter((x) => !x.selected && !sel.some((s) => s.id === x.source || s.id === x.target)))
        })}
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  const copySelection = useCallback(() => {
    const sel = nodes.filter((n) => n.selected)
    if (!sel.length) return
    clipboard.current = JSON.parse(JSON.stringify(sel))
    setMsg(`已复制 ${sel.length} 个节点`)
  }, [nodes])

  const pasteClipboard = useCallback(() => {
    const clip = clipboard.current
    if (!clip?.length) { setMsg('剪贴板为空（先选中节点按 Ctrl+C）'); return }
    const idMap = {}
    const pasted = clip.map((n) => {
      const id = newId(n.type === 'condition' ? 'c' : 'a')
      idMap[n.id] = id
      return { ...n, id, selected: true,
               position: { x: n.position.x + 40, y: n.position.y + 40 },
               data: { ...n.data, _hit: false } }
    })
    setNodes((ns) => [...ns.map((x) => ({ ...x, selected: false })), ...pasted])
    setMsg(`已粘贴 ${pasted.length} 个节点`)
  }, [setNodes])

  const duplicateSelection = useCallback(() => {
    const sel = nodes.filter((n) => n.selected)
    if (!sel.length) return
    commit(() => {
      const copies = sel.map((n) => ({
        ...n, id: newId(n.type === 'condition' ? 'c' : 'a'),
        position: { x: n.position.x + 40, y: n.position.y + 40 },
        selected: true, data: { ...n.data, _hit: false },
      }))
      setNodes((ns) => [...ns.map((x) => ({ ...x, selected: false })), ...copies])
    })
    setMsg(`已复制 ${sel.length} 个节点`)
  }, [nodes, setNodes])

  // ─── 连线 / 拖拽创建 ───
  const onConnect = useCallback((p) => {
    commit(() => setEdges((eds) => addEdge({ ...p, id: newId('e'), markerEnd: { type: MarkerType.ArrowClosed } }, eds)))
  }, [setEdges])

  const onDragStart = (e, item) => {
    e.dataTransfer.setData('application/wf-node', JSON.stringify(item))
    e.dataTransfer.effectAllowed = 'move'
  }
  const onDrop = (e) => {
    e.preventDefault()
    let item = null
    try { item = JSON.parse(e.dataTransfer.getData('application/wf-node')) } catch { return }
    if (!item) return
    const bounds = e.currentTarget.getBoundingClientRect()
    const id = newId(item.kind === 'condition' ? 'c' : 'a')
    commit(() => setNodes((ns) => [...ns, {
      id, type: item.kind,
      position: { x: e.clientX - bounds.left - 70, y: e.clientY - bounds.top - 30 },
      data: { label: item.label, ...item.data },
    }]))
  }

  // ─── 配置面板 ───
  const sel = nodes.find((n) => n.id === selectedId)
  const updateSelected = (patch) => {
    if (!selectedId) return
    setNodes((ns) => ns.map((n) => n.id === selectedId ? { ...n, data: { ...n.data, ...patch } } : n))
  }
  const deleteSelected = () => {
    if (!selectedId) return
    commit(() => {
      setNodes((ns) => ns.filter((n) => n.id !== selectedId))
      setEdges((es) => es.filter((x) => x.source !== selectedId && x.target !== selectedId))
    })
    setSelectedId(null)
  }

  // ─── 保存 / 恢复 / 排版 / 导入导出 ───
  const save = async () => {
    const r = await api.saveWorkflow(toDef(nodes, edges, flowName))
    setMsg(r.ok ? `✓ 已保存（${r.saved_at}）` : `✗ ${(r.errors || []).join('；')}`)
  }
  const reset = async () => {
    const f = await api.resetWorkflow()
    commit(() => { setFlowName(f.name || ''); setNodes(toRf(f)); setEdges(toRfEdges(f)) })
    setMsg('已恢复默认流程')
  }
  const layout = () => {
    commit(() => setNodes((ns) => autoLayout(ns, edges)))
    setMsg('已自动排版')
  }
  const exportJson = () => {
    const blob = new Blob([JSON.stringify(toDef(nodes, edges, flowName), null, 2)],
      { type: 'application/json' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `${flowName || 'workflow'}.json`
    a.click()
  }
  const importJson = (e) => {
    const f = e.target.files?.[0]
    if (!f) return
    const r = new FileReader()
    r.onload = () => {
      try {
        const flow = JSON.parse(r.result)
        if (!flow.nodes?.length) throw new Error('无节点')
        commit(() => { setFlowName(flow.name || '导入流程'); setNodes(toRf(flow)); setEdges(toRfEdges(flow)) })
        setMsg('已导入流程 JSON')
      } catch (err) { setMsg(`✗ 导入失败：${err.message}`) }
    }
    r.readAsText(f)
    e.target.value = ''
  }

  const runTrial = async () => {
    if (!trialSid) return
    setTrial(null)
    try {
      const r = await api.evalWorkflow({ session_id: trialSid, flow: toDef(nodes, edges, flowName) })
      setTrial(r)
      const hit = new Set(r.path || [])
      setNodes((ns) => ns.map((n) => ({ ...n, data: { ...n.data, _hit: hit.has(n.id) } })))
      setEdges((es) => es.map((x) => ({
        ...x, animated: hit.has(x.source) && hit.has(x.target),
        style: { stroke: hit.has(x.source) && hit.has(x.target) ? '#52c41a' : undefined, strokeWidth: hit.has(x.source) && hit.has(x.target) ? 2 : 1 },
      })))
    } catch (e) { setMsg(`✗ 试运行失败：${e.message}`) }
  }

  const paletteItems = useMemo(
    () => PALETTE.filter((p) => !paletteFilter || p.label.includes(paletteFilter)),
    [paletteFilter])

  return (
    <div className="wf-editor">
      <div className="wf-toolbar">
        <input className="wf-name" value={flowName} onChange={(e) => setFlowName(e.target.value)} placeholder="流程名称" />
        <button onClick={undo} title="Ctrl+Z">↩ 撤销</button>
        <button onClick={redo} title="Ctrl+Y">↪ 重做</button>
        <span className="wf-sep" />
        <button onClick={layout}>自动排版</button>
        <button onClick={exportJson}>导出 JSON</button>
        <label className="wf-import-btn">
          导入 JSON
          <input type="file" accept=".json" onChange={importJson} hidden />
        </label>
        <span className="wf-sep" />
        <button className="primary" onClick={save}>保存流程</button>
        <button onClick={reset}>恢复默认</button>
        <span className="wf-trial">
          <select value={trialSid} onChange={(e) => setTrialSid(e.target.value)}>
            <option value="">选择会话试运行…</option>
            {sessions.map((s) => (
              <option key={s.session_id} value={s.session_id}>{s.session_id} · {s.scene_minor}</option>
            ))}
          </select>
          <button onClick={runTrial} disabled={!trialSid}>试运行</button>
        </span>
        <button onClick={() => setShowJson(v => !v)}>{showJson ? '隐藏 JSON' : '查看 JSON'}</button>
        {msg && <span className="wf-msg">{msg}</span>}
      </div>

      <div className="wf-body">
        {/* 左侧节点面板（MPE 风格） */}
        <aside className="wf-palette">
          <div className="wf-palette-title">节点</div>
          <input className="wf-palette-search" placeholder="搜索节点…" value={paletteFilter}
                 onChange={(e) => setPaletteFilter(e.target.value)} />
          <div className="wf-palette-group">条件</div>
          {paletteItems.filter((p) => p.kind === 'condition').map((p) => (
            <div key={p.label} className="wf-palette-item cond" draggable
                 onDragStart={(e) => onDragStart(e, p)}>
              ◆ {p.label}
            </div>
          ))}
          <div className="wf-palette-group">动作</div>
          {paletteItems.filter((p) => p.kind === 'action').map((p) => (
            <div key={p.label} className="wf-palette-item act" draggable
                 onDragStart={(e) => onDragStart(e, p)}>
              ⚡ {p.label}
            </div>
          ))}
          <div className="wf-palette-hint">
            拖拽节点到画布；从节点圆点拖出连线。<br />
            快捷键：Ctrl+Z 撤销 / Ctrl+C/V 复制粘贴 / Ctrl+D 复制 / Del 删除
          </div>
        </aside>

        <div className="wf-canvas" onDrop={onDrop} onDragOver={(e) => e.preventDefault()}>
          <ReactFlow
            nodes={nodes} edges={edges} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange}
            onConnect={onConnect} nodeTypes={nodeTypes} fitView minZoom={0.3} maxZoom={2}
            selectionOnDrag panOnScroll={false} selectionKeyCode="Shift"
            onNodeClick={(_, n) => setSelectedId(n.id)}
            onPaneClick={() => setSelectedId(null)}
            onNodeDragStop={() => snapshot()}
          >
            <Background gap={16} size={1} />
            <Controls />
            <MiniMap pannable zoomable nodeColor={(n) => NODE_STYLE[n.type]?.color || '#999'} />
          </ReactFlow>
        </div>

        {/* 右侧配置面板 */}
        <aside className="wf-side">
          {sel ? (
            <>
              <div className="wf-side-title">
                {NODE_STYLE[sel.type]?.icon} {NODE_STYLE[sel.type]?.tag}节点
                <span className="wf-node-id">{sel.id.slice(0, 14)}</span>
              </div>
              <label>显示名称</label>
              <input value={sel.data.label || ''} onChange={(e) => updateSelected({ label: e.target.value })} />
              {sel.type === 'condition' && (
                <>
                  <label>判断字段</label>
                  <select value={sel.data.field} onChange={(e) => updateSelected({ field: e.target.value })}>
                    {FIELD_OPTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                  </select>
                  <label>比较方式</label>
                  <select value={sel.data.op} onChange={(e) => updateSelected({ op: e.target.value })}>
                    {OP_OPTIONS.map((o) => <option key={o} value={o}>{o}</option>)}
                  </select>
                  <label>阈值 / 取值</label>
                  <input value={Array.isArray(sel.data.value) ? sel.data.value.join(', ') : (sel.data.value ?? '')}
                         onChange={(e) => updateSelected({
                           value: sel.data.field === 'scene_minor' || sel.data.field === 'risk_signals'
                             ? e.target.value.split(/[,，]/).map((s) => s.trim()).filter(Boolean)
                             : (e.target.value !== '' && !isNaN(Number(e.target.value)) ? Number(e.target.value) : e.target.value),
                         })} />
                  <div className="wf-hint">
                    {sel.data.field === 'scene_minor' || sel.data.field === 'risk_signals'
                      ? '多值用逗号分隔，如：过敏就医, 泛红刺痒'
                      : '数值或文本，如 0.35 / 45'}
                  </div>
                </>
              )}
              {sel.type === 'action' && (
                <>
                  <label>动作类型</label>
                  <select value={sel.data.action} onChange={(e) => updateSelected({ action: e.target.value })}>
                    {ACTION_OPTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                  </select>
                </>
              )}
              <div className="wf-side-btns">
                <button onClick={duplicateSelection}>复制节点 (Ctrl+D)</button>
                {sel.type !== 'trigger' && <button className="danger" onClick={deleteSelected}>删除节点</button>}
              </div>
            </>
          ) : (
            <div className="wf-hint">
              点击节点进行配置；从节点右侧圆点拖出连线（条件节点：<b>绿色=是</b>，<b>红色=否</b>）。
              <br /><br />
              保存后，看板"情绪预警/风险事件"会按流程命中的动作展示；试运行可对任意会话验证流程效果。
            </div>
          )}

          {showJson && (
            <pre className="wf-json">{JSON.stringify(toDef(nodes, edges, flowName), null, 1).slice(0, 2200)}</pre>
          )}

          {trial && (
            <div className="wf-trial-result">
              <div className="wf-side-title">试运行结果 · {trialSid}</div>
              <div className="wf-facts">
                {Object.entries(trial.facts || {}).map(([k, v]) => (
                  <span key={k}>{k}={Array.isArray(v) ? v.join('/') : String(v).slice(0, 14)}</span>
                ))}
              </div>
              <div className="wf-trace">
                {(trial.trace || []).map((t, i) => (
                  <div key={i} className={`wf-trace-row ${t.result}`}>
                    <span>{t.label}</span><b>{t.result}</b>
                  </div>
                ))}
              </div>
              <div className="wf-actions-hit">
                启用动作：
                {Object.entries(trial.actions || {}).map(([k, v]) => (
                  <span className="wf-chip" key={k}>{v}</span>
                ))}
              </div>
            </div>
          )}
        </aside>
      </div>
    </div>
  )
}

export default function WorkflowCanvas() {
  return (
    <ReactFlowProvider>
      <Editor />
    </ReactFlowProvider>
  )
}
