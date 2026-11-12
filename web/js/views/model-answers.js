// B-2 模範解答: 翔泳社の論文例（出版社の解答例）を問ごとに通して読む。IPA公式の解答ではない。
// 答案・AIの文脈には入れない。読了の印は端末ごとの目印として localStorage に置く（無くても動く）。
import { h, OFFICIAL, add, api, badge, fill, setsumonFigure } from '../core.js';
import { setCrumb } from '../app.js';

const KEYS = ['ア', 'イ', 'ウ'];
const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* 保存できなくても表示は続ける */ } },
};

export async function modelAnswersView(main, [cid]) {
  main.className = 'narrow';
  const course = await api(`/api/courses/${cid}`);
  const data = await api(`/api/courses/${cid}/essays/model-answers`);
  const sub = data.subject;
  setCrumb([{ label: course.course.name, href: `/c/${cid}` }, { label: `${sub.name} 論述`, href: `/c/${cid}/essays` },
    { label: '模範解答' }]);
  add(main, h('h1', null, `${sub.name} 模範解答（翔泳社の論文例）`),
    h('p', { class: 'small muted' }, badge('publisher', '出版社'),
      ' 翔泳社・読者特典の論文例です。IPAはB-2の解答例を公表していないため、IPA公式の解答ではありません。',
      '設問（IPA公式の原本）と並べて、構成と言い回しを覚えるために使います。'));
  const items = data.items;
  if (!items.length) {
    add(main, h('div', { class: 'card' }, h('p', null, '確認済みの読者特典がありません。取り込み状態を確認してください。')));
    return;
  }

  const readKey = `study:${cid}:model-answers:read`;
  const read = new Set(store.get(readKey, []));
  const fromUrl = new URLSearchParams(location.search).get('item');
  let idx = Math.max(0, items.findIndex(i => i.id === (fromUrl || store.get(`study:${cid}:model-answers:last`, ''))));
  let mode = store.get(`study:${cid}:model-answers:mode`, 'answer');

  const select = h('select', { 'aria-label': '問題を選ぶ', style: { maxWidth: '100%' }, onchange: (ev) => show(Number(ev.target.value)) });
  const prev = h('button', { class: 'btn small', onclick: () => show(idx - 1) }, '← 前の問');
  const next = h('button', { class: 'btn small', onclick: () => show(idx + 1) }, '次の問 →');
  const progress = h('span', { class: 'small', 'aria-live': 'polite' });
  const modeBtns = {
    answer: h('button', { class: 'btn small', onclick: () => setMode('answer') }, '論文例だけ'),
    all: h('button', { class: 'btn small', title: '設計書・解説・採点講評も含めて表示', onclick: () => setMode('all') }, '全ページ'),
  };
  const bar = h('div', { class: 'card stack model-answer-bar' },
    h('div', { class: 'row' }, prev, select, next),
    h('div', { class: 'row between' }, h('div', { class: 'row' }, modeBtns.answer, modeBtns.all), progress));
  const body = h('div', { class: 'stack' });
  add(main, bar, body);

  function options() {
    fill(select, items.map((it, i) => h('option', { value: i },
      `${read.has(it.id) ? '✓ ' : ''}${it.label} ${it.title_ocr}`)));
    select.value = String(idx);
    progress.textContent = `読了 ${items.filter(it => read.has(it.id)).length} / ${items.length}問`;
  }

  function setMode(m) { mode = m; store.set(`study:${cid}:model-answers:mode`, m); show(idx, { keepScroll: true }); }

  function show(n, { keepScroll = false } = {}) {
    idx = Math.max(0, Math.min(items.length - 1, n));
    const it = items[idx];
    const m = it.material;
    store.set(`study:${cid}:model-answers:last`, it.id);
    history.replaceState({}, '', `${location.pathname}?item=${encodeURIComponent(it.id)}`);
    prev.disabled = idx === 0;
    next.disabled = idx === items.length - 1;
    // 論文例ページを検出できない資料は全ページで出す
    const answerOnly = mode === 'answer' && m.answer_pages.length > 0;
    for (const [k, b] of Object.entries(modeBtns)) b.classList.toggle('primary', k === (answerOnly ? 'answer' : 'all'));
    const pages = answerOnly ? m.answer_pages : Array.from({ length: m.pages }, (_, i) => i + 1);
    options();

    const lim = it.limits || {};
    const done = h('input', { type: 'checkbox', checked: read.has(it.id), onchange: (ev) => {
      if (ev.target.checked) read.add(it.id); else read.delete(it.id);
      store.set(readKey, [...read]);
      options();
    } });
    fill(body,
      h('div', { class: 'card' },
        h('div', { class: 'row between' }, h('h2', { style: { margin: 0 } }, `${it.label} ${it.title_ocr}`),
          h('label', { class: 'row small' }, done, '読了')),
        h('p', { class: 'small muted' }, '字数: ', KEYS.filter(k => lim[k]).map(k => `設問${k} ${limText(lim[k])}`).join(' ／ ')),
        h('details', { class: 'fold', open: true }, h('summary', null, '設問（ア・イ・ウ）'),
          KEYS.map(k => setsumonFigure(it, k))),
        it.intent || it.comment || it.comment_common ? h('details', { class: 'fold ipa-review', open: true, style: { marginTop: '8px' } },
          h('summary', null, '出題趣旨・採点講評（IPA公式）'),
          official('出題趣旨', it.intent),
          official('採点講評（この問）', it.comment),
          official('採点講評（全問共通）', it.comment_common),
          it.comment_source ? h('a', { class: 'small', href: it.comment_source.url, target: '_blank', rel: 'noopener' }, '採点講評PDF（IPA）') : null) : null),
      h('div', { class: 'card stack' },
        h('div', { class: 'row between' },
          h('div', null, badge('publisher', '出版社'), ' ',
            h('b', null, answerOnly ? `論文例（${pages.length}ページ）` : `解答・解説 全${m.pages}ページ`),
            h('span', { class: 'small muted' }, ` ${m.label}（${m.edition}）`)),
          h('a', { class: 'btn small', href: m.pdf_url, target: '_blank', rel: 'noopener' }, 'PDFを開く')),
        mode === 'answer' && !m.answer_pages.length
          ? h('p', { class: 'small muted' }, 'この資料は論文例のページを判別できなかったため、全ページを表示しています。') : null,
        pages.map(p => pageImage(m, p))),
      h('div', { class: 'row', style: { justifyContent: 'center' } },
        h('button', { class: 'btn', disabled: idx === 0, onclick: () => show(idx - 1) }, '← 前の問'),
        h('button', { class: 'btn primary', disabled: idx === items.length - 1, onclick: () => {
          read.add(it.id); store.set(readKey, [...read]); show(idx + 1);
        } }, '読了にして次の問 →')));
    if (!keepScroll) window.scrollTo(0, 0);
  }

  function onKey(ev) {
    if (ev.target.closest('input, select, textarea') || ev.altKey || ev.ctrlKey || ev.metaKey) return;
    if (ev.key === 'ArrowLeft') show(idx - 1);
    else if (ev.key === 'ArrowRight') show(idx + 1);
  }
  document.addEventListener('keydown', onKey);
  show(idx);
  return () => document.removeEventListener('keydown', onKey);
}

function official(title, text) {
  if (!text) return null;
  return h('div', { class: 'block-official', style: { marginTop: '8px' } },
    h('div', { class: 'row' }, OFFICIAL(), h('b', null, title)),
    h('p', { class: 'small', style: { margin: '6px 0 0', whiteSpace: 'pre-wrap' } }, text));
}

function pageImage(m, p) {
  const error = h('p', { class: 'small', hidden: true, role: 'status' }, `${p}ページを表示できません。PDFを開いてください。`);
  const image = h('img', { src: m.page_url + p, alt: `翔泳社の解答・解説 ${p}ページ`, loading: 'lazy', class: 'reader-page',
    onerror: () => { image.hidden = true; error.hidden = false; } });
  return h('figure', { style: { margin: 0 } }, image, h('figcaption', { class: 'small faint' }, `${p} / ${m.pages}ページ`), error);
}

function limText(l) {
  return l ? `${l.min ? `${l.min}字以上` : ''}${l.max}字以内` : '';
}
