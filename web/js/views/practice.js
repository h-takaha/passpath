// 演習の出題条件を選ぶ画面（科目・状態・年度・分野・問数）。条件ごとの該当数をその場で表示する。
import { h, add, api, clear, fill, subjectLabel } from '../core.js';
import { setCrumb, go } from '../app.js';

export async function practiceView(main, [cid]) {
  main.className = 'narrow';
  const q = new URLSearchParams(location.search);
  const course = await api(`/api/courses/${cid}`);
  setCrumb([{ label: course.course.name, href: `/c/${cid}` }, { label: '演習' }]);
  const st = { subject: q.get('subject') || '', status: q.get('status') || 'unseen', exam: '', field: '', count: 10, order: 'random' };
  const box = h('div', { class: 'card stack' });
  add(main, h('h1', null, '演習'), box);

  async function draw() {
    const qs = new URLSearchParams({ ...(st.subject && { subject: st.subject }), ...(st.exam && { exam: st.exam }), ...(st.field && { field: st.field }) });
    const opt = await api(`/api/courses/${cid}/practice/options?${qs}`);
    const cur = opt.statuses.find(s => s.id === st.status);
    fill(box, 
      group('科目', [['', 'すべて'], ...opt.subjects.map(s => [s.id, subjectLabel(s.name, s.legacy_name, '')])], 'subject'),
      h('div', null, h('div', { class: 'small muted' }, '出題する問題'),
        h('div', { class: 'row', style: { marginTop: '4px' } }, opt.statuses.map(s =>
          h('button', { class: `btn small ${st.status === s.id ? 'on' : ''}`, disabled: !s.count && s.id !== st.status,
            onclick: () => { st.status = s.id; draw(); } }, `${s.label} ${s.count}`)))),
      h('div', { class: 'grid cols-2' },
        h('label', { class: 'field' }, h('span', null, '年度'), select(opt.exams.map(e => [e.id, e.label]), 'exam', 'すべての年度')),
        h('label', { class: 'field' }, h('span', null, course.dashboard.fields_estimated === false ? '分野（タスク）' : '分野（推定分類）'), select(opt.fields.map(f => [f.id, f.name]), 'field', 'すべての分野'))),
      h('div', { class: 'row' }, h('span', { class: 'small muted' }, '問数'),
        h('div', { class: 'seg' }, [5, 10, 20, 30].map(n => h('button', { class: st.count === n ? 'on' : '', onclick: () => { st.count = n; draw(); } }, `${n}`))),
        h('span', { class: 'small muted', style: { marginLeft: '12px' } }, '順番'),
        h('div', { class: 'seg' }, [['random', 'ランダム'], ['number', '年度・問番号順']].map(([v, l]) =>
          h('button', { class: st.order === v ? 'on' : '', onclick: () => { st.order = v; draw(); } }, l)))),
      h('button', { class: 'btn primary big', disabled: !cur || !cur.count, onclick: start },
        cur && cur.count ? `${Math.min(st.count, cur.count)}問を始める` : '該当する問題がありません'),
    );
  }

  function group(label, opts, key) {
    return h('div', null, h('div', { class: 'small muted' }, label), h('div', { class: 'seg', style: { marginTop: '4px' } },
      opts.map(([v, l]) => h('button', { class: st[key] === v ? 'on' : '', onclick: () => { st[key] = v; draw(); } }, l))));
  }

  function select(opts, key, all) {
    return h('select', { onchange: (e) => { st[key] = e.target.value; draw(); } },
      h('option', { value: '' }, all), opts.map(([v, l]) => h('option', { value: v, selected: st[key] === v }, l)));
  }

  async function start() {
    const r = await api(`/api/courses/${cid}/practice`, { method: 'POST', body: { ...st, subject: st.subject || null, exam: st.exam || null, field: st.field || null } });
    go(`/c/${cid}/s/${r.session_id}`);
  }

  await draw();
}
