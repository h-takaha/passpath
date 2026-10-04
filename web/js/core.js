// 共通の小道具: DOM生成・API・Markdown（AI出力用、HTMLは必ずエスケープ）・通知・書式。

export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
      else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
      else if (k === 'html') el.innerHTML = v; // 呼び出し側でエスケープ済みの文字列だけを渡す
      else if (v === true) el.setAttribute(k, '');
      else el.setAttribute(k, v);
    }
  }
  append(el, children);
  return el;
}

function append(el, children) {
  for (const c of children) {
    if (c === null || c === undefined || c === false) continue;
    if (Array.isArray(c)) append(el, c);
    else if (c instanceof Node) el.appendChild(c);
    else el.appendChild(document.createTextNode(String(c)));
  }
}

export function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }

// ネイティブの Element.append は配列や null を文字列にしてしまうため、子要素の追加は必ずこれを使う
export function add(el, ...children) { append(el, children); return el; }
export function fill(el, ...children) { return add(clear(el), ...children); }

export class ApiError extends Error {
  constructor(status, detail) { super(detail || `HTTP ${status}`); this.status = status; }
}

export async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', headers: {}, credentials: 'same-origin' };
  if (opts.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  const res = await fetch(path, init);
  if (!res.ok) {
    let detail = '';
    try { detail = (await res.json()).detail; } catch { /* 本文なし */ }
    throw new ApiError(res.status, typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return res.status === 204 ? null : res.json();
}

export function toast(msg, ms = 2200) {
  const t = h('div', { class: 'toast', role: 'status' }, msg);
  document.body.appendChild(t);
  setTimeout(() => t.remove(), ms);
}

export function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

// 最小限のMarkdown（見出し・箇条書き・番号・表・太字・コード・区切り線）。入力は先にエスケープする。
export function md(src) {
  // AIが数式をLaTeX記法（\( \) など）で書くことがあるため、区切りと代表的な記号だけを読みやすく置き換える
  const plain = String(src || '').replace(/\\[()[\]]/g, '').replace(/\\times/g, '×').replace(/\\div/g, '÷')
    .replace(/\\cdot/g, '・').replace(/\\leq?/g, '≦').replace(/\\geq?/g, '≧').replace(/\\frac\{([^}]*)\}\{([^}]*)\}/g, '($1)/($2)');
  const lines = esc(plain).replace(/\r/g, '').split('\n');
  const out = [];
  let list = null, table = null;
  const inline = s => s
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  const closeList = () => { if (list) { out.push(`</${list}>`); list = null; } };
  const closeTable = () => {
    if (table) {
      const [head, ...rows] = table.filter(r => !/^\s*\|?\s*:?-{2,}/.test(r));
      const cells = r => r.replace(/^\s*\|/, '').replace(/\|\s*$/, '').split('|').map(c => inline(c.trim()));
      out.push('<table><thead><tr>' + cells(head).map(c => `<th>${c}</th>`).join('') + '</tr></thead><tbody>' +
        rows.map(r => '<tr>' + cells(r).map(c => `<td>${c}</td>`).join('') + '</tr>').join('') + '</tbody></table>');
      table = null;
    }
  };
  for (const raw of lines) {
    const line = raw.trimEnd();
    if (/^\s*\|.*\|\s*$/.test(line)) { closeList(); (table ||= []).push(line); continue; }
    closeTable();
    let m;
    if ((m = line.match(/^(#{1,4})\s+(.*)$/))) { closeList(); out.push(`<h3>${inline(m[2])}</h3>`); continue; }
    if (/^\s*(-{3,}|\*{3,})\s*$/.test(line)) { closeList(); out.push('<hr>'); continue; }
    if ((m = line.match(/^\s*[-*・]\s+(.*)$/))) {
      if (list !== 'ul') { closeList(); out.push('<ul>'); list = 'ul'; }
      out.push(`<li>${inline(m[1])}</li>`); continue;
    }
    if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) {
      if (list !== 'ol') { closeList(); out.push('<ol>'); list = 'ol'; }
      out.push(`<li>${inline(m[1])}</li>`); continue;
    }
    closeList();
    if (line.trim() === '') continue;
    out.push(`<p>${inline(line)}</p>`);
  }
  closeList(); closeTable();
  return out.join('');
}

export function mdEl(src, cls = 'md') { return h('div', { class: cls, html: md(src) }); }

export function fmtDate(iso) {
  if (!iso) return '—';
  const d = new Date(iso.length <= 10 ? iso + 'T00:00:00+09:00' : iso);
  return `${d.getMonth() + 1}/${d.getDate()}`;
}

export function fmtDateTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

export function daysAgo(isoDay) {
  if (!isoDay) return null;
  const today = new Date(new Date().toLocaleString('en-US', { timeZone: 'Asia/Tokyo' }));
  today.setHours(0, 0, 0, 0);
  const d = new Date(isoDay + 'T00:00:00');
  return Math.round((today - d) / 86400000);
}

export function pct(x) { return x === null || x === undefined ? '—' : `${Math.round(x * 100)}%`; }

export function fmtSec(s) {
  s = Math.max(0, Math.round(s));
  const m = Math.floor(s / 60), r = s % 60;
  return m >= 60 ? `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}:${String(r).padStart(2, '0')}` : `${m}:${String(r).padStart(2, '0')}`;
}

// ブラウザ保存は表示の好み（AI経路・問題の表示方法など）だけに使う。学習記録はすべてサーバー。
export const prefs = {
  get(k, d) { try { const v = localStorage.getItem('study.' + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem('study.' + k, JSON.stringify(v)); } catch { /* 保存できなくても動作は続ける */ } },
};

// 入力の自動保存用。flush() は保存待ちがあるときだけ実行し、now() は常に実行する。
export function debounce(fn, ms) {
  let t = null;
  const wrapped = (...a) => { clearTimeout(t); t = setTimeout(() => { t = null; fn(...a); }, ms); };
  wrapped.flush = () => { if (t === null) return Promise.resolve(); clearTimeout(t); t = null; return fn(); };
  wrapped.now = () => { clearTimeout(t); t = null; return fn(); };
  return wrapped;
}

export function sparkline(days) {
  const max = Math.max(10, ...days.map(d => d.minutes));
  return h('div', { class: 'spark', title: '学習時間（分）' },
    days.map(d => h('i', { class: d.minutes ? '' : 'zero', style: { height: `${Math.max(2, (d.minutes / max) * 34)}px` },
      title: `${d.day}: ${d.minutes}分` })));
}

export function badge(kind, text) { return h('span', { class: `badge ${kind}` }, text); }
export const OFFICIAL = () => badge('official', 'IPA公式');
export const AI = () => badge('ai', 'AI生成');
