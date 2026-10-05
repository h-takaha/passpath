// AIの図解（インフォグラフィック）を描く。AIは図の種類と中身を JSON で返し（app/ai/infographic.py）、
// 描画はここで種類ごとに行う。文字はすべて textContent で入れる（AIの出力を HTML として解釈しない）。
// 関係図・分岐のあるフロー図だけは配置計算に mermaid を使うが、その記法もここで JSON から組み立てる。
import { h, renderDiagrams } from './core.js';

export const TYPE_LABELS = {
  flow: 'フロー図', process: 'プロセス図', relation: '関係図', comparison: '比較図', matrix: 'マトリクス図',
  hierarchy: '階層図', tree: 'ツリー図', timeline: 'タイムライン', cycle: '循環図', venn: 'ベン図',
  pyramid: 'ピラミッド図', concept: '概念図', structure: '構造図', layout: '配置図', chart: 'グラフ',
};

const SVG_NS = 'http://www.w3.org/2000/svg';
function s(tag, attrs = {}, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined) el.setAttribute(k, v);
  for (const c of children.flat(Infinity)) if (c !== null && c !== undefined) el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
  return el;
}
const str = (v) => String(v ?? '').trim();

// SVGの文字を n 文字ごとに折り返して tspan にする（中央揃え）
function svgText(text, x, y, { n = 8, lh = 15, cls = 'ig-svg-text', anchor = 'middle' } = {}) {
  const t = str(text);
  const lines = [];
  for (let i = 0; i < t.length && lines.length < 4; i += n) lines.push(t.slice(i, i + n));
  const y0 = y - ((lines.length - 1) * lh) / 2;
  return s('text', { x, y: y0, class: cls, 'text-anchor': anchor, 'dominant-baseline': 'middle' },
    lines.map((ln, i) => s('tspan', { x, dy: i ? lh : 0 }, ln)));
}

function svgBox(w, hgt, children) {
  return s('svg', { viewBox: `0 0 ${w} ${hgt}`, class: 'ig-svg', role: 'img', preserveAspectRatio: 'xMidYMid meet' }, children);
}

function arrowDefs(id) {
  return s('defs', {}, s('marker', { id, viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' },
    s('path', { d: 'M0,0 L10,5 L0,10 z', class: 'ig-arrowhead' })));
}
let arrowSeq = 0;

// mermaid の記法を JSON から作る（ラベルの記号は取り除き、ID は自前で振る）
function mermaidFrom(nodes, edges, dir = 'LR') {
  const ids = new Map(nodes.map((n, i) => [str(n.id), `n${i}`]));
  const clean = (t) => str(t).replace(/["[\]{}()<>|#;`]/g, ' ').replace(/\s+/g, ' ').slice(0, 40);
  const lines = [`flowchart ${dir}`];
  nodes.forEach((n, i) => lines.push(`  n${i}["${clean(n.label)}"]`));
  for (const e of edges || []) {
    const a = ids.get(str(e.from)), b = ids.get(str(e.to));
    if (!a || !b) continue;
    lines.push(e.label ? `  ${a} -->|"${clean(e.label)}"| ${b}` : `  ${a} --> ${b}`);
  }
  return lines.join('\n');
}
function mermaidBlock(code) {
  const pre = h('pre', { class: 'mermaid-src' });
  pre.textContent = code;
  const box = h('div', { class: 'diagram' }, pre);
  renderDiagrams(box);
  return box;
}

// ---- 図の種類ごとの描画 ---------------------------------------------------------------
const R = {
  flow(p) {
    if ((p.edges || []).length && (p.nodes || []).length >= 2) return mermaidBlock(mermaidFrom(p.nodes, p.edges, 'TD'));
    return h('div', { class: 'ig-flow' }, (p.steps || []).map((st, i) => [
      i ? h('div', { class: 'ig-flow-arrow', 'aria-hidden': 'true' }, '→') : null,
      h('div', { class: 'ig-flow-step' }, h('b', null, str(st.label)), st.detail ? h('span', null, str(st.detail)) : null)]));
  },
  process(p) {
    return h('ol', { class: 'ig-process' }, (p.steps || []).map((st, i) =>
      h('li', null, h('div', { class: 'ig-process-head' }, h('span', { class: 'ig-num' }, String(i + 1)), str(st.label)),
        st.detail ? h('div', { class: 'ig-process-detail' }, str(st.detail)) : null)));
  },
  relation(p) { return mermaidBlock(mermaidFrom(p.nodes || [], p.edges || [], 'LR')); },
  concept(p) {
    const nodes = p.nodes || [];
    const [center, ...rest] = nodes;
    const W = 420, H = 300, cx = W / 2, cy = H / 2, r = 108;
    const edgeLabel = (n) => {
      const e = (p.edges || []).find(e => [str(e.from), str(e.to)].includes(str(n.id)) && [str(e.from), str(e.to)].includes(str(center.id)));
      return e && e.label ? str(e.label) : '';
    };
    const parts = [];
    rest.forEach((n, i) => {
      const a = (2 * Math.PI * i) / rest.length - Math.PI / 2;
      const x = cx + r * Math.cos(a), y = cy + r * Math.sin(a) * 0.85;
      parts.push(s('line', { x1: cx, y1: cy, x2: x, y2: y, class: 'ig-line' }));
      const lab = edgeLabel(n);
      if (lab) parts.push(svgText(lab, (cx + x) / 2, (cy + y) / 2, { n: 8, cls: 'ig-svg-edge' }));
      parts.push(s('rect', { x: x - 52, y: y - 22, width: 104, height: 44, rx: 10, class: 'ig-node' }));
      parts.push(svgText(n.label, x, y, { n: 7 }));
    });
    parts.push(s('ellipse', { cx, cy, rx: 62, ry: 32, class: 'ig-node ig-node-main' }));
    parts.push(svgText(center.label, cx, cy, { n: 7, cls: 'ig-svg-text ig-svg-main' }));
    return svgBox(W, H, parts);
  },
  hierarchy(p) { return treeHtml(p.nodes || [], 'ig-org'); },
  tree(p) { return treeHtml(p.nodes || [], 'ig-tree'); },
  comparison(p) {
    return h('div', { class: 'ig-table-wrap' }, h('table', { class: 'ig-table' },
      h('thead', null, h('tr', null, h('th', null, ''), (p.columns || []).map(c => h('th', null, str(c))))),
      h('tbody', null, (p.rows || []).map(r => h('tr', null, h('th', null, str(r.label)), (r.values || []).map(v => h('td', null, str(v))))))));
  },
  matrix(p) {
    const q = Object.fromEntries((p.quadrants || []).map(x => [x.position, x]));
    const cell = (pos) => {
      const x = q[pos];
      return h('div', { class: `ig-quad ig-${pos}` }, x ? [h('b', null, str(x.label)),
        (x.items || []).length ? h('ul', null, x.items.map(i => h('li', null, str(i)))) : null] : null);
    };
    const xa = p.x_axis || {}, ya = p.y_axis || {};
    return h('div', { class: 'ig-matrix' },
      h('div', { class: 'ig-yaxis' }, h('span', null, str(ya.high) || '高'), h('b', null, str(ya.label)), h('span', null, str(ya.low) || '低')),
      h('div', { class: 'ig-quads' }, cell('top_left'), cell('top_right'), cell('bottom_left'), cell('bottom_right')),
      h('div', { class: 'ig-xaxis' }, h('span', null, str(xa.low) || '低'), h('b', null, str(xa.label)), h('span', null, str(xa.high) || '高')));
  },
  timeline(p) {
    return h('ol', { class: 'ig-timeline' }, (p.events || []).map(e =>
      h('li', null, h('span', { class: 'ig-when' }, str(e.when)), h('b', null, str(e.label)),
        e.detail ? h('span', { class: 'ig-detail' }, str(e.detail)) : null)));
  },
  cycle(p) {
    const steps = p.steps || [];
    const W = 420, H = 320, cx = W / 2, cy = H / 2, r = 112;
    const id = `igarrow${++arrowSeq}`;
    const pts = steps.map((_, i) => {
      const a = (2 * Math.PI * i) / steps.length - Math.PI / 2;
      return [cx + r * Math.cos(a), cy + r * Math.sin(a)];
    });
    const parts = [arrowDefs(id), s('circle', { cx, cy, r, class: 'ig-cycle-ring' })];
    pts.forEach(([x, y], i) => {
      // 次の要素へ向かう弧の矢印（円周上を時計回り）
      const a1 = (2 * Math.PI * i) / steps.length - Math.PI / 2 + 0.32, a2 = (2 * Math.PI * (i + 1)) / steps.length - Math.PI / 2 - 0.32;
      const p1 = [cx + r * Math.cos(a1), cy + r * Math.sin(a1)], p2 = [cx + r * Math.cos(a2), cy + r * Math.sin(a2)];
      parts.push(s('path', { d: `M${p1[0]},${p1[1]} A${r},${r} 0 0 1 ${p2[0]},${p2[1]}`, class: 'ig-cycle-arc', 'marker-end': `url(#${id})` }));
    });
    pts.forEach(([x, y], i) => {
      parts.push(s('rect', { x: x - 54, y: y - 24, width: 108, height: 48, rx: 24, class: 'ig-node' }));
      parts.push(svgText(steps[i].label, x, y, { n: 7 }));
    });
    const center = str(p.title);
    if (center) parts.push(svgText(center, cx, cy, { n: 6, cls: 'ig-svg-text ig-svg-faint' }));
    const details = steps.filter(st => st.detail);
    return h('div', null, svgBox(W, H, parts),
      details.length ? h('ol', { class: 'ig-legend' }, steps.map(st => h('li', null, h('b', null, str(st.label)), st.detail ? `：${str(st.detail)}` : ''))) : null);
  },
  venn(p) {
    const sets = (p.sets || []).slice(0, 3);
    const W = 420, H = sets.length === 3 ? 320 : 240;
    const pos = sets.length === 3 ? [[160, 120], [260, 120], [210, 205]] : [[160, 120], [260, 120]];
    const parts = sets.map((st, i) => s('circle', { cx: pos[i][0], cy: pos[i][1], r: 95, class: `ig-venn ig-venn-${i}` }));
    const labelPos = sets.length === 3 ? [[105, 50], [315, 50], [210, 300]] : [[100, 30], [320, 30]];
    sets.forEach((st, i) => parts.push(svgText(st.label, labelPos[i][0], labelPos[i][1], { n: 10, cls: 'ig-svg-text ig-svg-main' })));
    const ov = (p.overlap || []).slice(0, 3).join('・');
    if (ov) parts.push(svgText(ov, 210, sets.length === 3 ? 150 : 120, { n: 5, cls: 'ig-svg-text ig-svg-main' }));
    return h('div', null, svgBox(W, H, parts),
      h('div', { class: 'ig-venn-lists' },
        sets.map(st => h('div', null, h('b', null, `${str(st.label)}だけ`), h('ul', null, (st.items || []).map(i => h('li', null, str(i)))))),
        (p.overlap || []).length ? h('div', { class: 'ig-venn-common' }, h('b', null, '共通'), h('ul', null, p.overlap.map(i => h('li', null, str(i))))) : null));
  },
  pyramid(p) {
    const lv = p.levels || [];
    const W = 420, rowH = 46, H = lv.length * rowH + 10, top = 70, bottom = 400;
    const parts = lv.map((l, i) => {
      const w0 = top + ((bottom - top) * i) / lv.length, w1 = top + ((bottom - top) * (i + 1)) / lv.length;
      const y0 = 5 + i * rowH, y1 = y0 + rowH - 4, c = W / 2;
      return [s('polygon', { points: `${c - w0 / 2},${y0} ${c + w0 / 2},${y0} ${c + w1 / 2},${y1} ${c - w1 / 2},${y1}`, class: `ig-pyr ig-pyr-${i % 4}` }),
        svgText(l.label, c, (y0 + y1) / 2, { n: 12 })];
    });
    return h('div', null, svgBox(W, H, parts),
      lv.some(l => l.detail) ? h('ol', { class: 'ig-legend' }, lv.map(l => h('li', null, h('b', null, str(l.label)), l.detail ? `：${str(l.detail)}` : ''))) : null);
  },
  structure(p) {
    return h('div', { class: 'ig-layers' }, (p.layers || []).map((l, i) =>
      h('div', { class: `ig-layer ig-layer-${i % 4}` }, h('b', null, str(l.label)),
        (l.items || []).length ? h('div', { class: 'ig-chips' }, l.items.map(it => h('span', null, str(it)))) : null)));
  },
  layout(p) {
    const rows = (p.grid || []).filter(r => Array.isArray(r) && r.length);
    const cols = Math.max(1, ...rows.map(r => r.length));
    return h('div', { class: 'ig-layout', style: { gridTemplateColumns: `repeat(${cols}, 1fr)` } },
      rows.flatMap(r => Array.from({ length: cols }, (_, i) => {
        const v = str(r[i]);
        return h('div', { class: v ? 'ig-cell' : 'ig-cell ig-empty' }, v);
      })));
  },
  chart(p) { return chartSvg(p.chart || {}); },
};

function treeHtml(nodes, cls) {
  const byParent = new Map();
  const ids = new Set(nodes.map(n => str(n.id)));
  for (const n of nodes) {
    const parent = ids.has(str(n.parent)) && str(n.parent) !== str(n.id) ? str(n.parent) : '';
    if (!byParent.has(parent)) byParent.set(parent, []);
    byParent.get(parent).push(n);
  }
  const seen = new Set();
  const build = (parent, depth) => {
    const kids = (byParent.get(parent) || []).filter(n => !seen.has(str(n.id)));
    if (!kids.length || depth > 6) return null;
    return h('ul', null, kids.map(n => {
      seen.add(str(n.id));
      return h('li', null, h('span', { class: 'ig-tnode' }, str(n.label)), build(str(n.id), depth + 1));
    }));
  };
  return h('div', { class: cls }, build('', 0));
}

const PALETTE = 4;
function chartSvg(c) {
  const labels = (c.labels || []).map(str);
  const series = (c.series || []).filter(x => (x.values || []).length === labels.length);
  if (!labels.length || !series.length) return h('p', { class: 'small muted' }, 'グラフのデータがありません。');
  const unit = str(c.unit);
  // 目盛りと値には単位を付けず、単位はグラフの上に1回だけ出す（目盛りの文字が欠けないように）
  const num = (v) => Number(v).toLocaleString('ja-JP', { maximumFractionDigits: 2 });
  const fmt = (v) => `${num(v)}${unit}`;
  const unitNote = unit ? h('div', { class: 'ig-unit' }, `単位：${unit}`) : null;
  const legend = series.length > 1 ? h('div', { class: 'ig-chart-legend' }, series.map((x, i) =>
    h('span', null, h('i', { class: `ig-sw ig-c${i % PALETTE}` }), str(x.name)))) : null;
  if (c.kind === 'pie') {
    const vals = series[0].values.map(v => Math.max(0, Number(v) || 0));
    const total = vals.reduce((a, b) => a + b, 0) || 1;
    const W = 420, H = 260, cx = 130, cy = 130, r = 110;
    let a0 = -Math.PI / 2;
    const parts = [];
    vals.forEach((v, i) => {
      const a1 = a0 + (v / total) * 2 * Math.PI;
      const large = a1 - a0 > Math.PI ? 1 : 0;
      const p0 = [cx + r * Math.cos(a0), cy + r * Math.sin(a0)], p1 = [cx + r * Math.cos(a1), cy + r * Math.sin(a1)];
      parts.push(vals.length === 1 ? s('circle', { cx, cy, r, class: `ig-fill ig-c${i % PALETTE}` })
        : s('path', { d: `M${cx},${cy} L${p0[0]},${p0[1]} A${r},${r} 0 ${large} 1 ${p1[0]},${p1[1]} Z`, class: `ig-fill ig-c${i % PALETTE}` }));
      parts.push(s('rect', { x: 270, y: 30 + i * 26, width: 14, height: 14, class: `ig-fill ig-c${i % PALETTE}` }));
      parts.push(s('text', { x: 290, y: 42 + i * 26, class: 'ig-svg-text', 'text-anchor': 'start' },
        `${labels[i]} ${fmt(v)}（${Math.round((v / total) * 100)}%）`));
      a0 = a1;
    });
    return svgBox(W, Math.max(H, 40 + vals.length * 26), parts);
  }
  const all = series.flatMap(x => x.values.map(Number)).filter(Number.isFinite);
  const max = Math.max(0, ...all), min = Math.min(0, ...all);
  const W = 440, H = 260, L = 46, Rm = 12, T = 18, B = 46;
  const span = max - min || 1;
  const y = (v) => T + ((max - v) / span) * (H - T - B);
  const band = (W - L - Rm) / labels.length;
  const parts = [s('line', { x1: L, y1: y(0), x2: W - Rm, y2: y(0), class: 'ig-axis' })];
  [max, min !== 0 ? min : null].filter(v => v !== null).forEach(v =>
    parts.push(s('text', { x: L - 6, y: y(v), class: 'ig-svg-tick', 'text-anchor': 'end', 'dominant-baseline': 'middle' }, num(v))));
  labels.forEach((lab, i) => parts.push(svgText(lab, L + band * (i + 0.5), H - B + 22, { n: 6, lh: 13, cls: 'ig-svg-tick' })));
  if (c.kind === 'line') {
    series.forEach((x, si) => {
      const pts = x.values.map((v, i) => [L + band * (i + 0.5), y(Number(v))]);
      parts.push(s('polyline', { points: pts.map(p => p.join(',')).join(' '), class: `ig-stroke ig-c${si % PALETTE}` }));
      pts.forEach(([px, py], i) => {
        parts.push(s('circle', { cx: px, cy: py, r: 4, class: `ig-fill ig-c${si % PALETTE}` }));
        parts.push(s('text', { x: px, y: py - 9, class: 'ig-svg-tick', 'text-anchor': 'middle' }, num(x.values[i])));
      });
    });
  } else {
    const bw = Math.min(42, (band * 0.8) / series.length);
    series.forEach((x, si) => x.values.forEach((v, i) => {
      const bx = L + band * i + (band - bw * series.length) / 2 + bw * si;
      const y0 = y(Math.max(0, v)), y1 = y(Math.min(0, v));
      parts.push(s('rect', { x: bx, y: y0, width: bw - 3, height: Math.max(1, y1 - y0), class: `ig-fill ig-c${si % PALETTE}` }));
      parts.push(s('text', { x: bx + (bw - 3) / 2, y: v >= 0 ? y0 - 5 : y1 + 12, class: 'ig-svg-tick', 'text-anchor': 'middle' }, num(v)));
    }));
  }
  return h('div', null, unitNote, svgBox(W, H, parts), legend);
}

/** JSON（文字列またはオブジェクト）からインフォグラフィックを描く。描けない図は飛ばし、理由を小さく出す。 */
export function renderInfographic(data) {
  let d = data;
  if (typeof d === 'string') {
    try { d = JSON.parse(d); } catch { return h('div', { class: 'notice small' }, '図解のデータを読み取れませんでした。'); }
  }
  const panels = (d.panels || []).map(p => {
    let body;
    try { body = R[p.type] ? R[p.type](p) : null; } catch (e) { console.warn('infographic panel', p.type, e); body = null; }
    if (!body) return null;
    return h('section', { class: `ig-panel ig-type-${p.type}` },
      h('div', { class: 'ig-head' }, h('span', { class: 'ig-kind' }, TYPE_LABELS[p.type] || p.type), h('h4', null, str(p.title))),
      body,
      p.caption ? h('p', { class: 'ig-caption' }, str(p.caption)) : null);
  }).filter(Boolean);
  return h('div', { class: 'infographic' },
    d.title ? h('h3', { class: 'ig-title' }, str(d.title)) : null,
    d.summary ? h('p', { class: 'ig-summary' }, str(d.summary)) : null,
    h('div', { class: 'ig-grid' }, panels.length ? panels : h('p', { class: 'small muted' }, '表示できる図がありませんでした。')));
}
