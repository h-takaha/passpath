// AI家庭教師パネル（四択・記述・論述で共通）。AIの出力は常に「AI生成」として公式情報と区別して表示する。
import { h, AI, add, api, clear, fmtDateTime, mdEl, prefs, toast } from './core.js';
import { renderInfographic } from './infographic.js';

export const QUICKS_MCQ = [
  ['infographic', '図解（Codex）'], ['simpler', 'もっと簡単に'], ['example', '具体例'], ['why_not', 'なぜこの選択肢はダメ？'], ['diff', '用語の違い'],
  ['memorize', '覚えるべきこと'], ['similar', '類題を1問'], ['mistake', 'なぜ間違えた？'],
];

export function providerSwitch(onChange) {
  const cur = prefs.get('ai.provider', 'local');
  const seg = h('div', { class: 'seg', title: 'AIの推論経路' },
    [['local', 'ローカル'], ['codex', 'Codex（高精度）']].map(([id, label]) =>
      h('button', { class: cur === id ? 'on' : '', onclick: (e) => {
        prefs.set('ai.provider', id);
        seg.querySelectorAll('button').forEach(b => b.classList.toggle('on', b === e.currentTarget));
        if (id === 'codex') toast('Codex は ChatGPT アカウントの利用枠を使います（応答に1〜3分）', 3500);
        onChange && onChange(id);
      } }, label)));
  return seg;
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
        essay_id: opts.essayId, provider: prefs.get('ai.provider', 'local'), ...body } });
      input.value = '';
      await load();
    } catch (e) { toast(e.message); } finally { sendBtn.disabled = false; }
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
      providerSwitch()),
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

export function renderMsg(m, { retry, regenerate, redrawDiagram, saved } = {}) {
  if (m.role === 'user') return h('div', { class: 'ai-msg user' }, h('span', { class: 'bubble' }, m.text));
  if (m.status === 'pending') {
    return h('div', { class: 'ai-msg' }, h('div', { class: 'block-ai small' }, h('span', { class: 'spinner' }), ' 考えています…',
      m.provider === 'codex' ? '（Codex: 1〜3分）' : '（ローカルLLM: 10〜60秒）'));
  }
  if (m.status === 'error') {
    return h('div', { class: 'ai-msg' }, h('div', { class: 'notice small' }, 'AIの応答に失敗しました: ', m.error,
      retry ? h('button', { class: 'btn small', style: { marginLeft: '8px' }, onclick: retry }, '再試行') : null));
  }
  const who = m.provider === 'codex' ? `Codex ${m.model || ''}` : `ローカル ${m.model || ''}`;
  const body = m.quick === 'infographic' ? renderInfographic(m.text) : mdEl(m.text, 'md', { onDiagramFail: redrawDiagram });
  return h('div', { class: 'ai-msg' }, h('div', { class: 'block-ai' }, body),
    h('div', { class: 'ai-meta row' },
      saved ? h('span', { class: 'badge saved', title: '前に作った解説を保存しておき、AIを呼ばずに表示しています' }, '保存済み') : null,
      `AI生成（${who.trim()}）・${saved ? '作成 ' : ''}${fmtDateTime(m.finished_at)}`,
      regenerate ? h('button', { class: 'btn small ghost', onclick: regenerate, title: '今選んでいるAI経路で作り直し、保存し直します' }, '作り直す') : null));
}
