import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ReactFlow, ReactFlowProvider, Background, Controls, addEdge, useNodesState,
  useEdgesState, Handle, Position,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { api } from '../api.js'

// ─── 自定义节点 ────────────────────────────────────────────
function TriggerNode({ data }) {
  return (
    <div className="wf-node wf-trigger">
      <Handle type="source" position={Position.Right} />
      <div className="wf-node-title">▶ {data.label || '买家进线'}</div>
      <div className="wf-node-sub">触发</div>
    </div>
  )
}

function ConditionNode({ data, selected }) {
  return (
    <div className={`wf-node wf-condition ${selected ? 'sel' : ''}`}>
      <Handle type="target" position={Position.Left} />
      <div className="wf-node-title">{data.label || '条件'}</div>
      <div className="wf-node-sub">{data.field} {data.op} {String(data.value ?? '').slice(0, 18)}</div>
      <Handle id="yes" type="source" position={Position.Right} style={{ top: '35%', background: '#52c41a' }} />
      <Handle id="no" type="source" position={Position.Bottom} style={{ background: '#ff4d4f' }} />
      <span className="wf-edge-yes">是</span>
      <span className="wf-edge-no">否</span>
    </div>
  )
}

function ActionNode({ data, selected }) {
  return (
    <div className={`wf-node wf-action ${selected ? 'sel' : ''} ${data._hit ? 'hit' : ''}`}>
      <Handle type="target" position={Position.Left} />
      <div className="wf-node-title">{data.label || data.action}</div>
      <div className="wf-node-sub">{data.action}</div>
    </div>
  )
}

const nodeTypes = { trigger: TriggerNode, condition: ConditionNode, action: ActionNode }

const FIELD_OPTIONS = [
  ['emotion_score', '情绪分'], ['scene_minor', '场景（小类）'],
  ['risk_score', '升级风险分'], ['risk_level', '风险等级'],
  ['risk_signals', '风险信号'],
]
const OP_OPTIONS = ['<', '<=', '>', '>=', '==', 'in']
const ACTION_OPTIONS = [
  ['reply', '情绪自适应回复'], ['ticket', '工单预填'], ['law', '法规登记（不良反应）'],
  ['escalate', '升级主管'], ['human', '转人工'], ['qa', '质检记录'],
]

let seq = 0
const newId = (p) => `${p}_${Date.now().toString(36)}${(seq++).toString(36)}`

// 流程定义 ↔ React Flow 节点互转
function toRf(flow) {
  return (flow.nodes || []).map((n) => ({
    id: n.id, type: n.type, position: { x: n.x || 0, y: n.y || 0 }, data: { ...n },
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

function Editor() {
  const [flowName, setFlowName] = useState('')
  const [nodes, setNodes, onNodesChange] = useNodesState([])
  const [edges, setEdges, onEdgesChange] = useEdgesState([])
  const [selected, setSelected] = useState(null)
  const [sessions, setSessions] = useState([])
  const [trialSid, setTrialSid] = useState('')
  const [trial, setTrial] = useState(null)
  const [msg, setMsg] = useState('')
  const wrap = useRef(null)

  useEffect(() => {
    api.workflow().then((f) => {
      setFlowName(f.name || '')
      setNodes(toRf(f))
      setEdges((f.edges || []).map((e) => ({
        id: e.id, source: e.source, target: e.target,
        sourceHandle: e.label === '是' ? 'yes' : e.label === '否' ? 'no' : undefined,
        label: e.label,
      })))
    }).catch(console.error)
    api.sessions().then((ss) => setSessions(ss.slice(0, 40))).catch(console.error)
  }, [setNodes, setEdges])

  const onConnect = useCallback((p) => {
    setEdges((eds) => addEdge({ ...p, id: newId('e') }, eds))
  }, [setEdges])

  const addNode = (type) => {
    const id = newId(type === 'condition' ? 'c' : 'a')
    const base = type === 'condition'
      ? { label: '新条件', field: 'emotion_score', op: '<', value: 0.35 }
      : { label: '新动作', action: 'reply' }
    setNodes((ns) => [...ns, {
      id, type, position: { x: 420 + Math.random() * 120, y: 120 + Math.random() * 260 }, data: { ...base },
    }])
  }

  const updateSelected = (patch) => {
    if (!selected) return
    setNodes((ns) => ns.map((n) => n.id === selected ? { ...n, data: { ...n.data, ...patch } } : n))
  }
  const deleteSelected = () => {
    if (!selected) return
    setNodes((ns) => ns.filter((n) => n.id !== selected))
    setEdges((es) => es.filter((e) => e.source !== selected && e.target !== selected))
    setSelected(null)
  }

  const save = async () => {
    const flow = toDef(nodes, edges, flowName)
    const r = await api.saveWorkflow(flow)
    setMsg(r.ok ? `✓ 已保存（${r.saved_at}）` : `✗ ${(r.errors || []).join('；')}`)
  }
  const reset = async () => {
    const f = await api.resetWorkflow()
    setFlowName(f.name || '')
    setNodes(toRf(f))
    setEdges((f.edges || []).map((e) => ({
      id: e.id, source: e.source, target: e.target,
      sourceHandle: e.label === '是' ? 'yes' : e.label === '否' ? 'no' : undefined, label: e.label,
    })))
    setMsg('已恢复默认流程')
  }
  const runTrial = async () => {
    if (!trialSid) return
    setTrial(null)
    try {
      const r = await api.evalWorkflow({ session_id: trialSid, flow: toDef(nodes, edges, flowName) })
      setTrial(r)
      setNodes((ns) => ns.map((n) => ({
        ...n, data: { ...n.data, _hit: (r.path || []).includes(n.id) },
      })))
    } catch (e) { setMsg(`✗ 试运行失败：${e.message}`) }
  }

  const sel = nodes.find((n) => n.id === selected)

  return (
    <div className="wf-editor">
      <div className="wf-toolbar">
        <input className="wf-name" value={flowName} onChange={(e) => setFlowName(e.target.value)}
               placeholder="流程名称" />
        <button onClick={() => addNode('condition')}>+ 条件节点</button>
        <button onClick={() => addNode('action')}>+ 动作节点</button>
        <button className="primary" onClick={save}>保存流程</button>
        <button onClick={reset}>恢复默认</button>
        <span className="wf-trial">
          <select value={trialSid} onChange={(e) => setTrialSid(e.target.value)}>
            <option value="">选择会话试运行…</option>
            {sessions.map((s) => (
              <option key={s.session_id} value={s.session_id}>
                {s.session_id} · {s.scene_minor}
              </option>
            ))}
          </select>
          <button onClick={runTrial} disabled={!trialSid}>试运行</button>
        </span>
        {msg && <span className="wf-msg">{msg}</span>}
      </div>

      <div className="wf-body">
        <div className="wf-canvas" ref={wrap}>
          <ReactFlow
            nodes={nodes} edges={edges} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange}
            onConnect={onConnect} nodeTypes={nodeTypes} fitView
            onNodeClick={(_, n) => setSelected(n.id)}
            onPaneClick={() => setSelected(null)}
          >
            <Background gap={16} size={1} />
            <Controls />
          </ReactFlow>
        </div>

        <aside className="wf-side">
          {sel ? (
            <>
              <div className="wf-side-title">
                {sel.type === 'trigger' ? '触发节点' : sel.type === 'condition' ? '条件节点' : '动作节点'}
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
                  <input value={sel.data.value ?? ''}
                         onChange={(e) => updateSelected({
                           value: sel.data.field === 'scene_minor' || sel.data.field === 'risk_signals'
                             ? e.target.value.split(/[,，]/).map((s) => s.trim()).filter(Boolean)
                             : (isNaN(Number(e.target.value)) ? e.target.value : Number(e.target.value)),
                         })} />
                  <div className="wf-hint">
                    {sel.data.field === 'scene_minor' || sel.data.field === 'risk_signals'
                      ? '多值用逗号分隔，如：过敏就医, 泛红刺痒' : '数值或文本，如 0.35 / 45'}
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
              {sel.type !== 'trigger' && <button className="danger" onClick={deleteSelected}>删除节点</button>}
            </>
          ) : (
            <div className="wf-hint">
              点击节点进行配置；从节点右侧圆点拖出连线（条件节点：<b>绿色=是</b>，<b>红色=否</b>）。
              <br /><br />
              保存后，看板"情绪预警/风险事件"会按流程命中的动作展示；试运行可对任意会话验证流程效果。
            </div>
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
