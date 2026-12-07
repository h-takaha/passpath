// 問題演習プレイヤー（今日の学習・演習・復習・模擬試験）。
// 流れ: 読む → 回答する（自信度つき）→ 判定と理解（公式正答・誤答原因・AI家庭教師）→ 次へ。
// 1問ごとにサーバーへ保存するので、閉じても次回は同じ問題から再開できる。
import { h, SOURCE_BADGE, add, api, badge, clear, fill, fmtSec, prefs, subjectLabel, toast } from '../core.js';
import { setCrumb, go } from '../app.js';
import { aiPanel, QUICKS_MCQ } from '../ai.js';

const CAUSES = [['knowledge', '知識不足'], ['confusion', '用語の混同'], ['misread', '読み違い'], ['elimination', '消去法ミス'], ['careless', 'うっかり']];
const CONF = [[1, '自信なし'], [2, 'まあまあ'], [3, '自信あり']];
const KEYMAP = { '1': 'ア', '2': 'イ', '3': 'ウ', '4': 'エ', a: 'ア', b: 'イ', c: 'ウ', d: 'エ' };
// 生成問題（mcqx）: 本文テキスト・選択肢数可変・複数選択。回答は "B,D" のような文字列で、正答と完全一致で正解
const isX = (it) => it.format === 'mcqx';
const keysOf = (v) => (v ? String(v).split(',') : []);
const quicksFor = (it) => (isX(it) ? QUICKS_MCQ.filter(([q]) => !q.startsWith('infographic')) : QUICKS_MCQ);

export async function playerView(main, [cid, sid]) {
  main.className = 'narrow';
  let s = await api(`/api/sessions/${sid}`);
  const course = await api(`/api/courses/${cid}`);
  setCrumb([{ label: course.course.name, href: `/c/${cid}` }, { label: s.title }]);
  const mock = s.mode === 'mock';
  let idx = Math.min(s.cursor || 0, s.items.length - 1);
  if (!mock && !s.finished_at) {
    // 再開時は「まだ答えていない最初の問題」へ
    const firstOpen = s.items.findIndex(i => !i.response);
    if (firstOpen >= 0 && s.items[idx]?.response) idx = firstOpen;
  }
  let confidence = 2, shownAt = Date.now(), panel = null, sel = new Set();
  let elapsed = s.elapsed_sec || 0, tick = null, lastSync = Date.now();
  const root = h('div', { class: 'player' });
  add(main, root);

  function current() { return s.items[idx]; }

  async function refresh() { s = await api(`/api/sessions/${sid}`); }

  function draw() {
    if (panel) { panel.dispose(); panel = null; }
    clear(root);
    if (s.finished_at) return drawSummary();
    const it = current();
    shownAt = Date.now();
    confidence = 2;
    const resp = it.response;
    const answered = !mock && resp && resp.correct !== undefined;
    const x = isX(it), multi = x && it.select > 1;
    sel = new Set(multi && resp ? keysOf(resp.choice) : []);
    const fieldNote = it.field_provenance === 'generated' ? '生成時に割り当てた出題範囲' : 'AIによる推定分類';

    // 見出し
    add(root,
      h('div', { class: 'row between' },
        h('div', { class: 'small muted' }, `${idx + 1} / ${s.items.length}`),
        mock ? h('div', { class: 'timer', id: 'timer' }) : null),
      dots(),
      h('div', { class: 'qhead' },
        SOURCE_BADGE(it),
        h('span', null, it.citation),
        h('span', { class: 'chip' }, subjectLabel(it.subject_name, it.legacy_name)),
        it.topic && !mock ? h('span', { class: 'chip', title: `分野: ${it.field_name}（${fieldNote}）` }, it.topic) : null,
        it.reason && !mock ? h('span', { class: 'reason' }, it.reason) : null),
      questionBody(it),
    );

    // 回答
    const ans = keysOf(it.answer), mine = keysOf(resp && resp.choice);
    const choiceBtns = it.choices.map((ch, k) => {
      let cls = x ? 'choice textual' : 'choice';
      if (answered) {
        if (ans.includes(ch)) cls += ' correct';
        else if (mine.includes(ch)) cls += ' wrong';
      } else if (multi ? sel.has(ch) : mine.includes(ch)) cls += ' picked';
      const label = x ? [h('b', null, ch), ' ', it.choice_texts[ch]] : ch;
      const onclick = multi ? (e) => toggle(ch, e.currentTarget) : () => answer(ch);
      return h('button', { class: cls, disabled: answered, onclick, 'aria-label': `選択肢${ch}`, 'aria-pressed': multi ? String(sel.has(ch)) : null, title: `キー: ${k + 1}` }, label);
    });
    if (multi) add(root, h('p', { class: 'select-note' }, `${it.select}つ選んでください（全部合って正解）`));
    add(root, h('div', { class: x ? 'choices textual' : 'choices' }, choiceBtns));
    if (multi && !answered) {
      add(root, h('div', { class: 'row', style: { marginTop: '8px' } },
        h('button', { class: 'btn primary', id: 'submit-multi', disabled: sel.size !== it.select, onclick: () => submitMulti() },
          `回答する（${sel.size}/${it.select}）`)));
    }
    if (!answered) {
      add(root, h('div', { class: 'conf' }, '自信度:', h('div', { class: 'seg' }, CONF.map(([v, label]) =>
        h('button', { class: v === confidence ? 'on' : '', 'data-conf': v, onclick: (e) => setConf(v, e.currentTarget.parentElement) }, label))),
      h('span', { class: 'hide-sm faint' }, h('span', { class: 'kbd' }, `1-${it.choices.length}`), multi ? ' 選択 ' : ' 回答 ',
        multi ? [h('span', { class: 'kbd' }, 'Enter'), ' 回答 '] : null, h('span', { class: 'kbd' }, 'Z X C'), ' 自信度 ',
        h('span', { class: 'kbd' }, '←→'), ' 移動')));
    }
    if (answered) drawResult(it, resp);
    if (mock && resp) add(root, h('p', { class: 'small muted', style: { marginTop: '8px' } }, `「${resp.choice}」で回答済み（採点まで正誤は表示しません。選び直せます）`));

    // 移動
    const isLast = idx === s.items.length - 1;
    add(root, h('div', { class: 'navbar' },
      h('button', { class: 'btn', disabled: idx === 0, onclick: () => move(-1) }, '← 前'),
      mock ? h('button', { class: 'btn', onclick: submitMock }, '採点する') : null,
      isLast && !mock ? h('button', { class: 'btn primary', onclick: finish }, '終了して結果を見る')
        : h('button', { class: `btn ${answered ? 'primary' : ''}`, disabled: isLast, onclick: () => move(1) }, answered ? '次へ →（Enter）' : 'スキップ →')));
    if (mock) updateTimer();
  }

  function toggle(ch, btn) {
    const it = current();
    if (sel.has(ch)) sel.delete(ch);
    else if (sel.size < it.select) sel.add(ch);
    else return toast(`${it.select}つまで選べます。外してから選び直してください`);
    if (btn) { btn.classList.toggle('picked', sel.has(ch)); btn.setAttribute('aria-pressed', String(sel.has(ch))); }
    else root.querySelectorAll('.choice').forEach((b, k) => b.classList.toggle('picked', sel.has(it.choices[k])));
    const sb = root.querySelector('#submit-multi');
    if (sb) { sb.disabled = sel.size !== it.select; sb.textContent = `回答する（${sel.size}/${it.select}）`; }
  }

  function submitMulti() {
    const it = current();
    if (sel.size !== it.select) return toast(`${it.select}つ選んでください`);
    answer([...sel].sort().join(','));
  }

  function questionBody(it) {
    if (isX(it)) {
      // 生成問題は本文テキスト（原本は無い）
      return h('div', { class: 'qtext' }, it.stem);
    }
    const view = prefs.get('qview', 'image');
    const img = h('img', { class: 'qimg', src: it.image, alt: `${it.citation}（原本）`, loading: 'eager' });
    const body = h('div');
    const show = (v) => {
      prefs.set('qview', v);
      fill(body, v === 'text'
        ? h('div', null, h('div', { class: 'notice small', style: { marginBottom: '6px' } },
          (it.ocr_engine && it.ocr_engine !== 'windows'
            ? `AI（${it.ocr_engine.split('+').filter((m) => m !== 'windows')
              .map((m) => (m.startsWith('gpt-') ? `Codex ${m}` : `ローカルLLM ${m}`)).join('・')}）による読取りのテキストです`
              + (it.ocr_engine.endsWith('+windows') ? '（一部はOCR）' : '')
            : '機械読取（OCR）のテキストです')
          + '。誤字・表の崩れがあり得ます。正確な問題文は原本画像で確認してください。'),
          h('div', { class: 'ocr-text' }, it.ocr_text))
        : h('a', { class: 'qimg-wrap', style: { display: 'block' }, href: `${it.image}?dpi=300`, target: '_blank', rel: 'noopener',
          title: 'タップで拡大表示（高解像度）' }, img));
      toggle.textContent = v === 'text' ? '原本画像で表示' : 'テキストで表示（機械読取）';
    };
    const toggle = h('button', { class: 'btn small ghost', onclick: () => show(prefs.get('qview', 'image') === 'text' ? 'image' : 'text') });
    show(view);
    return h('div', null, body, h('div', { class: 'row between', style: { marginTop: '4px' } }, toggle,
      h('a', { class: 'small faint', href: `${it.question_source.url}`, target: '_blank', rel: 'noopener', title: `sha256: ${it.question_source.sha256}` }, '原本PDF（IPA）')));
  }

  function setConf(v, seg) {
    confidence = v;
    if (seg) seg.querySelectorAll('button').forEach(b => b.classList.toggle('on', Number(b.dataset.conf) === v));
  }

  async function answer(choice) {
    const it = current();
    if (!mock && it.response && it.response.correct !== undefined) return;
    const elapsed_ms = Date.now() - shownAt;
    try {
      const r = await api(`/api/sessions/${sid}/answer`, { method: 'POST', body: { item_id: it.id, choice, confidence, elapsed_ms } });
      if (mock) {
        it.response = { choice, confidence };
        if (idx < s.items.length - 1) { idx++; return draw(); }
        return draw();
      }
      it.response = { choice, confidence, correct: r.correct, attempt_id: r.attempt_id };
      if (isX(it)) {
        // 選択肢ごとの判断と根拠は回答後にだけ届く
        Object.assign(it, await api(`/api/courses/${cid}/items/${encodeURIComponent(it.id)}?reveal=true`), { response: it.response });
      }
      it.answer = r.answer;
      draw();
      if (panel && isX(it)) {
        // 生成問題は図解の対象外。解説だけ（保存済みは即座に出る）
        await panel.ask({ quick: 'explain', cache_only: !(!r.correct && prefs.get('ai.autoExplain', true)) });
      } else if (panel) {
        // 保存済みの解説はAIを呼ばずに出る。間違えたときは、無ければ作る（以後はそれを再利用する）
        // 「なぜ間違えた？」は自動では頼まない（利用者の希望。必要なときにボタンで頼む）
        const makeExplain = !r.correct && prefs.get('ai.autoExplain', true);
        await panel.ask({ quick: 'explain', cache_only: !makeExplain });
        // 図解は Codex で作る。保存済みならいつでも出し、新しく作るのは設定したときだけ（ChatGPT の利用枠を使うため）
        const makeInfo = !r.correct && prefs.get('ai.autoInfographic', false);
        panel.ask({ quick: 'infographic', cache_only: !makeInfo });
        panel.ask({ quick: 'infographic_elementary', cache_only: true });
      }
    } catch (e) { toast(e.message); }
  }

  function drawResult(it, resp) {
    const ok = resp.correct;
    const x = isX(it);
    add(root, h('div', { class: `result ${ok ? 'ok' : 'ng'}` },
      h('span', { class: 'big' }, ok ? '正解' : '不正解'),
      h('span', null, '正答 ', h('b', null, it.answer), ' ', SOURCE_BADGE(it), ' ',
        h('span', { class: 'small muted' }, x ? 'AI生成。AWS公式ドキュメントと照合し、別のAIが点検' : 'IPA公表の解答例による')),
      h('span', { class: 'spacer' }),
      flagBtn(it, 'favorite', '★ お気に入り'), flagBtn(it, 'retry', '↻ 後で解く')));
    if (x) add(root, rationaleView(it), reportBox(it));
    if (!ok) {
      const causes = h('div', { class: 'row', style: { marginTop: '8px' } }, h('span', { class: 'small muted' }, '間違えた原因は？'),
        CAUSES.map(([k, label]) => h('button', { class: `btn small ${resp.cause === k ? 'on' : ''}`, onclick: async (e) => {
          await api(`/api/attempts/${resp.attempt_id}/cause`, { method: 'POST', body: { cause: k } });
          resp.cause = k;
          causes.querySelectorAll('button').forEach(b => b.classList.toggle('on', b === e.currentTarget));
        } }, label)));
      add(root, causes);
    } else if (resp.confidence === 1) {
      add(root, h('p', { class: 'small muted', style: { marginTop: '6px' } }, '自信がなかったので、2日後にもう一度出題します。'));
    }
    panel = aiPanel({ course: cid, itemId: it.id, kind: 'mcq', explain: true, quicks: quicksFor(it),
      intro: x ? 'この問題と正答はAIが作り、AWS公式ドキュメントとの照合と、別のAIによる点検を経たものです。人は確認していません。本番の問題ではありません。解説もAIによるものです。'
        : 'IPAは午前問題の解説を公表していません。解説はAIによるもので、正答はIPA公式の解答例です。' });
    add(root, panel, h('label', { class: 'small muted row', style: { marginTop: '6px' } },
      h('input', { type: 'checkbox', checked: prefs.get('ai.autoExplain', true), onchange: e => prefs.set('ai.autoExplain', e.target.checked) }),
      '間違えたら自動でAI解説を始める'),
    x ? null : h('label', { class: 'small muted row', style: { marginTop: '2px' } },
      h('input', { type: 'checkbox', checked: prefs.get('ai.autoInfographic', false), onchange: e => prefs.set('ai.autoInfographic', e.target.checked) }),
      '間違えたら図解も作る（Codex の画像生成で2〜10分・ChatGPTの利用枠を使う。作った図解は保存して次から再利用）'));
  }

  // 生成問題の選択肢ごとの判断（主張と理由を分けて持つ）と、正答の根拠
  function rationaleView(it) {
    const ans = keysOf(it.answer);
    return h('div', { class: 'card rationale', style: { marginTop: '10px' } },
      h('table', { class: 'list' }, h('tbody', null, (it.rationale || []).map(r =>
        h('tr', null, h('td', null, h('b', { class: ans.includes(r.key) ? 'ok-text' : '' }, r.key)),
          h('td', null, h('div', null, r.claim), h('div', { class: 'small muted' }, `${r.correct ? '○' : '×'} ${r.reason}`)))))),
      h('div', { class: 'small', style: { marginTop: '6px' } }, '根拠（AWS公式ドキュメント）: ',
        (it.sources || []).map((src, k) => [k ? ' / ' : '', h('a', { href: src.url, target: '_blank', rel: 'noopener' }, src.note || src.url)])));
  }

  // 生成問題の「この問題はおかしい」。理由は求めない。押すと、この中身のままの間は出題されない
  function reportBox(it) {
    const note = h('span', { class: 'small muted' });
    const btn = h('button', { class: `btn small ${it.reported ? 'on' : ''}` });
    const paint = () => {
      btn.textContent = it.reported ? '⚑ 通報済み（取り消す）' : '⚑ この問題はおかしい';
      btn.classList.toggle('on', !!it.reported);
      note.textContent = it.reported ? '出題から外しました。点検をやり直すまで出ません。'
        : '問題文・選択肢・正答に違和感があれば押してください。理由が分からなくても構いません。';
    };
    btn.onclick = async () => {
      try {
        const r = await api(`/api/courses/${cid}/items/${encodeURIComponent(it.id)}/report`, { method: 'POST', body: { value: !it.reported } });
        it.reported = r.reported;
        paint();
        toast(it.reported ? '通報しました。この問題は出題から外れます' : '通報を取り消しました');
      } catch (e) { toast(e.message); }
    };
    paint();
    return h('div', { class: 'row report', style: { marginTop: '8px' } }, btn, note);
  }

  function flagBtn(it, flag, label) {
    const on = !!(it.state && it.state[flag]);
    return h('button', { class: `btn small ${on ? 'on' : ''}`, onclick: async (e) => {
      const v = !(it.state && it.state[flag]);
      await api(`/api/courses/${cid}/items/${encodeURIComponent(it.id)}/flag`, { method: 'POST', body: { flag, value: v } });
      it.state = { ...(it.state || {}), [flag]: v ? 1 : 0 };
      e.currentTarget.classList.toggle('on', v);
      toast(v ? `${label.slice(2)}に追加` : `${label.slice(2)}から外しました`);
    } }, label);
  }

  function dots() {
    return h('div', { class: 'progress-dots' }, s.items.map((it, k) => {
      const r = it.response;
      const cls = [k === idx ? 'cur' : '', r ? (mock ? 'ans' : r.correct ? 'ok' : 'ng') : ''].join(' ');
      return h('i', { class: cls, title: `${k + 1}`, onclick: () => { idx = k; syncCursor(); draw(); } });
    }));
  }

  function move(d) {
    idx = Math.max(0, Math.min(s.items.length - 1, idx + d));
    syncCursor();
    draw();
    window.scrollTo(0, 0);
  }

  function syncCursor() {
    api(`/api/sessions/${sid}/cursor`, { method: 'POST', body: { cursor: idx, elapsed_sec: mock ? Math.round(elapsed) : null } }).catch(() => {});
    lastSync = Date.now();
  }

  async function finish() {
    await api(`/api/sessions/${sid}/finish`, { method: 'POST' });
    await refresh();
    draw();
  }

  async function submitMock(force) {
    const left = s.items.filter(i => !i.response).length;
    if (force !== true && left && !window.confirm(`未回答が${left}問あります。採点しますか？`)) return;
    clearInterval(tick);
    await api(`/api/sessions/${sid}/cursor`, { method: 'POST', body: { cursor: idx, elapsed_sec: Math.round(elapsed) } });
    await finish();
  }

  function updateTimer() {
    const el = document.getElementById('timer');
    if (!el || !s.time_limit_sec) return;
    const left = s.time_limit_sec - elapsed;
    el.textContent = `残り ${fmtSec(left)}`;
    el.classList.toggle('low', left < 300);
  }

  function drawSummary() {
    const r = s.result || {};
    const followup = (s.config && s.config.followup) || [];
    if (mock) {
      // 基準点が無い試験（AWSのスケールスコアなど）は合否の目安を出さない
      const hasPass = r.pass_score !== null && r.pass_score !== undefined;
      const passed = hasPass && r.score >= r.pass_score;
      const generated = s.items.some(i => i.field_provenance === 'generated');
      add(root, h('div', { class: 'card stack' },
        h('h1', null, '模擬試験の結果'),
        h('div', { class: 'stats' }, h('div', { class: 'stat' }, h('b', null, `${r.score}点`), h('span', null, hasPass ? `基準点 ${r.pass_score}点` : '正答率（100点換算）')),
          h('div', { class: 'stat' }, h('b', null, `${r.correct}/${r.total}`), h('span', null, '正解数')),
          h('div', { class: 'stat' }, h('b', null, fmtSec(r.elapsed_sec || 0)), h('span', null, '所要時間'))),
        h('p', null, hasPass ? [passed ? badge('ok', '基準点以上') : badge('ng', '基準点未満'), ' '] : null, h('span', { class: 'small muted' }, r.note)),
        r.by_field && Object.keys(r.by_field).length ? h('div', null, h('h3', null, generated ? '分野別' : '分野別（分類は推定）'),
          Object.entries(r.by_field).sort((a, b) => a[1][0] / a[1][1] - b[1][0] / b[1][1]).map(([f, [ok, n]]) =>
            h('div', { class: 'hbar' }, h('span', null, f), h('div', { class: 'track' }, h('div', { class: `fill ${ok / n < 0.6 ? 'weak' : 'good'}`, style: { width: `${ok / n * 100}%` } })), h('span', { class: 'num small muted' }, `${ok}/${n}`)))) : null));
    } else {
      add(root, h('div', { class: 'card stack' }, h('h1', null, 'おつかれさまでした'),
        h('div', { class: 'stats' }, h('div', { class: 'stat' }, h('b', null, `${r.correct ?? 0}/${r.answered ?? 0}`), h('span', null, '正解 / 回答')),
          h('div', { class: 'stat' }, h('b', null, `${s.items.length}`), h('span', null, '出題'))),
        h('p', { class: 'small muted' }, '間違えた問題・自信がなかった問題は、復習の時期が来たら「今日の学習」に自動で入ります。')));
    }
    const wrong = s.items.filter(i => i.response && (mock ? i.response.choice !== i.answer : !i.response.correct));
    const unanswered = mock ? s.items.filter(i => !i.response) : [];
    add(root, h('div', { class: 'card', style: { marginTop: '12px' } }, h('h3', null, mock ? '間違えた問題・未回答' : '間違えた問題'),
      wrong.length + unanswered.length ? h('table', { class: 'list' }, h('tbody', null, [...wrong, ...unanswered].map(i =>
        h('tr', null, h('td', null, i.citation.replace('出典：', '')), h('td', null, i.topic || ''),
          h('td', null, i.response ? `あなた: ${i.response.choice}` : '未回答', ' / 正答: ', h('b', null, i.answer)),
          h('td', null, h('button', { class: 'btn small', onclick: () => { idx = s.items.indexOf(i); reviewOne(i); } }, '見直す'))))))
        : h('p', { class: 'muted' }, 'ありません。')));
    add(root, h('div', { class: 'row', style: { marginTop: '12px' } },
      followup.map(b => h('a', { class: 'btn primary', href: b.kind === 'written' ? `/c/${cid}/written/${encodeURIComponent(b.item_id)}` :
        b.kind === 'experience' ? `/c/${cid}/x/st_experience` : b.essay_id ? `/c/${cid}/essay/${b.essay_id}` : `/c/${cid}/essays`, 'data-link': '' }, `次: ${b.title}`)),
      h('a', { class: 'btn', href: `/c/${cid}`, 'data-link': '' }, 'ダッシュボードへ')));
  }

  function reviewOne(i) {
    // 終了後の見直し: 公式正答とAI解説だけを表示する
    if (panel) panel.dispose();
    fill(root, h('button', { class: 'btn small', onclick: () => draw() }, '← 結果に戻る'),
      h('div', { class: 'qhead', style: { marginTop: '8px' } }, SOURCE_BADGE(i), h('span', null, i.citation)),
      questionBody(i),
      isX(i) ? h('ol', { class: 'choice-list' }, i.choices.map(ch => h('li', null, h('b', null, ch), ' ', i.choice_texts[ch]))) : null,
      h('div', { class: `result ${i.response && i.response.choice === i.answer ? 'ok' : 'ng'}` },
        h('span', null, 'あなた: ', h('b', null, i.response ? i.response.choice : '未回答'), ' ／ 正答: ', h('b', null, i.answer), ' '), SOURCE_BADGE(i)),
      isX(i) && i.rationale ? rationaleView(i) : null,
      isX(i) ? reportBox(i) : null);
    panel = aiPanel({ course: cid, itemId: i.id, kind: 'mcq', explain: true, quicks: quicksFor(i) });
    add(root, panel);
  }

  function onKey(e) {
    if (e.target.closest('textarea, input') || s.finished_at) return;
    const k = e.key.toLowerCase();
    const it = current();
    if (isX(it)) {
      // 生成問題: 数字キーで選択肢（複数選択は切替）、複数選択は Enter で回答。a〜d は自信度の c と衝突するので使わない
      const answered = !mock && it.response && it.response.correct !== undefined;
      const n = Number(k);
      if (!answered && n >= 1 && n <= it.choices.length) {
        e.preventDefault();
        return it.select > 1 ? toggle(it.choices[n - 1]) : answer(it.choices[n - 1]);
      }
      if (!answered && k === 'enter' && it.select > 1 && sel.size === it.select
          && keysOf(it.response && it.response.choice).join(',') !== [...sel].sort().join(',')) {
        e.preventDefault();
        return submitMulti();
      }
    } else if (KEYMAP[k]) { e.preventDefault(); return answer(KEYMAP[k]); }
    if (k === 'z' || k === 'x' || k === 'c') {
      setConf({ z: 1, x: 2, c: 3 }[k], root.querySelector('.conf .seg'));
    } else if (k === 'arrowright' || (k === 'enter' && current().response)) { e.preventDefault(); if (idx < s.items.length - 1) move(1); else if (!mock) finish(); }
    else if (k === 'arrowleft') move(-1);
  }
  document.addEventListener('keydown', onKey);

  if (mock && !s.finished_at) {
    let last = Date.now();
    tick = setInterval(() => {
      const now = Date.now();
      elapsed += (now - last) / 1000;
      last = now;
      updateTimer();
      if (now - lastSync > 15000) syncCursor();
      if (s.time_limit_sec && elapsed >= s.time_limit_sec) { toast('時間になりました。採点します。'); submitMock(true); }
    }, 1000);
  }
  draw();

  return () => {
    document.removeEventListener('keydown', onKey);
    clearInterval(tick);
    if (panel) panel.dispose();
    if (mock && !s.finished_at) syncCursor();
  };
}
