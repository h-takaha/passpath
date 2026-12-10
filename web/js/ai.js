// AI家庭教師パネル（四択・記述・論述で共通）。AIの出力は常に「AI生成」として公式情報と区別して表示する。
import { h, AI, add, api, clear, fmtDateTime, mdEl, prefs, toast } from './core.js';
import { renderInfographic } from './infographic.js';

export const QUICKS_MCQ = [
  ['infographic', '図解（Codex）'], ['infographic_elementary', '図解（小学生向け）'], ['simpler', 'もっと簡単に'], ['example', '具体例'], ['why_not', 'なぜこの選択肢はダメ？'], ['diff', '用語の違い'],
  ['memorize', '覚えるべきこと'], ['similar', '類題を1問'], ['mistake', 'なぜ間違えた？'],
];
const isInfographic = (quick) => quick === 'infographic' || quick === 'infographic_elementary';

// AIへの依頼に付ける推論経路と、Codex のモデル・推論の深さ（未選択ならサーバーの既定）
export function aiChoice() {
  return { provider: prefs.get('ai.provider', 'local'),
    codex_model: prefs.get('ai.codexModel', null), codex_effort: prefs.get('ai.codexEffort', null) };
}

// alwaysCodex: ローカルを選んでいても Codex を使う依頼（図解）がある画面では、Codex の設定を常に出す
export function providerSwitch(onChange, { alwaysCodex = false } = {}) {
  const cur = prefs.get('ai.provider', 'local');
  const picker = codexPicker();
  const showPicker = (id) => { picker.style.display = alwaysCodex || id === 'codex' ? '' : 'none'; };
  const seg = h('div', { class: 'seg', title: 'AIの推論経路' },
    [['local', 'ローカル'], ['codex', 'Codex（高精度）']].map(([id, label]) =>
      h('button', { class: cur === id ? 'on' : '', onclick: (e) => {
        prefs.set('ai.provider', id);
        seg.querySelectorAll('button').forEach(b => b.classList.toggle('on', b === e.currentTarget));
        showPicker(id);
        if (id === 'codex') toast('Codex は ChatGPT アカウントの利用枠を使います（応答に1〜3分）', 3500);
        onChange && onChange(id);
      } }, label)));
  showPicker(cur);
  return h('div', { class: 'row provider-switch' }, seg, picker);
}

let codexModels = null;  // 一覧は画面を開いている間は変わらないので1回だけ取る

// Codex のモデルと推論の深さ。選んだ値は端末に保存し、次から同じものを使う
function codexPicker() {
  const model = h('select', { 'aria-label': 'Codex のモデル', title: 'Codex のモデル' });
  const effort = h('select', { 'aria-label': 'Codex の推論の深さ', title: '推論の深さ（深いほど丁寧だが時間と利用枠を使う）' });
  const box = h('span', { class: 'row codex-picker small' }, model, effort);
  (codexModels ||= api('/api/ai/codex/models')).then((d) => {
    const pick = (id) => d.models.find(m => m.id === id);
    const cur = pick(prefs.get('ai.codexModel', null)) || pick(d.default.model) || d.models[0];
    add(model, d.models.map(m => h('option', { value: m.id, selected: m.id === cur.id }, m.label)));
    const fillEffort = (m, want) => {
      clear(effort);
      const sel = m.efforts.includes(want) ? want
        : m.id === d.default.model && m.efforts.includes(d.default.effort) ? d.default.effort
        : m.efforts.includes(m.default_effort) ? m.default_effort : m.efforts[0];
      add(effort, m.efforts.map(e => h('option', { value: e, selected: e === sel },
        d.effort_labels[e] ? `${e}（${d.effort_labels[e]}）` : e)));
    };
    fillEffort(cur, prefs.get('ai.codexEffort', null));
    model.onchange = () => {
      prefs.set('ai.codexModel', model.value);
      fillEffort(pick(model.value), effort.value);
      prefs.set('ai.codexEffort', effort.value);
    };
    effort.onchange = () => { prefs.set('ai.codexModel', model.value); prefs.set('ai.codexEffort', effort.value); };
  }).catch(() => { codexModels = null; box.style.display = 'none'; });
  return box;
}

/**
 * opts: { course, itemId, kind, thread, essayId, quicks, explain (bool: 「AI解説」ボタンを出す), intro }
 */
export function aiPanel(opts) {
  const thread = opts.thread || `${opts.course}:${opts.itemId}:${opts.kind}`;
  const list = h('div');
  const input = h('textarea', { rows: 2, placeholder: '質問を入力（例: ○○との違いは？）' });
  const sendBtn = h('button', { class: 'btn', onclick: () => ask({ text: input.value }) }, '質問');
  let timer = null, alive = true;

  async function ask(body) {
    if (body.text !== undefined && !body.text.trim()) return;
    sendBtn.disabled = true;
    try {
      await api('/api/ai/ask', { method: 'POST', body: { course: opts.course, item_id: opts.itemId, kind: opts.kind, thread,
        essay_id: opts.essayId, ...aiChoice(), ...body } });
      input.value = '';
      await load();
    } catch (e) { toast(e.message); } finally { sendBtn.disabled = false; }
  }

  // 不要な応答を消す。保存済みの解説なら保存も消え、次に開いても出てこない（頼み直せば作り直す）
  async function remove(m) {
    try {
      await api(`/api/ai/messages/${m.id}`, { method: 'DELETE' });
      toast(m.quick ? '解説を削除しました（保存していた分も削除）' : '応答を削除しました');
      await load();
    } catch (e) { toast(e.message); }
  }

  // 描画済みのメッセージは状態が変わらない限り作り直さない（待機中のポーリングで図を何度も描き直さないため）
  const rendered = new Map();
  // パネルを開く前に出来ていた解説は、前回までに作って保存しておいたもの（今回はAIを呼んでいない）
  const openedAt = Date.now();
  async function load() {
    if (!alive) return;
    const data = await api(`/api/ai/thread?thread=${encodeURIComponent(thread)}`);
    clear(list);
    for (const m of data.messages) {
      const sig = `${m.id}:${m.status}`;
      if (!rendered.has(sig)) {
        rendered.set(sig, renderMsg(m, {
          saved: m.cached || (!!m.quick && m.status === 'done' && new Date(m.finished_at).getTime() < openedAt),
          retry: () => (m.quick ? ask({ quick: m.quick }) : ask({ text: lastUserText(data.messages, m.id) })),
          // 以前の「図で説明」（mermaid）を作り直すときは図解（インフォグラフィック）にする
          regenerate: m.quick ? () => ask({ quick: m.quick === 'diagram' ? 'infographic' : m.quick, force: true }) : null,
          redrawDiagram: opts.kind === 'mcq' ? () => ask({ quick: 'infographic', force: m.quick === 'infographic' }) : null,
          remove: () => remove(m),
        }));
      }
      add(list, rendered.get(sig));
    }
    const pending = data.messages.some(m => m.status === 'pending');
    clearTimeout(timer);
    if (pending) timer = setTimeout(load, 2500);
    return data;
  }

  const panel = h('div', { class: 'card ai-panel' },
    h('div', { class: 'row between' },
      h('div', { class: 'row' }, h('h3', { style: { margin: 0 } }, 'AI家庭教師'), AI()),
      providerSwitch(null, { alwaysCodex: (opts.quicks || []).some(([q]) => isInfographic(q)) })),
    opts.intro ? h('p', { class: 'small muted', style: { margin: '6px 0 0' } }, opts.intro) : null,
    list,
    h('div', { class: 'quick' },
      opts.explain ? h('button', { class: 'btn small primary', onclick: () => ask({ quick: 'explain' }) }, 'AI解説') : null,
      (opts.quicks || []).map(([q, label]) => h('button', { class: 'btn small', onclick: () => ask({ quick: q }) }, label))),
    h('div', { class: 'ask-row' }, input, sendBtn),
    h('p', { class: 'faint small', style: { margin: '6px 0 0' } },
      'AIの説明は公式の解説ではありません。公式の正答・解答例と食い違う場合は公式を正としてください。'));
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) ask({ text: input.value }); });
  load();
  panel.dispose = () => { alive = false; clearTimeout(timer); };
  panel.ask = ask;
  panel.reload = load;
  return panel;
}

function lastUserText(msgs, beforeId) {
  const u = [...msgs].reverse().find(m => m.role === 'user' && m.id < beforeId);
  return u ? u.text : '';
}

export function renderMsg(m, { retry, regenerate, redrawDiagram, saved, remove } = {}) {
  if (m.role === 'user') return h('div', { class: 'ai-msg user' }, h('span', { class: 'bubble' }, m.text));
  if (m.status === 'pending') {
    const wait = isInfographic(m.quick) ? `${m.quick === 'infographic_elementary' ? '図解（小学生向け）' : '図解'}を作っています（Codex の画像生成: 2〜10分。ほかの問題に進んでも続きます）`
      : m.provider === 'codex' ? '考えています…（Codex: 1〜3分）' : '考えています…（ローカルLLM: 10〜60秒）';
    return h('div', { class: 'ai-msg' }, h('div', { class: 'block-ai small' }, h('span', { class: 'spinner' }), ' ', wait));
  }
  if (m.status === 'error') {
    return h('div', { class: 'ai-msg' }, h('div', { class: 'notice small' }, 'AIの応答に失敗しました: ', m.error,
      retry ? h('button', { class: 'btn small', style: { marginLeft: '8px' }, onclick: retry }, '再試行') : null,
      remove ? removeButton(remove) : null));
  }
  const shared = m.provider === 'shared';
  const who = m.provider === 'codex' || shared ? `Codex ${m.model || ''}` : `ローカル ${m.model || ''}`;
  const body = isInfographic(m.quick) ? infographicBody(m.text, regenerate) : mdEl(m.text, 'md', { onDiagramFail: redrawDiagram });
  return h('div', { class: 'ai-msg' }, h('div', { class: 'block-ai' }, body),
    h('div', { class: 'ai-meta row' },
      shared ? h('span', { class: 'badge ai', title: 'ほかの利用者が作って公開した図解です。自分の ChatGPT の利用枠は使っていません' }, '公開図解')
        : saved ? h('span', { class: 'badge saved', title: '前に作った解説を保存しておき、AIを呼ばずに表示しています' }, '保存済み') : null,
      `${shared ? 'AI生成・未確認' : 'AI生成'}（${who.trim()}）・${saved || shared ? '作成 ' : ''}${fmtDateTime(m.finished_at)}`,
      regenerate ? h('button', { class: 'btn small ghost', onclick: regenerate, title: '今選んでいるAI経路で作り直し、保存し直します' }, '作り直す') : null,
      remove ? removeButton(remove) : null));
}

// 削除は押し間違えると作り直しに時間がかかるので、2回押しで確定する（4秒で元に戻る）
function removeButton(remove) {
  let armed = null;
  const btn = h('button', { class: 'btn small ghost', title: 'この応答と直前の質問を消します。保存済みの解説なら保存も消えます',
    onclick: () => {
      if (armed) { clearTimeout(armed); btn.disabled = true; remove(); return; }
      btn.textContent = 'もう一度押すと削除';
      armed = setTimeout(() => { armed = null; btn.textContent = '削除'; }, 4000);
    } }, '削除');
  return btn;
}

// 図解: 画像（Codex の画像生成）を出し、図の中身はテキストでも見られるようにする。
// 画像が作れなかったときは、検証済みの中身を図として描く。以前の形式（中身だけ）もそのまま描く。
// 新しい形式は { memo, image }（memo は何を理解させたいかを書いた「教えるメモ」）。
// 以前の形式 { spec, image } と spec だけのものは、保存済みの表示のために図として描く。
const SHARED_NOTICE = 'この図解は AI が生成したもので、人による確認をしていません。誤りを含む場合があります。正答は公式の解答で確認してください。';

function infographicBody(text, regenerate) {
  let d;
  try { d = JSON.parse(text); } catch { return renderInfographic(text); }
  const content = d.memo || d.spec;
  if (!content) return renderInfographic(d);
  const detail = () => (d.memo ? memoView(d.memo) : renderInfographic(d.spec));
  if (d.image) {
    const src = `/api/ai/images/${encodeURIComponent(d.image)}`;
    return h('div', { class: 'ig-image' },
      d.shared ? h('p', { class: 'notice small ig-shared' }, d.shared.notice || SHARED_NOTICE) : null,
      h('a', { href: src, target: '_blank', rel: 'noopener', title: 'タップで原寸表示' },
        h('img', { src, alt: content.title || '図解', loading: 'lazy' })),
      h('details', { class: 'ig-text' }, h('summary', null, '図解の元にした内容を見る'), detail()));
  }
  return h('div', null,
    h('div', { class: 'notice small' }, d.memo ? '画像を作れなかったため、図解の元にした内容を文章で出しています。'
      : '画像を作れなかったため、図の中身をそのまま描いています。',
      d.image_error ? h('span', { class: 'faint' }, `（${d.image_error.slice(0, 80)}）`) : null,
      regenerate ? h('button', { class: 'btn small', style: { marginLeft: '8px' }, onclick: regenerate }, '画像を作り直す') : null),
    detail());
}

// 教えるメモ: 目標 → 理解してほしいこと → 具体例 → 選択肢ごとの判断（記述式は設問ごとの考え方） → 間違えやすい点
function memoView(m) {
  const sec = (label, body) => h('div', { class: 'memo-sec' }, h('div', { class: 'memo-label' }, label), body);
  return h('div', { class: 'memo' },
    h('b', null, m.title),
    sec('この図解のゴール', h('p', null, m.goal)),
    sec('理解してほしいこと', h('ul', null, (m.core || []).map(c => h('li', null, c)))),
    m.example ? sec('具体例', h('p', null, m.example)) : null,
    (m.options || []).length ? sec(`選択肢の検討（正答 ${m.answer}）`, h('ul', { class: 'memo-options' }, m.options.map(o =>
      h('li', null, h('b', null, o.label), ' ', h('span', { class: `badge ${o.is_answer ? 'ok' : 'ng'}` }, o.is_answer ? '正答' : '正答ではない'),
        h('div', null, h('span', { class: 'muted' }, '主張: '), o.claim),
        h('div', null, h('span', { class: 'muted' }, '理由: '), o.reason),
        o.describes ? h('div', null, h('span', { class: 'muted' }, '実は何の説明か: '), o.describes) : null)))) : null,
    (m.setsumon || []).length ? sec('設問ごとの考え方（要点は公式の解答例による）', h('ul', { class: 'memo-options' }, m.setsumon.map(q =>
      h('li', null, h('b', null, q.label),
        q.asks ? h('div', null, h('span', { class: 'muted' }, '問われていること: '), q.asks) : null,
        h('div', null, h('span', { class: 'muted' }, '要点: '), q.point),
        q.basis ? h('div', null, h('span', { class: 'muted' }, '根拠: '), q.basis) : null)))) : null,
    (m.pitfalls || []).length ? sec('間違えやすい点', h('ul', null, m.pitfalls.map(p => h('li', null, p)))) : null);
}
