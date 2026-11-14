// 模擬試験の設定。本番と同じ問数・時間（短縮版も可）。実年度セットか年度ミックスかを選ぶ。
import { h, add, api, clear, fill, subjectLabel } from '../core.js';
import { setCrumb, go } from '../app.js';

export async function mockView(main, [cid]) {
  main.className = 'narrow';
  const q = new URLSearchParams(location.search);
  const course = await api(`/api/courses/${cid}`);
  setCrumb([{ label: course.course.name, href: `/c/${cid}` }, { label: '模擬試験' }]);
  const opt = await api(`/api/courses/${cid}/mock/options`);
  const st = { subject: q.get('subject') || opt.mcq_subjects[opt.mcq_subjects.length - 1], source: 'mixed', short: false };
  const box = h('div', { class: 'card stack' });
  add(main, h('h1', null, '模擬試験'), box,
    h('p', { class: 'small muted', style: { marginTop: '10px' } },
      '採点まで正誤は表示しません。時間になると自動で採点します。途中で閉じても残り時間を保って再開できます。模試の回答も復習（SRS）に反映されます。'));

  function draw() {
    const sub = opt.subjects.find(s => s.id === st.subject);
    fill(box, 
      h('div', null, h('div', { class: 'small muted' }, '科目'), h('div', { class: 'seg', style: { marginTop: '4px' } }, opt.subjects.map(s =>
        h('button', { class: st.subject === s.id ? 'on' : '', onclick: () => { st.subject = s.id; st.source = 'mixed'; draw(); } }, subjectLabel(s.name, s.legacy_name, ''))))),
      h('label', { class: 'field' }, h('span', null, '出題'),
        h('select', { onchange: e => { st.source = e.target.value; } },
          h('option', { value: 'mixed' }, sub.exams.length ? '年度ミックス（全年度からランダム）' : '全問題からランダム'),
          sub.exams.map(e => h('option', { value: e.id, selected: st.source === e.id }, `${e.label} の実問題（全${sub.questions}問）`)))),
      h('label', { class: 'row', style: { cursor: 'pointer' } }, h('input', { type: 'checkbox', checked: st.short, onchange: e => { st.short = e.target.checked; draw(); } }),
        '短縮版（約1/3の問数・時間）'),
      h('p', { class: 'small' }, size(sub)),
      h('button', { class: 'btn primary big', onclick: start }, '開始する'));
  }

  // 出題数と時間（サーバーの start_mock と同じ計算）。問題が足りないときは、ある分だけで時間も比例して短くする
  function size(sub) {
    let n = sub.questions, m = sub.minutes;
    if (st.short) { n = Math.max(5, Math.floor(n / 3)); m = Math.max(10, Math.floor(m / 3)); }
    if (st.source === 'mixed' && sub.available < n) {
      if (!sub.available) return '出題できる問題がまだありません。';
      return `確認済みの問題が${sub.available}問のため、${sub.available}問・${Math.max(5, Math.round(m * sub.available / n))}分で出題します（本番は${sub.questions}問・${sub.minutes}分）。`;
    }
    return st.short ? `${n}問・${m}分` : `本番と同じ ${n}問・${m}分`;
  }

  async function start() {
    const r = await api(`/api/courses/${cid}/mock`, { method: 'POST', body: st });
    go(`/c/${cid}/s/${r.session_id}`);
  }
  draw();
}
