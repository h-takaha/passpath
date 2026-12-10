// ルーターと画面の登録。資格ごとの画面は持たず、コース定義と学習モジュール（mcq / written / essay）
// とコース拡張（例: st_experience）の組み合わせで画面を作る。
import { h, ApiError, add, api, clear, fill } from './core.js';
import { homeView } from './views/home.js';
import { courseView } from './views/course.js';
import { playerView } from './views/player.js';
import { practiceView } from './views/practice.js';
import { mockView } from './views/mock.js';
import { writtenListView, writtenView } from './views/written.js';
import { essayListView, essayView } from './views/essay.js';
import { modelAnswersView } from './views/model-answers.js';
import { historyView } from './views/history.js';
import { contentView } from './views/content.js';
import { experienceView } from './ext/st_experience.js';

// コース拡張: 拡張IDごとに画面とダッシュボードへの入口を登録する
export const EXTENSIONS = {
  st_experience: { title: '実務経験ストック', path: 'x/st_experience', view: experienceView,
    blurb: '論述（B-2）の材料にする自分の経験を登録し、テーマごとに使える経験をAIに提案させる' },
};

const routes = [
  [/^\/$/, () => homeView],
  [/^\/content$/, () => contentView],
  [/^\/c\/([^/]+)$/, () => courseView],
  [/^\/c\/([^/]+)\/s\/(\d+)$/, () => playerView],
  [/^\/c\/([^/]+)\/practice$/, () => practiceView],
  [/^\/c\/([^/]+)\/mock$/, () => mockView],
  [/^\/c\/([^/]+)\/written$/, () => writtenListView],
  [/^\/c\/([^/]+)\/written\/(.+)$/, () => writtenView],
  [/^\/c\/([^/]+)\/essays$/, () => essayListView],
  [/^\/c\/([^/]+)\/essay\/(\d+)$/, () => essayView],
  [/^\/c\/([^/]+)\/essays\/answers$/, () => modelAnswersView],
  [/^\/c\/([^/]+)\/history$/, () => historyView],
  [/^\/c\/([^/]+)\/x\/([a-z_]+)$/, (m) => EXTENSIONS[m[2]]?.view],
];

let cleanup = null;

export function go(path, { replace = false } = {}) {
  if (replace) history.replaceState({}, '', path); else history.pushState({}, '', path);
  render();
}

export function setCrumb(parts) {
  const el = document.getElementById('crumb');
  clear(el);
  parts.forEach((p, i) => {
    if (i) add(el, ' › ');
    add(el, p.href ? h('a', { href: p.href, 'data-link': '' }, p.label) : p.label);
  });
  document.title = parts.length ? `${parts[parts.length - 1].label} — passpath` : 'passpath';
}

async function render() {
  if (cleanup) { try { cleanup(); } catch { /* 前の画面の後始末は失敗しても続行 */ } cleanup = null; }
  const main = document.getElementById('main');
  const path = decodeURI(location.pathname);
  for (const [re, pick] of routes) {
    const m = path.match(re);
    if (!m) continue;
    const view = pick(m);
    if (!view) break;
    clear(main);
    main.className = '';
    window.scrollTo(0, 0);
    try {
      cleanup = (await view(main, m.slice(1).map(decodeURIComponent))) || null;
    } catch (e) {
      console.error(e);
      fill(main, h('div', { class: 'card' }, h('h2', null, '表示できませんでした'),
        h('p', { class: 'muted' }, e instanceof ApiError ? `${e.status}: ${e.message}` : String(e)),
        h('a', { href: '/', 'data-link': '' }, 'トップへ戻る')));
    }
    return;
  }
  fill(main, h('div', { class: 'card' }, h('p', null, 'ページが見つかりません。'), h('a', { href: '/', 'data-link': '' }, 'トップへ')));
}

document.addEventListener('click', (e) => {
  const a = e.target.closest('a[data-link]');
  if (!a || e.metaKey || e.ctrlKey || e.shiftKey || a.target === '_blank') return;
  e.preventDefault();
  go(a.getAttribute('href'));
});
window.addEventListener('popstate', render);
render();

export { api };
