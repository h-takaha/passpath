// 論述式（essay）: AIに書かせるのではなく、自分で合格水準の論文を書けるようになるための工程。
// テーマ確認 → 設問要求の分析 → 経験の選択 → 構成 → 執筆 → AIフィードバック → 改善
import { h, OFFICIAL, add, api, badge, clear, debounce, fill, fmtDateTime, fmtSec, mdEl, setsumonFigure, toast } from '../core.js';
import { setCrumb, go } from '../app.js';
import { aiChoice, aiPanel, providerSwitch, renderMsg } from '../ai.js';
import { readerMaterial } from '../reader-materials.js';

const STAGE_LABELS = { theme: 'テーマ確認', analysis: '設問要求の分析', experience: '経験の選択', outline: '構成', write: '執筆',
  feedback: 'AIフィードバック', revise: '改善' };
const KEYS = ['ア', 'イ', 'ウ'];

export async function essayListView(main, [cid]) {
  main.className = 'narrow';
  const course = await api(`/api/courses/${cid}`);
  const data = await api(`/api/courses/${cid}/essays`);
  const sub = data.subject;
  setCrumb([{ label: course.course.name, href: `/c/${cid}` }, { label: `${sub.name} 論述` }]);
  add(main, h('h1', null, `${sub.name}（旧${sub.legacy_name}）論述式`),
    h('p', { class: 'small muted' }, `${sub.minutes}分・${sub.questions}問中${sub.answer_count}問。AIは代筆せず、質問と指摘で考えさせるコーチとして働きます。`,
      '自分の経験は「実務経験ストック」に登録しておくと、テーマごとに使える経験を提案できます。'),
    data.items.some(i => i.has_reader_material) ? h('div', { class: 'card row between' },
      h('div', null, h('b', null, '📘 模範解答を通して読む'), h('div', { class: 'small muted' },
        `翔泳社の論文例 ${data.items.filter(i => i.has_reader_material).length}問を、設問と並べて1問ずつ読めます。`)),
      h('a', { class: 'btn primary', href: `/c/${cid}/essays/answers`, 'data-link': '' }, '模範解答を開く')) : null,
    h('div', { class: 'card item-rows' }, data.items.map(i =>
      h('div', { class: 'item-row' },
        h('div', { class: 'grow' }, h('b', null, i.label), ' ', h('span', null, i.title_ocr), h('span', { class: 'faint small' }, '（題名は機械読取）'),
          i.has_reader_material ? h('div', { class: 'small' }, h('span', null, '📘 翔泳社解説あり'), ' ',
            h('a', { href: `/c/${cid}/essays/answers?item=${encodeURIComponent(i.id)}`, 'data-link': '' }, '模範解答を読む')) : null,
          i.essays.map(e => h('div', { class: 'small' }, h('a', { href: `/c/${cid}/essay/${e.id}`, 'data-link': '' },
            `${STAGE_LABELS[e.stage] || '完了'}・${e.chars}字`), h('span', { class: 'faint' }, ` ${fmtDateTime(e.updated_at)}`)))),
        h('button', { class: 'btn small', onclick: async () => {
          const r = await api(`/api/courses/${cid}/essays`, { method: 'POST', body: { item_id: i.id } });
          go(`/c/${cid}/essay/${r.essay_id}`);
        } }, i.essays.length ? '新しく書く' : '始める')))));
}

export async function essayView(main, [cid, eid]) {
  const course = await api(`/api/courses/${cid}`);
  const guide = course.course.essay;  // 資格ごとの論述の観点（立場・つながり・流れ）
  let data = await api(`/api/essays/${eid}`);
  const it = data.item;
  const e = data.essay;
  setCrumb([{ label: course.course.name, href: `/c/${cid}` }, { label: `${it.subject_name} 論述`, href: `/c/${cid}/essays` },
    { label: `${it.exam_label} 問${it.no}` }]);
  let stage = e.stage === 'done' ? 'revise' : e.stage;
  let started = Date.now(), panels = [];
  const status = h('span', { class: 'small faint' });

  const save = debounce(async (extra = {}) => {
    const sec = Math.round((Date.now() - started) / 1000);
    started = Date.now();
    const r = await api(`/api/essays/${eid}`, { method: 'PUT', body: { analysis: e.analysis, outline: e.outline, body: e.body,
      experience_ids: e.experience_ids, stage, elapsed_sec: sec, ...extra } });
    status.textContent = `保存済み ${fmtDateTime(r.saved_at)}`;
  }, 1500);
  const touch = () => { status.textContent = '入力中…'; save(); };

  const ws = h('div', { class: 'workspace', 'data-tab': 'a' });
  const tabs = h('div', { class: 'tabs' },
    h('button', { class: 'btn', onclick: (ev) => tab('q', ev) }, '問題'), h('button', { class: 'btn on', onclick: (ev) => tab('a', ev) }, '作業'));
  function tab(t, ev) { ws.dataset.tab = t; tabs.querySelectorAll('button').forEach(b => b.classList.toggle('on', b === ev.currentTarget)); }
  const lim = it.limits || {};
  const limText = (k) => lim[k] ? `${lim[k].min ? `${lim[k].min}字以上` : ''}${lim[k].max}字以内` : '';

  const problem = h('div', { class: 'pane problem sticky' },
    h('div', { class: 'qhead' }, OFFICIAL(), h('span', null, it.citation)),
    h('div', { class: 'pages' }, it.pages.map((src, k) => h('img', { src, alt: `問題 ${k + 1}ページ（原本）` }))),
    h('p', { class: 'small muted' }, '字数: ', KEYS.filter(k => lim[k]).map(k => `設問${k} ${limText(k)}`).join(' ／ '),
      h('span', { class: 'faint' }, '（過去問の指示。本番の指示を優先）')));
  const work = h('div', { class: 'pane answer' });
  const reference = readerMaterial(it.reader_material);
  ws.append(problem, work);
  add(main, tabs, ws);

  function draw() {
    panels.forEach(p => p.dispose && p.dispose());
    panels = [];
    const idx = Object.keys(STAGE_LABELS).indexOf(stage);
    fill(work, 
      h('div', { class: 'stepper' }, Object.entries(STAGE_LABELS).map(([k, label], i) =>
        h('button', { class: `${k === stage ? 'on' : i < idx ? 'done' : ''}`, onclick: () => { stage = k; save.now(); draw(); } }, `${i + 1}. ${label}`))),
      h('div', { class: 'row between' }, h('h2', { style: { margin: 0 } }, STAGE_LABELS[stage]), status),
      ({ theme, analysis, experience, outline, write, feedback, revise })[stage](),
      reference,
      nextBtn(idx));
  }

  function nextBtn(idx) {
    const keys = Object.keys(STAGE_LABELS);
    if (idx >= keys.length - 1) return null;
    return h('div', { class: 'row', style: { marginTop: '14px' } },
      h('button', { class: 'btn primary', onclick: () => { stage = keys[idx + 1]; save.now(); draw(); window.scrollTo(0, 0); } },
        `次へ: ${STAGE_LABELS[keys[idx + 1]]} →`));
  }

  // 1. テーマ確認
  function theme() {
    return h('div', { class: 'stack' },
      h('p', null, '問題文を読み、何について論じるテーマかをつかみます。問題文の段落ごとの論点と、設問ア・イ・ウで問われていることに印を付けるつもりで読んでください。'),
      h('details', { class: 'fold' }, h('summary', null, '出題趣旨と採点講評（IPA公式）を見る'),
        h('p', { class: 'small muted' }, '本来は試験後に公表される資料です。まず自分でテーマをつかんでから読むと効果的です。'),
        h('div', { class: 'block-official' }, h('div', { class: 'row' }, OFFICIAL(), h('b', null, '出題趣旨')), h('p', { class: 'small' }, it.intent)),
        it.comment ? h('div', { class: 'block-official', style: { marginTop: '8px' } }, h('div', { class: 'row' }, OFFICIAL(), h('b', null, '採点講評（この問）')), h('p', { class: 'small' }, it.comment)) : null,
        it.comment_common ? h('div', { class: 'block-official', style: { marginTop: '8px' } }, h('div', { class: 'row' }, OFFICIAL(), h('b', null, '採点講評（全問共通）')), h('p', { class: 'small' }, it.comment_common)) : null));
  }

  // 2. 設問要求の分析
  function analysis() {
    const p = aiPanel({ course: cid, itemId: it.id, kind: 'essay', thread: data.thread, essayId: Number(eid) });
    panels.push(p);
    return h('div', { class: 'stack' },
      h('p', { class: 'small muted' }, '各設問が「何を」「どの観点で」求めているかを、自分の言葉で箇条書きにします。書き落としがあると、どれだけ書いても評価されません。'),
      KEYS.map(k => [setsumonFigure(it, k), area(`設問${k}が求めていること`, e.analysis, k, 4, guide.analysis_example)]),
      h('button', { class: 'btn', onclick: () => feedbackReq('analysis', p) }, 'AIに分析の漏れを確認してもらう'), p);
  }

  // 3. 経験の選択
  function experience() {
    const box = h('div', { class: 'stack' });
    const sugBox = h('div');
    (async () => {
      const list = await api('/api/ext/st_experience');
      fill(box, 
        list.length ? list.map(x => h('label', { class: 'card tight row', style: { cursor: 'pointer', alignItems: 'flex-start' } },
          h('input', { type: 'checkbox', checked: e.experience_ids.includes(x.id), onchange: (ev) => {
            e.experience_ids = ev.target.checked ? [...new Set([...e.experience_ids, x.id])] : e.experience_ids.filter(i => i !== x.id);
            touch();
          } }),
          h('div', null, h('b', null, `#${x.id} ${x.title}`), ' ', badge('user', '自分の経験'),
            h('div', { class: 'small muted' }, `${x.filled}/12項目 記入`, x.tags ? ` ・ ${x.tags}` : ''),
            h('div', { class: 'small' }, (x.data.org_issue || x.data.background || '').slice(0, 120)))))
          : h('div', { class: 'notice' }, '実務経験がまだ登録されていません。'),
        h('div', { class: 'row' }, h('a', { class: 'btn small', href: `/c/${cid}/x/st_experience`, 'data-link': '' }, '実務経験ストックを開く'),
          list.length ? h('button', { class: 'btn small primary', onclick: suggest }, 'このテーマに使える経験をAIに提案してもらう') : null,
          list.length ? providerSwitch() : null),
        sugBox);
      loadSuggest();
    })();
    async function suggest() {
      try {
        await api(`/api/essays/${eid}/suggest_experiences`, { method: 'POST', body: aiChoice() });
        loadSuggest();
      } catch (err) { toast(err.message); }
    }
    let timer;
    async function loadSuggest() {
      const t = await api(`/api/ai/thread?thread=${encodeURIComponent(data.suggest_thread)}`);
      const last = [...t.messages].reverse().find(m => m.role === 'assistant');
      clear(sugBox);
      clearTimeout(timer);
      if (!last) return;
      if (last.status !== 'done') {
        add(sugBox, renderMsg(last, { retry: suggest }));
        if (last.status === 'pending') timer = setTimeout(loadSuggest, 2500);
        return;
      }
      let res;
      try { res = JSON.parse(last.text); } catch { res = { suggestions: [] }; }
      add(sugBox, h('div', { class: 'block-ai stack' }, h('div', { class: 'row' }, badge('ai', 'AIの提案'),
        h('span', { class: 'small muted' }, '登録済みの経験だけから選んでいます。足りない情報は「不足」として示します。')),
        res.suggestions.length ? res.suggestions.map(s => h('div', null, h('b', null, `#${s.id}`), ` 適合度: ${s.fit || '—'}`,
          h('div', { class: 'small' }, s.reason), s.use_for ? h('div', { class: 'small muted' }, '使いどころ: ', s.use_for) : null,
          s.gaps ? h('div', { class: 'small', style: { color: 'var(--warn)' } }, '不足: ', s.gaps) : null))
          : h('p', { class: 'small' }, res.raw_ok ? '使えそうな経験は見つかりませんでした。' : 'AIの出力を読み取れませんでした。もう一度提案を依頼してください。'),
        res.dropped_unknown ? h('p', { class: 'small faint' }, `登録にない経験を指した提案 ${res.dropped_unknown}件は除外しました。`) : null));
    }
    panels.push({ dispose: () => clearTimeout(timer) });
    return h('div', { class: 'stack' }, h('p', { class: 'small muted' }, '論述に使う自分の経験を選びます。AIが経験を作ることはありません。'), box);
  }

  // 4. 構成
  function outline() {
    const p = aiPanel({ course: cid, itemId: it.id, kind: 'essay', thread: data.thread, essayId: Number(eid) });
    panels.push(p);
    return h('div', { class: 'stack' },
      h('p', { class: 'small muted' }, `段落ごとの見出しと要点を書き、各設問の字数配分を決めます。${guide.flow} のつながりを意識してください。`),
      KEYS.map(k => [setsumonFigure(it, k), area(`設問${k}の構成（${limText(k)}）`, e.outline, k, 6, '1. 見出し：要点\n2. 見出し：要点')]),
      h('button', { class: 'btn', onclick: () => feedbackReq('outline', p) }, 'AIに構成を確認してもらう'), p);
  }

  // 5. 執筆
  function write() {
    const timerEl = h('span', { class: 'timer' });
    let tick;
    const drawTimer = () => {
      if (!e.timer_started_at) { timerEl.textContent = ''; return; }
      const left = 120 * 60 - (Date.now() - new Date(e.timer_started_at)) / 1000;
      timerEl.textContent = left > 0 ? `残り ${fmtSec(left)}` : '時間切れ（120分）';
      timerEl.classList.toggle('low', left < 600);
    };
    if (e.timer_started_at) tick = setInterval(drawTimer, 1000);
    panels.push({ dispose: () => clearInterval(tick) });
    drawTimer();
    const total = h('span', { class: 'small muted' });
    const updTotal = () => { total.textContent = `合計 ${KEYS.reduce((a, k) => a + count(e.body[k]), 0)}字`; };
    updTotal();
    return h('div', { class: 'stack' },
      h('div', { class: 'row between' },
        h('div', { class: 'row' }, h('button', { class: 'btn small', onclick: () => {
          e.timer_started_at = e.timer_started_at ? null : new Date().toISOString();
          save.now({ timer_started_at: e.timer_started_at || '' });
          draw();
        } }, e.timer_started_at ? '本番タイマーを止める' : '本番タイマー（120分）を開始'), timerEl),
        total),
      KEYS.map(k => {
        const ta = h('textarea', { rows: k === 'ア' ? 10 : 18 });
        ta.value = e.body[k] || '';
        const c = h('div', { class: 'counter' });
        const upd = () => {
          const n = count(ta.value), L = lim[k] || {};
          c.textContent = `${n}字 ／ ${limText(k)}`;
          c.className = 'counter ' + (L.max && n > L.max ? 'over' : L.min && n < L.min ? 'under' : n ? 'good' : '');
        };
        ta.addEventListener('input', () => { e.body[k] = ta.value; upd(); updTotal(); touch(); });
        upd();
        return [setsumonFigure(it, k), h('label', { class: 'field' }, h('span', null, `設問${k}`), ta, c)];
      }),
      h('div', { class: 'row' }, h('button', { class: 'btn small', onclick: async () => {
        await save.now();
        await api(`/api/essays/${eid}/versions`, { method: 'POST', body: { note: '手動保存' } });
        toast('版を保存しました');
      } }, '版を保存'), h('span', { class: 'small faint' }, '字数は空白・改行を除いて数えます。')));
  }

  // 6. AIフィードバック
  function feedback() {
    const p = aiPanel({ course: cid, itemId: it.id, kind: 'essay', thread: data.thread, essayId: Number(eid),
      intro: '評価はAIによる推定で、IPAの採点ではありません。代筆はせず、指摘と質問で改善を促します。' });
    panels.push(p);
    const chars = KEYS.reduce((a, k) => a + count(e.body[k]), 0);
    return h('div', { class: 'stack' },
      h('p', { class: 'small muted' }, `観点: 設問要求への回答／${guide.role}の視点／${guide.link}／課題・判断・施策・成果の因果／具体性／本人の判断と行動／設問間の整合／字数。`,
        '出題趣旨と採点講評（IPA公式）を評価の拠り所にします。'),
      h('div', { class: 'row' }, h('button', { class: 'btn primary', disabled: !chars, onclick: () => feedbackReq('write', p) }, `論文（${chars}字）を評価してもらう`), providerSwitch()),
      p);
  }

  // 7. 改善（版の比較）
  function revise() {
    let versions = [];
    const sel = h('select');
    const out = h('div', { class: 'stack' });
    const label = h('label', { class: 'field', style: { display: 'none' } }, h('span', null, '比べる版'), sel);
    (async () => {
      // 画面を開いた後に保存した版も比べられるよう、開くたびに読み直す
      await save.now();
      data = await api(`/api/essays/${eid}`);
      versions = data.versions;
      sel.append(...versions.slice().reverse().map(v => h('option', { value: v.id }, `${fmtDateTime(v.created_at)} ${v.note}`)));
      label.style.display = versions.length ? '' : 'none';
      show();
    })();
    const show = () => {
      const v = versions.find(x => String(x.id) === sel.value);
      clear(out);
      if (!v) return add(out, h('p', { class: 'muted small' }, '保存した版がまだありません。執筆画面の「版を保存」か、AIフィードバックの依頼で版が残ります。'));
      KEYS.forEach(k => add(out, h('div', null, h('h3', null, `設問${k}`, h('span', { class: 'small muted' }, ` ${count(v.body[k])}字 → ${count(e.body[k])}字`)),
        h('div', { class: 'diff small', style: { whiteSpace: 'pre-wrap' } }, diffSentences(v.body[k] || '', e.body[k] || '')))));
    };
    sel.addEventListener('change', show);
    return h('div', { class: 'stack' },
      h('p', { class: 'small muted' }, '指摘を受けて書き直したら、前の版との違いを確かめます（緑: 追加、赤: 削除）。書き直しは「執筆」で行います。'),
      label, out,
      h('button', { class: 'btn', onclick: async () => { stage = 'done'; await save.now(); toast('この論述を完了にしました'); go(`/c/${cid}/essays`); } }, 'この論述を完了にする'));
  }

  function area(label, obj, k, rows, ph) {
    const ta = h('textarea', { rows, placeholder: ph });
    ta.value = obj[k] || '';
    ta.addEventListener('input', () => { obj[k] = ta.value; touch(); });
    return h('label', { class: 'field' }, h('span', null, label), ta);
  }

  async function feedbackReq(st, p) {
    await save.now();
    try {
      await api(`/api/essays/${eid}/feedback`, { method: 'POST', body: { stage: st, ...aiChoice() } });
      p.reload();
      if (st === 'write') { data = await api(`/api/essays/${eid}`); }
    } catch (err) { toast(err.message); }
  }

  draw();
  return () => { save.flush(); panels.forEach(p => p.dispose && p.dispose()); };
}

function count(s) { return [...String(s || '').replace(/\s/g, '')].length; }

// 文単位の差分（LCS）。長文でも軽いように「。」で区切った文を比較する。
function diffSentences(a, b) {
  const split = s => s.split(/(?<=[。．！？\n])/).filter(x => x !== '');
  const A = split(a), B = split(b);
  const n = A.length, m = B.length;
  const L = Array.from({ length: n + 1 }, () => new Int32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) L[i][j] = A[i] === B[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const out = [];
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (A[i] === B[j]) { out.push(document.createTextNode(A[i])); i++; j++; }
    else if (L[i + 1][j] >= L[i][j + 1]) out.push(h('del', null, A[i++]));
    else out.push(h('ins', null, B[j++]));
  }
  while (i < n) out.push(h('del', null, A[i++]));
  while (j < m) out.push(h('ins', null, B[j++]));
  return out;
}
