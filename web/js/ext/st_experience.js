// ST固有: 実務経験ストック（論述のネタ帳）。ここに登録した経験だけが論述の材料になる。
import { h, add, api, badge, clear, fill, fmtDateTime, toast } from '../core.js';
import { setCrumb } from '../app.js';

export async function experienceView(main, [cid]) {
  main.className = 'narrow';
  const course = await api(`/api/courses/${cid}`);
  setCrumb([{ label: course.course.name, href: `/c/${cid}` }, { label: '実務経験ストック' }]);
  const fields = await api('/api/ext/st_experience/fields');
  const listBox = h('div', { class: 'stack' });
  const editBox = h('div');
  add(main, h('h1', null, '実務経験ストック'),
    h('p', { class: 'small muted' }, '論述（科目B-2）の材料になる、自分の仕事やプロジェクトの経験を登録します。完璧でなくて構いません。',
      'AIは論述テーマごとに「登録済みのどの経験が使えそうか」を提案しますが、登録されていない経験を作ることはありません。'),
    h('div', { class: 'row' }, h('button', { class: 'btn primary', onclick: () => edit(null) }, '＋ 経験を登録')),
    editBox, h('div', { style: { marginTop: '14px' } }, listBox));

  async function loadList() {
    const list = await api('/api/ext/st_experience');
    fill(listBox, list.length ? list.map(x => h('div', { class: 'card' },
      h('div', { class: 'row between' }, h('div', null, h('b', null, `#${x.id} ${x.title}`), ' ', badge('user', '自分の経験')),
        h('button', { class: 'btn small', onclick: () => edit(x) }, '編集')),
      h('div', { class: 'small muted' }, `${x.filled}/${fields.length}項目 ・ 更新 ${fmtDateTime(x.updated_at)}`, x.tags ? ` ・ ${x.tags}` : ''),
      h('div', { class: 'small', style: { marginTop: '4px' } }, x.data.org_issue || x.data.background || '')))
      : h('p', { class: 'empty' }, 'まだ登録がありません。'));
  }

  function edit(x) {
    const data = { ...(x?.data || {}) };
    const title = h('input', { type: 'text', value: x?.title || '', placeholder: '例: 販売管理システム刷新による受注業務改革（2023年）' });
    const tags = h('input', { type: 'text', value: x?.tags || '', placeholder: '例: 基幹システム, DX, 製造業' });
    fill(editBox, h('div', { class: 'card stack', style: { marginTop: '12px', borderColor: 'var(--accent)' } },
      h('h2', null, x ? `#${x.id} を編集` : '経験を登録'),
      h('label', { class: 'field' }, h('span', null, 'タイトル'), title),
      fields.map(f => {
        const ta = h('textarea', { rows: 2 });
        ta.value = data[f.key] || '';
        ta.addEventListener('input', () => { data[f.key] = ta.value; });
        return h('label', { class: 'field' }, h('span', null, f.label), ta);
      }),
      h('label', { class: 'field' }, h('span', null, 'タグ（カンマ区切り）'), tags),
      h('div', { class: 'row' },
        h('button', { class: 'btn primary', onclick: async () => {
          const body = { title: title.value, data, tags: tags.value };
          try {
            if (x) await api(`/api/ext/st_experience/${x.id}`, { method: 'PUT', body });
            else await api('/api/ext/st_experience', { method: 'POST', body });
          } catch (e) { return toast(e.message); }
          toast('保存しました');
          clear(editBox);
          loadList();
        } }, '保存'),
        h('button', { class: 'btn', onclick: () => clear(editBox) }, 'キャンセル'),
        x ? h('button', { class: 'btn ghost', style: { color: 'var(--ng)' }, onclick: async () => {
          if (!window.confirm(`「${x.title}」を削除しますか？`)) return;
          await api(`/api/ext/st_experience/${x.id}`, { method: 'DELETE' });
          clear(editBox);
          loadList();
        } }, '削除') : null)));
    title.focus();
  }

  loadList();
}
