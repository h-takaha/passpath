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
    .replace(/\\cdot/g, '・').replace(/\\leq?/g, '≦').replace(/\\geq?/g, '≧').replace(/\\frac\{([^}]*)\}\{([^}]*)\}/g, '($1)/($2)')
    .replace(/\\(to|rightarrow)\b/g, '→').replace(/\^\{([^}]*)\}/g, '^$1').replace(/\$([^$\n]+)\$/g, '$1');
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
  // ``` で囲んだブロック。mermaid は図の置き場所（描画は renderDiagrams）、それ以外はコード表示
  let fence = null, fenceLines = [];
  const closeFence = () => {
    if (fence === null) return;
    const body = fenceLines.join('\n');
    out.push(fence === 'mermaid'
      ? `<div class="diagram"><pre class="mermaid-src">${body}</pre></div>`
      : `<pre class="code"><code>${body}</code></pre>`);
    fence = null; fenceLines = [];
  };
  for (const raw of lines) {
    const line = raw.trimEnd();
    if (fence !== null) {
      if (/^\s*```/.test(line)) closeFence(); else fenceLines.push(line);
      continue;
    }
    let fm;
    if ((fm = line.match(/^\s*```\s*([\w-]*)/))) { closeList(); closeTable(); fence = fm[1].toLowerCase(); continue; }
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
  closeFence(); closeList(); closeTable();
  return out.join('');
}

export function mdEl(src, cls = 'md', { onDiagramFail } = {}) {
  const el = h('div', { class: cls, html: md(src) });
  if (el.querySelector('pre.mermaid-src')) renderDiagrams(el, onDiagramFail);
  return el;
}

// --- 図（mermaid）。ライブラリは大きい（約5MB）ので、図を含む解説を初めて表示したときだけ読み込む ---
let mermaidReady = null;
function loadMermaid() {
  if (!mermaidReady) {
    mermaidReady = new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = '/static/vendor/mermaid.min.js';
      s.onload = () => {
        const dark = document.documentElement.dataset.theme === 'dark' ||
          (document.documentElement.dataset.theme !== 'light' && matchMedia('(prefers-color-scheme: dark)').matches);
        window.mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', theme: dark ? 'dark' : 'neutral',
          flowchart: { htmlLabels: false, useMaxWidth: true } });
        resolve(window.mermaid);
      };
      s.onerror = () => { mermaidReady = null; reject(new Error('図の描画ライブラリを読み込めませんでした')); };
      document.head.appendChild(s);
    });
  }
  return mermaidReady;
}

// AIが書いた mermaid を、描画できる形に寄せる（禁止した構文の行を落とし、引用符の無いラベルを囲む）
export function sanitizeMermaid(code) {
  let lines = code.split('\n').filter(l => !/^\s*(subgraph\b|end\s*$|style\b|classDef\b|class\b|click\b|linkStyle\b|%%)/.test(l));
  if (!/^\s*(flowchart|graph)\s+(TD|TB|LR|RL|BT)\b/.test(lines.find(l => l.trim()) || '')) lines.unshift('flowchart TD');
  return lines.join('\n')
    .replace(/\b([A-Za-z][\w]*)\[(?!")([^\]\n]+)\]/g, (_, id, label) => `${id}["${label.replace(/"/g, '')}"]`)
    .replace(/\b([A-Za-z][\w]*)\{(?!")([^}\n]+)\}/g, (_, id, label) => `${id}{"${label.replace(/"/g, '')}"}`);
}

let diagramSeq = 0;
export async function renderDiagrams(root, onFail) {
  const blocks = [...root.querySelectorAll('pre.mermaid-src')];
  let mermaid;
  try { mermaid = await loadMermaid(); } catch (e) { blocks.forEach(b => diagramFallback(b, e.message, onFail)); return; }
  for (const pre of blocks) {
    const code = sanitizeMermaid(pre.textContent);
    try {
      await mermaid.parse(code);
      const { svg } = await mermaid.render(`dg${++diagramSeq}`, code);
      const box = pre.parentElement;
      box.innerHTML = svg;  // mermaid が securityLevel:'strict' で生成したSVG
      box.classList.add('rendered');
    } catch (e) {
      diagramFallback(pre, '図を表示できませんでした（AIが書いた図の記法に誤りがあります）', onFail);
    }
  }
}

function diagramFallback(pre, message, onFail) {
  const box = pre.parentElement;
  box.classList.add('failed');
  box.insertBefore(h('div', { class: 'notice small' }, message,
    onFail ? h('button', { class: 'btn small', style: { marginLeft: '8px' }, onclick: onFail }, '図を作り直す') : null), pre);
  pre.hidden = false;
}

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
// 生成プールの問題（AI生成。根拠ページとの照合と、生成とは別のAIの点検を経たもの）。公式とは別の印にする
export const GENERATED = () => badge('ai', 'AI生成・AI確認済み');
export const SOURCE_BADGE = (it) => (it && it.provenance === 'ai_generated' ? GENERATED() : OFFICIAL());
// 科目名（旧称があれば併記）
export const subjectLabel = (name, legacy, prefix = '旧') => (legacy ? `${name}（${prefix}${legacy}）` : name);
// 回答欄に並べる設問（原本PDFの切り抜き）。確認済みの範囲が無い問では何も出さない
export function setsumonFigure(item, key) {
  const src = item.setsumon_images && item.setsumon_images[key];
  if (!src) return null;
  return h('figure', { class: 'setsumon' },
    h('figcaption', null, OFFICIAL(), h('span', null, `設問${key}（原本）`)),
    h('img', { src, alt: `設問${key}（原本）`, loading: 'lazy' }));
}
export const AI = () => badge('ai', 'AI生成');
