export const PLATFORM_LABEL = { taobao: '淘宝', jd: '京东', douyin: '抖音' }

export const ROUTE_LABEL = {
  local: '本地可发',
  cloud: '云端增强',
  clarify: '需澄清',
  handled: '已回复',
}

export function fmtClock(sec) {
  if (sec == null) return '—'
  const s = Math.round(sec)
  const m = Math.floor(Math.abs(s) / 60)
  const r = Math.abs(s) % 60
  return `${s < 0 ? '-' : ''}${m}:${String(r).padStart(2, '0')}`
}

export function fmtSla(sec) {
  if (sec == null) return '—'
  return sec < 0 ? `超 ${fmtClock(-sec)}` : fmtClock(sec)
}

export function fmtTime(iso) {
  return (iso || '').slice(11, 16)
}

export function truncate(text, n = 36) {
  const t = (text || '').replace(/\s+/g, ' ').trim()
  return t.length > n ? `${t.slice(0, n)}…` : t
}

export function focusMessage(seq) {
  if (seq == null) return
  window.dispatchEvent(new CustomEvent('focus-message', { detail: seq }))
}

export function useReply(text) {
  window.dispatchEvent(new CustomEvent('use-reply', { detail: text }))
}

export function toast(text, type = 'success') {
  window.dispatchEvent(new CustomEvent('tc-toast', { detail: { type, text } }))
}
