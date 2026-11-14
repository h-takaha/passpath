// トップ: 登録されている資格の一覧。学習状況・最近の学習・次にやることが一目で分かるように。
import { h, add, api, daysAgo, fmtDate, sparkline } from '../core.js';
import { setCrumb } from '../app.js';

export async function homeView(main) {
  setCrumb([]);
  const data = await api('/api/home');
  const total7 = data.study_time.slice(-7).reduce((a, d) => a + d.minutes, 0);
  add(main, 
    h('div', { class: 'row between', style: { marginBottom: '12px' } },
      h('div', null, h('h1', { style: { margin: 0 } }, '学習中の資格'),
        h('div', { class: 'muted small' }, `直近7日 ${total7}分`, data.streak ? ` ・ ${data.streak}日連続` : '')),
      h('a', { class: 'btn small ghost', href: '/content', 'data-link': '' }, '教材と出典')),
    h('div', { class: 'grid cols-2' }, data.courses.map(courseCard)),
    data.courses.length === 1 ? h('p', { class: 'faint small', style: { marginTop: '18px' } },
      '資格はコース定義（content/courses）を追加すると、ここに並びます。') : null,
  );
}

function courseCard(c) {
  const p = c.progress;
  const masteredPct = p.pool ? (p.mastered / p.pool) * 100 : 0;
  const seenPct = p.pool ? ((p.seen - p.mastered) / p.pool) * 100 : 0;
  const ago = daysAgo(c.last_studied);
  const lastText = c.last_studied === null ? 'まだ学習していません' : ago === 0 ? '今日学習' : ago === 1 ? '昨日学習' : `${ago}日前に学習`;
  const exam = Object.entries(c.days_to || {}).filter(([, d]) => d >= 0).sort((a, b) => a[1] - b[1])[0];
  return h('a', { class: 'card course-card', href: `/c/${c.id}`, 'data-link': '', style: { color: 'inherit', textDecoration: 'none' } },
    h('div', { class: 'title' },
      h('div', { class: 'abbr' }, c.short_name),
      h('div', { style: { minWidth: 0 } },
        h('div', { style: { fontWeight: 700, fontSize: '1.08rem' } }, c.name),
        h('div', { class: 'muted small' }, c.provider, exam ? ` ・ 科目${exam[0]}群まで${exam[1]}日` : ''))),
    h('div', null,
      h('div', { class: 'row between small muted' },
        h('span', null, `${p.subjects.some(x => x.module !== 'mcq') ? '四択' : '問題'} 定着 ${p.mastered} ／ 着手 ${p.seen} ／ 全 ${p.pool}問`),
        p.due ? h('span', { class: 'badge warn' }, `要復習 ${p.due}`) : null),
      h('div', { class: 'bar', style: { marginTop: '4px' } },
        h('span', { class: 'm', style: { width: `${masteredPct}%` } }), h('span', { class: 's', style: { width: `${seenPct}%` } }))),
    h('div', { class: 'row between' },
      h('div', { class: 'small muted' }, lastText, c.streak > 1 ? ` ・ ${c.streak}日連続` : '', h('br'), `直近7日 ${c.minutes_7d}分`),
      sparkline(c.days_7d)),
    c.resume ? h('div', { class: 'next-box' }, '続きから: ', h('b', null, c.resume.title), ` （${c.resume.cursor + 1}/${c.resume.total}）`) :
      c.next ? h('div', { class: 'next-box' }, '次にやること: ', h('b', null, c.next)) : null,
  );
}
