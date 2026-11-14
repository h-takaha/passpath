// コースのダッシュボード。最上部に「今日の学習」。科目カードはモジュール種別（mcq/written/essay）から作る。
import { h, add, api, badge, clear, fill, pct, prefs, toast } from '../core.js';
import { setCrumb, go, EXTENSIONS } from '../app.js';

const MINUTES = [[5, '5分'], [15, '15分'], [30, '30分'], [60, 'しっかり']];

export async function courseView(main, [cid]) {
  const data = await api(`/api/courses/${cid}`);
  const c = data.course;
  setCrumb([{ label: c.name }]);
  const d = data.dashboard;

  const todayBox = h('section', { class: 'card today' });
  add(main, 
    h('div', { class: 'row between', style: { marginBottom: '10px' } },
      h('div', null, h('h1', { style: { margin: 0 } }, c.name), h('div', { class: 'small muted' }, c.edition_note)),
      h('div', { class: 'row' }, c.exam_windows.map(w => windowChip(w, data.today)))),
    data.resume.length ? resumeCard(cid, data.resume) : null,
    todayBox,
    h('div', { class: 'section-title' }, h('h2', null, '科目')),
    h('div', { class: 'grid cols-2' }, c.subjects.map(s => subjectCard(cid, s, d.subjects.find(x => x.id === s.id), data.settings))),
    c.extensions.length ? h('div', { class: 'section-title' }, h('h2', null, `${c.short_name || ''}固有の学習`)) : null,
    h('div', { class: 'grid cols-2' }, c.extensions.map(id => EXTENSIONS[id]).filter(Boolean).map(x =>
      h('a', { class: 'card', href: `/c/${cid}/${x.path}`, 'data-link': '', style: { color: 'inherit', textDecoration: 'none' } },
        h('h3', null, x.title), h('p', { class: 'small muted', style: { margin: 0 } }, x.blurb)))),
    weaknessCard(cid, d),
    h('div', { class: 'section-title' }, h('h2', null, '設定・公式情報')),
    settingsCard(cid, c, data.settings),
  );
  renderToday(todayBox, cid, prefs.get(`minutes.${cid}`, 15));
}

function windowChip(w, today) {
  const days = Math.round((new Date(w.start) - new Date(today)) / 86400000);
  const end = Math.round((new Date(w.end) - new Date(today)) / 86400000);
  const text = days > 0 ? `${w.group}群まで ${days}日` : end >= 0 ? `${w.group}群 実施期間中` : `${w.group}群 終了`;
  return h('span', { class: `badge ${days > 0 && days <= 14 ? 'warn' : 'est'}`, title: `${w.label}: ${w.start}〜${w.end}（IPA公表の実施期間）` }, text);
}

function resumeCard(cid, list) {
  const s = list[0];
  return h('div', { class: 'card tight row between', style: { marginBottom: '12px', borderColor: 'var(--ok)' } },
    h('div', null, h('div', { class: 'small muted' }, '前回の続き'), h('b', null, s.title), ` ${s.cursor + 1}/${s.total}問目から`),
    h('a', { class: 'btn primary', href: `/c/${cid}/s/${s.session_id}`, 'data-link': '' }, '続きから再開'));
}

async function renderToday(box, cid, minutes) {
  fill(box, h('div', { class: 'row between' }, h('h2', { style: { margin: 0 } }, '今日の学習'), h('span', { class: 'spinner' })));
  const plan = await api(`/api/courses/${cid}/plan?minutes=${minutes}`);
  const seg = h('div', { class: 'seg', role: 'group', 'aria-label': '使える時間' }, MINUTES.map(([m, label]) =>
    h('button', { class: plan.minutes === m ? 'on' : '', onclick: () => { prefs.set(`minutes.${cid}`, m); renderToday(box, cid, m); } }, label)));
  fill(box, 
    h('div', { class: 'row between' }, h('h2', { style: { margin: 0 } }, '今日の学習'), seg),
    h('p', { class: 'small muted', style: { margin: '6px 0 0' } }, plan.focus),
    plan.blocks.length ? plan.blocks.map((b, i) => planBlock(cid, b, i === 0)) :
      h('p', { class: 'empty' }, plan.require_infographic === false ? '未回答の問題はありません。復習は「演習」から選べます。'
        : '図解生成済みの未回答問題はありません。図解が増えたら出題します。復習は「演習」から選べます。'),
  );
}

function planBlock(cid, b, first) {
  if (b.kind === 'mcq') {
    const start = async () => {
      const r = await api(`/api/courses/${cid}/plan/start`, { method: 'POST', body: { minutes: prefs.get(`minutes.${cid}`, 15) } });
      go(`/c/${cid}/s/${r.session_id}`);
    };
    return h('div', { class: 'plan-block' },
      h('div', { class: 'row between' },
        h('div', null, h('b', null, b.title), h('span', { class: 'muted small' }, ` 約${b.minutes}分`),
          h('div', { class: 'small muted' }, `${b.require_infographic === false ? '' : '図解生成済み・'}未回答 ${b.items.length}問`)),
        h('button', { class: `btn ${first ? 'primary big' : ''}`, onclick: start }, '始める')),
      h('details', null, h('summary', { class: 'small muted', style: { cursor: 'pointer' } }, '選んだ理由を見る'),
        h('ul', { class: 'plan-items' }, b.items.map(i => h('li', null, h('span', { class: 'why' }, i.label), h('span', null, i.reason))))));
  }
  const href = b.kind === 'written' ? `/c/${cid}/written/${encodeURIComponent(b.item_id)}`
    : b.kind === 'essay' ? (b.essay_id ? `/c/${cid}/essay/${b.essay_id}` : null)
      : b.kind === 'experience' ? `/c/${cid}/x/st_experience` : null;
  const open = async () => {
    if (href) return go(href);
    const r = await api(`/api/courses/${cid}/essays`, { method: 'POST', body: { item_id: b.item_id } });
    go(`/c/${cid}/essay/${r.essay_id}`);
  };
  return h('div', { class: 'plan-block row between' },
    h('div', null, h('b', null, b.title), h('span', { class: 'muted small' }, ` 約${b.minutes}分`), h('div', { class: 'small muted' }, b.reason)),
    h('button', { class: `btn ${first ? 'primary' : ''}`, onclick: open }, '開く'));
}

function subjectCard(cid, s, p, settings) {
  const exempt = s.exemptable && settings.a1_exempt;
  const head = h('div', { class: 'row between' },
    h('div', null, h('h3', { style: { margin: 0 } }, `${s.name}`, s.legacy_name ? h('span', { class: 'muted small' }, ` （旧${s.legacy_name}）`) : null),
      h('div', { class: 'small muted' }, `${s.format}・${s.minutes}分・${s.answer_count === s.questions ? `${s.questions}問` : `${s.questions}問中${s.answer_count}問`}`)),
    exempt ? badge('est', '免除設定中') : null);
  let body, actions;
  if (s.module === 'mcq') {
    const mp = p.pool ? p.mastered / p.pool * 100 : 0, sp = p.pool ? (p.seen - p.mastered) / p.pool * 100 : 0;
    body = [
      h('div', { class: 'stats', style: { margin: '8px 0' } },
        stat(`${p.seen}/${p.pool}`, '着手'), stat(p.mastered, '定着'), stat(p.due, '要復習'),
        stat(pct(p.accuracy_recent), `直近${p.recent_window || 0}回の正答率`)),
      h('div', { class: 'bar' }, h('span', { class: 'm', style: { width: `${mp}%` } }), h('span', { class: 's', style: { width: `${sp}%` } }))];
    actions = [h('a', { class: 'btn small', href: `/c/${cid}/practice?subject=${s.id}`, 'data-link': '' }, '演習'),
      h('a', { class: 'btn small', href: `/c/${cid}/mock?subject=${s.id}`, 'data-link': '' }, '模擬試験')];
  } else {
    const path = s.module === 'written' ? 'written' : 'essays';
    body = [h('div', { class: 'stats', style: { margin: '8px 0' } },
      stat(`${p.seen}/${p.pool}`, '取り組んだ問題'), stat(p.completed, s.module === 'written' ? '提出済み' : 'フィードバック済み'))];
    actions = [h('a', { class: 'btn small', href: `/c/${cid}/${path}`, 'data-link': '' }, s.module === 'written' ? '記述の練習' : '論述の練習'),
      s.module === 'essay' ? h('a', { class: 'btn small', href: `/c/${cid}/essays/answers`, 'data-link': '' }, '模範解答') : null];
  }
  return h('div', { class: 'card' }, head, body, h('div', { class: 'row', style: { marginTop: '10px' } }, actions));
}

function stat(v, label) { return h('div', { class: 'stat' }, h('b', null, String(v ?? '—')), h('span', null, label)); }

function weaknessCard(cid, d) {
  const weak = d.weak_fields, imp = d.improving_fields;
  return h('div', null,
    h('div', { class: 'section-title' }, h('h2', null, '弱点と伸び'), h('a', { class: 'small', href: `/c/${cid}/history`, 'data-link': '' }, '分析と履歴をすべて見る')),
    h('div', { class: 'grid cols-2' },
      h('div', { class: 'card' }, h('h3', null, '苦手な分野 ', d.fields_estimated === false ? null : badge('est', '分類は推定')),
        weak.length ? weak.map(f => hbar(f.name, f.accuracy, `${f.ok}/${f.n}`, 'weak'))
          : h('p', { class: 'small muted' }, `まだ判定できません（各分野${d.criteria.min_attempts}回以上解くと、正答率${Math.round(d.criteria.weak_threshold * 100)}%未満を苦手として表示）`),
        weak.length ? h('a', { class: 'btn small', style: { marginTop: '8px' }, href: `/c/${cid}/practice?status=weak`, 'data-link': '' }, '苦手分野を演習') : null),
      h('div', { class: 'card' }, h('h3', null, '最近伸びた分野'),
        imp.length ? imp.map(f => hbar(f.name, f.recent_accuracy, `${pct(f.prev_accuracy)}→${pct(f.recent_accuracy)}`, 'good'))
          : h('p', { class: 'small muted' }, `直近${d.criteria.recent_days}日とそれ以前を比べ、正答率が15ポイント以上上がった分野を表示します。`),
        d.mocks.length ? h('div', { style: { marginTop: '10px' } }, h('h3', null, '模擬試験'),
          d.mocks.slice(-4).map(m => h('div', { class: 'small' }, `${m.title}: `, h('b', null, `${m.score}点`), ` （基準${m.pass_score}点）`))) : null)));
}

export function hbar(label, value, right, cls = '') {
  return h('div', { class: 'hbar' }, h('span', null, label),
    h('div', { class: 'track' }, h('div', { class: `fill ${cls}`, style: { width: `${Math.round((value || 0) * 100)}%` } })),
    h('span', { class: 'num small muted' }, right));
}

function settingsCard(cid, c, settings) {
  const a1 = c.subjects.find(s => s.exemptable);
  const toggle = a1 ? h('label', { class: 'row', style: { cursor: 'pointer' } },
    h('input', { type: 'checkbox', checked: settings.a1_exempt, onchange: async (e) => {
      await api(`/api/courses/${cid}/settings`, { method: 'PUT', body: { key: 'a1_exempt', value: e.target.checked } });
      toast(e.target.checked ? `${a1.name}を今日の学習から外しました` : `${a1.name}を今日の学習に含めます`);
    } }), `${a1.name}は免除される（今日の学習・弱点分析から外す）`) : null;
  return h('div', { class: 'card stack' }, toggle, a1 ? h('div', { class: 'small muted' }, a1.exemption_note) : null,
    h('div', { class: 'small' }, '公式情報: ', h('a', { href: c.official_url, target: '_blank', rel: 'noopener' }, '試験区分の案内'), ' ・ ',
      h('a', { href: c.past_questions_url, target: '_blank', rel: 'noopener' }, c.past_questions_label || '過去問題（IPA）'), ' ・ ',
      h('a', { href: '/content', 'data-link': '' }, '教材の取込状況と出典')));
}
