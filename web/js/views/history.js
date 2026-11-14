// 分析と履歴: 何ができるようになり、何がまだ弱いか。量より質（分野別の正答・誤答原因・模試の推移）。
import { h, add, api, badge, fmtDateTime, pct, sparkline } from '../core.js';
import { setCrumb } from '../app.js';
import { hbar } from './course.js';

const STAGES = { theme: 'テーマ確認', analysis: '要求分析', experience: '経験選択', outline: '構成', write: '執筆中',
  feedback: 'フィードバック', revise: '改善中', done: '完了' };

export async function historyView(main, [cid]) {
  const [course, hist] = await Promise.all([api(`/api/courses/${cid}`), api(`/api/courses/${cid}/history?limit=150`)]);
  const d = course.dashboard;
  setCrumb([{ label: course.course.name, href: `/c/${cid}` }, { label: '分析と履歴' }]);
  const total14 = d.study_time.reduce((a, x) => a + x.minutes, 0);

  add(main, h('h1', null, '分析と履歴'),
    h('div', { class: 'grid cols-2' },
      h('div', { class: 'card' }, h('h3', null, '学習時間（直近14日）'), h('div', { class: 'row between' },
        h('div', { class: 'stats' }, h('div', { class: 'stat' }, h('b', null, `${total14}分`), h('span', null, '合計')),
          h('div', { class: 'stat' }, h('b', null, `${d.streak}日`), h('span', null, '連続'))), sparkline(d.study_time))),
      h('div', { class: 'card' }, h('h3', null, '科目別'), d.subjects.map(s => h('div', { class: 'small', style: { padding: '2px 0' } },
        h('b', null, s.name), ' ', s.module === 'mcq'
          ? `着手 ${s.seen}/${s.pool} ・ 定着 ${s.mastered} ・ 要復習 ${s.due} ・ 直近正答率 ${pct(s.accuracy_recent)}`
          : `取り組み ${s.seen}/${s.pool} ・ 完了 ${s.completed}`)),
        h('p', { class: 'small faint', style: { margin: '6px 0 0' } }, `定着 = ${d.criteria.mastered}`))),

    h('div', { class: 'section-title' }, h('h2', null, '分野別の正答状況'), d.fields_estimated === false ? badge('ai', '分野は生成時に割り当てた出題範囲（試験ガイドのタスク）')
      : badge('est', '分類はAIによる推定（IPAは分野を公表していない）')),
    h('div', { class: 'card' }, d.fields.length ? [
      h('div', { class: 'hbar small muted' }, h('span', null, '分野'), h('span', null, '正答率（全回答）'), h('span', { class: 'num' }, '正解/回答')),
      d.fields.map(f => hbar(`${f.name}${f.improving ? ' ↑' : ''}`, f.accuracy, `${f.ok}/${f.n}`, f.weak ? 'weak' : f.accuracy >= 0.8 ? 'good' : ''))]
      : h('p', { class: 'muted small' }, 'まだ回答がありません。')),

    h('div', { class: 'grid cols-2', style: { marginTop: '14px' } },
      h('div', { class: 'card' }, h('h3', null, '間違えた原因（自己申告）'),
        d.causes.length ? d.causes.map(c => hbar(c.label, c.share, `${c.n}回`)) : h('p', { class: 'small muted' }, '不正解のあとに原因を選ぶと、ここに傾向が出ます。')),
      h('div', { class: 'card' }, h('h3', null, '間違いが多い問題'),
        d.trouble_items.length ? h('table', { class: 'list' }, h('tbody', null, d.trouble_items.map(t => h('tr', null,
          h('td', null, t.label), h('td', { class: 'small muted' }, t.topic || ''), h('td', { class: 'num' }, `×${t.wrong}/${t.attempts}`)))))
          : h('p', { class: 'small muted' }, '2回以上間違えた問題はありません。'),
        d.trouble_items.length ? h('a', { class: 'btn small', href: `/c/${cid}/practice?status=past_wrong`, 'data-link': '' }, '過去に間違えた問題を解く') : null)),

    h('div', { class: 'section-title' }, h('h2', null, '模擬試験の推移')),
    h('div', { class: 'card' }, d.mocks.length ? h('table', { class: 'list' },
      h('thead', null, h('tr', null, h('th', null, '日時'), h('th', null, '内容'), h('th', { class: 'num' }, '得点'), h('th', { class: 'num' }, '正解'))),
      h('tbody', null, d.mocks.slice().reverse().map(m => h('tr', null, h('td', null, fmtDateTime(m.finished_at)), h('td', null, m.title),
        h('td', { class: 'num' }, h('b', { style: { color: m.score >= m.pass_score ? 'var(--ok)' : 'var(--ng)' } }, `${m.score}`), ` / 基準${m.pass_score}`),
        h('td', { class: 'num' }, `${m.correct}/${m.total}`))))) : h('p', { class: 'small muted' }, 'まだ模擬試験を受けていません。')),

    h('div', { class: 'section-title' }, h('h2', null, '回答の履歴')),
    h('div', { class: 'card' }, hist.attempts.length ? h('table', { class: 'list' },
      h('thead', null, h('tr', null, h('th', null, '日時'), h('th', null, '問題'), h('th', null, '回答'), h('th', null, '自信'), h('th', null, '原因'))),
      h('tbody', null, hist.attempts.map(a => h('tr', null,
        h('td', { class: 'small' }, fmtDateTime(a.created_at)),
        h('td', null, a.label, h('div', { class: 'small faint' }, a.topic || '')),
        h('td', null, a.mode === 'written' ? '記述（自己採点）' : `${a.choice ?? ''} `, a.correct ? badge('ok', '○') : badge('ng', '×'), a.mode === 'mock' ? ' 模試' : ''),
        h('td', { class: 'small' }, ['', 'なし', 'まあまあ', 'あり'][a.confidence || 0] || ''),
        h('td', { class: 'small' }, a.cause_label))))) : h('p', { class: 'small muted' }, 'まだ回答がありません。')),
    hist.written.length || hist.essays.length ? h('div', { class: 'grid cols-2', style: { marginTop: '14px' } },
      h('div', { class: 'card' }, h('h3', null, '記述の答案'), hist.written.map(w => h('div', { class: 'small' },
        h('a', { href: `/c/${cid}/written/${encodeURIComponent(w.item_id)}`, 'data-link': '' }, w.label), ' ', w.submitted_at ? badge('ok', '提出済み') : badge('warn', '下書き')))),
      h('div', { class: 'card' }, h('h3', null, '論述'), hist.essays.map(e => h('div', { class: 'small' },
        h('a', { href: `/c/${cid}/essay/${e.id}`, 'data-link': '' }, e.label), ` ${STAGES[e.stage] || e.stage}`)))) : null,
  );
}
