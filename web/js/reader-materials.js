// 読者特典の原本。開いたときだけ1ページずつ表示し、答案やAIの文脈には入れない。
import { h, fill } from './core.js';

export function readerMaterial(material) {
  if (!material) return null;
  let page = 1, loaded = false;
  const body = h('div', { class: 'stack', style: { marginTop: '12px' } });
  const imageBox = h('div');
  const counter = h('span', { class: 'small', 'aria-live': 'polite' });
  const select = h('select', { 'aria-label': '解説のページを選ぶ', onchange: (ev) => show(Number(ev.target.value)) },
    Array.from({ length: material.pages }, (_, i) => h('option', { value: i + 1 }, `${i + 1}ページ`)));
  const prev = h('button', { class: 'btn small', onclick: () => show(page - 1) }, '前のページ');
  const next = h('button', { class: 'btn small', onclick: () => show(page + 1) }, '次のページ');
  function show(n) {
    // 開いた直後の toggle より先にページを選んだ場合も、その選択を1ページ目で上書きしない
    loaded = true;
    page = Math.max(1, Math.min(material.pages, n));
    counter.textContent = `${page} / ${material.pages}ページ`;
    select.value = String(page);
    prev.disabled = page === 1;
    next.disabled = page === material.pages;
    const error = h('p', { class: 'small', hidden: true, role: 'status' }, 'ページを表示できません。PDFを開くか、資料の取り込み状態を確認してください。');
    const image = h('img', { src: material.page_url + page, alt: `翔泳社の解答・解説 ${page}ページ`,
      style: { width: '100%', background: '#fff' }, onerror: () => { image.hidden = true; error.hidden = false; } });
    fill(imageBox, image, error);
  }
  fill(body,
    h('p', { class: 'small muted' }, `${material.label}（${material.edition}）。出版社の解答・解説です。`),
    h('a', { class: 'btn small', href: material.pdf_url, target: '_blank', rel: 'noopener' }, '解答・解説PDFを開く'),
    h('div', { class: 'row' }, prev, counter, next, select,
      material.answer_pages && material.answer_pages.length
        ? h('button', { class: 'btn small', onclick: () => show(material.answer_pages[0]) }, '論文例へ') : null), imageBox);
  return h('details', { class: 'fold reader-material', ontoggle: (ev) => {
    if (ev.currentTarget.open && !loaded) { loaded = true; show(1); }
  } }, h('summary', { style: { scrollMarginTop: '120px' } }, '📘 翔泳社の解答・解説を見る'), body);
}
