// 記述式（written）: 問題文から根拠を探し、問われたことを短く正確に答える練習。
// 提出後に公式の解答例（原本）・出題趣旨・採点講評を開示し、AIの講評は推定評価として並べる。
import { h, OFFICIAL, add, api, badge, clear, debounce, fill, fmtDateTime, setsumonFigure, toast } from '../core.js';
import { setCrumb, go } from '../app.js';
import { aiChoice, aiPanel } from '../ai.js';
import { readerMaterial } from '../reader-materials.js';

export async function writtenListView(main, [cid]) {
  main.className = 'narrow';
  const course = await api(`/api/courses/${cid}`);
  const data = await api(`/api/courses/${cid}/written`);
  const sub = data.subject;
  setCrumb([{ label: course.course.name, href: `/c/${cid}` }, { label: `${sub.name} 記述` }]);
  const label = { new: '未着手', draft: '下書き', submitted: '提出済み' };
  add(main, h('h1', null, `${sub.name}（旧${sub.legacy_name}）記述式`),
    h('p', { class: 'small muted' }, `${sub.minutes}分・${sub.questions}問中${sub.answer_count}問解答。目安は1問${Math.round(sub.minutes / sub.answer_count)}分。`,
      '模範解答を覚えるのではなく、問題文から根拠を見つけて、問われたことだけを短く答える練習をします。'),
    h('div', { class: 'card item-rows' }, data.items.map(i =>
      h('div', { class: 'item-row' },
        h('div', { class: 'grow' }, h('a', { href: `/c/${cid}/written/${encodeURIComponent(i.id)}`, 'data-link': '' }, h('b', null, i.label)),
          h('div', { class: 'small muted' }, i.intent.replace(/^(ITストラテジスト|情報処理安全確保支援士|情報セキュリティスペシャリスト)には，?/, '').slice(0, 80), '…'),
          i.has_reader_material ? h('div', { class: 'small' }, '📘 翔泳社解説あり') : null),
        badge(i.status === 'submitted' ? 'ok' : i.status === 'draft' ? 'warn' : 'est', label[i.status])))));
}

export async function writtenView(main, [cid, itemId]) {
  const course = await api(`/api/courses/${cid}`);
  let data = await api(`/api/courses/${cid}/written/${encodeURIComponent(itemId)}`);
  const it = data.item;
  setCrumb([{ label: course.course.name, href: `/c/${cid}` }, { label: `${it.subject_name} 記述`, href: `/c/${cid}/written` },
    { label: `${it.exam_label} ${it.part_label || ""} 問${it.no}` }]);
  const answers = { ...(data.draft?.answers || {}) };
  let started = Date.now(), panel = null;
  const status = h('span', { class: 'small faint' });

  const save = debounce(async () => {
    const sec = Math.round((Date.now() - started) / 1000);
    started = Date.now();
    const r = await api(`/api/courses/${cid}/written/${encodeURIComponent(itemId)}`, { method: 'PUT', body: { answers, elapsed_sec: sec } });
    status.textContent = `保存済み ${fmtDateTime(r.saved_at)}`;
  }, 1200);

  const ws = h('div', { class: 'workspace', 'data-tab': 'q' });
  const tabs = h('div', { class: 'tabs' },
    h('button', { class: 'btn on', onclick: (e) => tab('q', e) }, '問題'), h('button', { class: 'btn', onclick: (e) => tab('a', e) }, '解答'));
  function tab(t, e) { ws.dataset.tab = t; tabs.querySelectorAll('button').forEach(b => b.classList.toggle('on', b === e.currentTarget)); window.scrollTo(0, 0); }

  const problem = h('div', { class: 'pane problem sticky' },
    h('div', { class: 'qhead' }, OFFICIAL(), h('span', null, it.citation)),
    h('div', { class: 'pages' }, it.pages.map((src, k) => h('img', { src, alt: `問題 ${k + 1}ページ（原本）`, loading: k ? 'lazy' : 'eager' }))),
    h('a', { class: 'small faint', href: it.question_source.url, target: '_blank', rel: 'noopener' }, '原本PDF（IPA）'));
  const answerPane = h('div', { class: 'pane answer' });
  ws.append(problem, answerPane);
  add(main, tabs, ws);

  function drawAnswer() {
    if (panel) { panel.dispose(); panel = null; }
    const submitted = !!data.draft?.submitted_at;
    fill(answerPane, 
      h('div', { class: 'row between' }, h('h2', { style: { margin: 0 } }, 'あなたの解答'), status),
      h('p', { class: 'small muted' }, '設問の構成は公式解答例の並びから作っています。字数: ', it.limits_note || '原本の設問を参照', '。'),
      setsumonGroups().map(g => h('div', { class: 'setsumon-group' }, setsumonFigure(it, g.key), g.fields.map(f => fieldInput(f, submitted)))),
      submitted ? null : h('div', { class: 'row' },
        h('button', { class: 'btn primary', onclick: () => submit(true) }, '提出してAIに添削してもらう'),
        h('button', { class: 'btn', onclick: () => submit(false) }, '提出して解答例だけ見る')),
      submitted ? reveal() : null);
  }

  // 設問ごとに、原本の設問（切り抜き）と、その設問の解答欄をまとめる
  function setsumonGroups() {
    const groups = [];
    for (const f of it.fields) {
      const last = groups[groups.length - 1];
      if (last && last.key === f.setsumon) last.fields.push(f);
      else groups.push({ key: f.setsumon, fields: [f] });
    }
    return groups;
  }

  function fieldInput(f, locked) {
    const ta = h('textarea', { rows: 2, value: answers[f.key] || '', disabled: locked, placeholder: '問題文の記述を根拠に、要求されたことだけを書く' });
    ta.value = answers[f.key] || '';
    const counter = h('div', { class: 'counter' });
    const upd = () => {
      const n = [...ta.value.replace(/\s/g, '')].length;
      counter.textContent = f.limit ? `${n} / ${f.limit}字（目安）` : `${n}字`;
      counter.className = 'counter' + (f.limit && n > f.limit ? ' over' : '');
    };
    ta.addEventListener('input', () => { answers[f.key] = ta.value; upd(); status.textContent = '入力中…'; save(); });
    upd();
    return h('label', { class: 'field' }, h('span', null, `設問${f.setsumon}${f.sub}`), ta, counter);
  }

  async function submit(withAi) {
    await save.now();
    await api(`/api/courses/${cid}/written/${encodeURIComponent(itemId)}/submit`, { method: 'POST',
      body: { ai_feedback: withAi, ...aiChoice() } });
    data = await api(`/api/courses/${cid}/written/${encodeURIComponent(itemId)}`);
    Object.assign(it, data.item);
    drawAnswer();
    toast('提出しました。解答例と見比べて自己採点してください。');
  }

  function reveal() {
    const grades = { ...(data.draft?.self_grades || {}) };
    const gradeRow = (f) => h('div', { class: 'row', style: { margin: '4px 0' } }, h('span', { style: { minWidth: '6em' } }, `設問${f.setsumon}${f.sub}`),
      h('div', { class: 'seg' }, [['good', '○ 書けた'], ['partial', '△ 一部'], ['miss', '× 外した']].map(([v, l]) =>
        h('button', { class: grades[f.key] === v ? 'on' : '', onclick: async (e) => {
          grades[f.key] = v;
          e.currentTarget.parentElement.querySelectorAll('button').forEach(b => b.classList.toggle('on', b === e.currentTarget));
          await api(`/api/courses/${cid}/written/${encodeURIComponent(itemId)}/grade`, { method: 'POST', body: { grades } });
        } }, l))));
    panel = aiPanel({ course: cid, itemId, kind: 'written', thread: data.thread,
      intro: 'AIの講評は推定評価です。IPAの採点結果ではありません。図解はAIが公式の解答例をもとに作ったものです。',
      quicks: [['infographic', '図解（Codex）'], ['infographic_elementary', '図解（小学生向け）'],
        ['simpler', 'もっと簡単に'], ['memorize', '覚えるべきこと']] });
    // 保存済みの図解があれば、提出後に AI を呼ばずに出す（無ければ何もしない）
    panel.ask({ quick: 'infographic', cache_only: true });
    return h('div', { class: 'stack', style: { marginTop: '16px' } },
      h('div', { class: 'block-official' }, h('div', { class: 'row' }, OFFICIAL(), h('b', null, '解答例・解答の要点（原本）')),
        h('img', { src: it.answer_image, alt: '公式の解答例（原本）', style: { width: '100%', marginTop: '8px', background: '#fff', filter: 'var(--img-filter)' } }),
        h('a', { class: 'small', href: it.answer_source.url, target: '_blank', rel: 'noopener' }, '解答例PDF（IPA）')),
      h('div', { class: 'block-official' }, h('div', { class: 'row' }, OFFICIAL(), h('b', null, '出題趣旨')), h('p', { class: 'small', style: { margin: '6px 0 0' } }, it.intent)),
      it.comment ? h('div', { class: 'block-official' }, h('div', { class: 'row' }, OFFICIAL(), h('b', null, '採点講評')),
        h('p', { class: 'small', style: { margin: '6px 0 0' } }, it.comment),
        it.comment_source ? h('a', { class: 'small', href: it.comment_source.url, target: '_blank', rel: 'noopener' }, '採点講評PDF（IPA）') : null) : null,
      readerMaterial(it.reader_material),
      h('div', { class: 'card' }, h('h3', null, '自己採点（解答例と見比べて）'), it.fields.map(gradeRow),
        h('p', { class: 'small muted', style: { margin: '6px 0 0' } }, '自己採点は復習の時期の判断に使います。')),
      panel,
      h('button', { class: 'btn', onclick: async () => {
        await api(`/api/courses/${cid}/written/${encodeURIComponent(itemId)}/retry`, { method: 'POST' });
        go(location.pathname, { replace: true });
      } }, 'この問題をもう一度解く'));
  }

  drawAnswer();
  return () => { save.flush(); if (panel) panel.dispose(); };
}
