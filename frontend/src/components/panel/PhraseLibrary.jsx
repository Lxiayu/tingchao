import React, { useEffect, useState } from 'react'
import { api } from '../../api.js'
import { toast } from './utils.js'

export default function PhraseLibrary() {
  const [q, setQ] = useState('')
  const [data, setData] = useState(null)
  const [edit, setEdit] = useState(null)
  const [copied, setCopied] = useState('')

  const reload = (query = q) => {
    api.phrases(query).then(setData).catch(() => setData({ items: [] }))
  }

  useEffect(() => {
    const t = setTimeout(() => reload(q), q ? 200 : 0)
    return () => clearTimeout(t)
  }, [q])

  const save = () => {
    if (!edit?.text?.trim()) return
    api.savePhrase(edit)
      .then(() => { setEdit(null); reload(); toast('话术已保存') })
      .catch(() => {})
  }

  const remove = (p) => {
    if (!window.confirm(`删除话术「${p.title || p.text.slice(0, 12)}」？`)) return
    api.deletePhrase(p.id)
      .then(() => { reload(); toast('话术已删除') })
      .catch(() => {})
  }

  return (
    <div className="phrase-library">
      <div className="pl-tools">
        <input
          className="phrase-search"
          value={q}
          placeholder="搜索：物流 / 退款 / 过敏 / 投诉…"
          onChange={(e) => setQ(e.target.value)}
        />
        <button className="pl-new"
          onClick={() => setEdit({ id: '', category: '开场安抚', title: '', text: '' })}>
          ＋ 新建
        </button>
      </div>

      {edit && (
        <div className="phrase-edit">
          <div className="pe-row">
            <input value={edit.category} placeholder="分类（如 物流查询）"
              onChange={(e) => setEdit({ ...edit, category: e.target.value })} />
            <input value={edit.title} placeholder="标题（可选）"
              onChange={(e) => setEdit({ ...edit, title: e.target.value })} />
          </div>
          <textarea rows={3} value={edit.text} placeholder="话术内容…"
            onChange={(e) => setEdit({ ...edit, text: e.target.value })} />
          <div className="pe-actions">
            <button className="pe-cancel" onClick={() => setEdit(null)}>取消</button>
            <button className="pe-save" onClick={save}>保存</button>
          </div>
        </div>
      )}

      <div className="phrase-list">
        {(data?.items || []).map((p) => (
          <div className="phrase-item" key={p.id}>
            <div className="phrase-head">
              <span className="phrase-cat">
                {p.category}
                {p.custom && <em className="phrase-custom-tag">自定义</em>}
              </span>
              <span className="phrase-actions">
                <button className="phrase-copy"
                  onClick={() => {
                    navigator.clipboard?.writeText(p.text)
                    setCopied(p.id)
                    setTimeout(() => setCopied(''), 1200)
                  }}>{copied === p.id ? '已复制 ✓' : '复制'}</button>
                <button className="phrase-edit-btn" onClick={() => setEdit({ ...p })}>修改</button>
                <button className="phrase-del" onClick={() => remove(p)}>删除</button>
              </span>
            </div>
            <div className="phrase-text">{p.text}</div>
          </div>
        ))}
        {data && !data.items?.length && (
          <div className="rw-waiting">没有匹配的话术，换个关键词试试</div>
        )}
      </div>
    </div>
  )
}
