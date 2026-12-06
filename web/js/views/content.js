// 教材と出典: 取込状況・検証結果・出典台帳。教材の正確性を利用者が確かめられるようにする。
import { h, add, api, badge } from '../core.js';
import { setCrumb } from '../app.js';

const POOL_NAMES = { 'ipa-koudo-am1': '高度試験共通 午前Ⅰ（科目A-1）', 'ipa-st-am2': 'ST 午前Ⅱ（科目A-2）',
  'ipa-st-pm1': 'ST 午後Ⅰ（科目B-1）', 'ipa-st-pm2': 'ST 午後Ⅱ（科目B-2）',
  'ipa-sc-am2': 'SC 午前Ⅱ（科目A-2）', 'ipa-sc-pm': 'SC 午後（科目B）',
  'ipa-sc-pm1': 'SC 午後Ⅰ（令和5年度春期まで・科目Bの練習）', 'ipa-sc-pm2': 'SC 午後Ⅱ（令和5年度春期まで・科目Bの練習）',
  'ipa-es-pm2': 'ES 午後Ⅱ 記述式（令和4年度まで・科目B-1の練習）', 'ipa-es-pm2-essay': 'ES 午後Ⅱ 論述式（科目B-2）',
  'ipa-ap-am': 'AP 午前（科目A）', 'ipa-ap-pm': 'AP 午後（科目B）',
  'aws-saa-gen': 'AWS SAA-C03（AI生成問題）' };
// 高度試験の他の区分（午前Ⅱ・午後Ⅰ・午後Ⅱ）
for (const k of ['sa', 'pm', 'nw', 'es', 'sm', 'au', 'db']) {
  const K = k.toUpperCase();
  POOL_NAMES[`ipa-${k}-am2`] ??= `${K} 午前Ⅱ（科目A-2）`;
  POOL_NAMES[`ipa-${k}-pm1`] ??= `${K} 午後Ⅰ（科目B-1）`;
  POOL_NAMES[`ipa-${k}-pm2`] ??= `${K} 午後Ⅱ（科目B-2）`;
}

export async function contentView(main) {
  main.className = 'narrow';
  setCrumb([{ label: '教材と出典' }]);
  const r = await api('/api/content/report');
  add(main, h('h1', null, '教材と出典'),
    h('div', { class: 'card stack small' },
      h('p', null, '教材はIPAが公開している過去問題・解答例・出題趣旨・採点講評だけを使っています（',
        h('a', { href: 'https://www.ipa.go.jp/shiken/mondai-kaiotu/index.html', target: '_blank', rel: 'noopener' }, 'IPA 過去問題'),
        '）。IPAは出典の明記を条件に、許諾・使用料なしでの利用を認めています。'),
      h('ul', null,
        h('li', null, badge('official', 'IPA公式'), ' 問題は原本PDFの該当範囲をそのまま描画して表示します（問題文・選択肢を書き換えません）。'),
        h('li', null, '原本PDFは取得時の sha256 を台帳に記録し、出典URLと照合できます（全', r.documents, '文書）。'),
        h('li', null, '正答は解答例PDFのテキストから読み取り、問番号で突合しています。テキストを持たない1文書（令和4年度春期 午前Ⅰ解答例）は目視転記し、OCRと照合しています。'),
        h('li', null, '問題の切り分け（問Nの範囲）は全問を目視で確認し、その範囲のハッシュを記録しています。範囲が変われば確認済みは外れます。'),
        h('li', null, badge('est', '推定'), ' 分野の分類はAIによる推定です。', badge('ai', 'AI生成'), ' 解説・講評・類題はAIの出力で、公式情報ではありません。'),
        h('li', null, '「テキストで表示」の問題文は機械読取（OCR）で、誤りを含むことがあります。'),
        h('li', null, badge('ai', 'AI生成・AI確認済み'), ' AWS SAA-C03 の問題は、本番の問題が非公開のためAIで作っています。各問に正答の根拠（AWS公式ドキュメント）を付け、'
          + '根拠ページとの照合と、生成とは別のAIによる点検を記録した問題だけを出題します（人は確認していません）。'
          + '解いていて違和感があれば「この問題はおかしい」を押すと、その問題は出題から外れます。分野（タスク）は生成時に割り当てたもので、推定ではありません。'))),
    r.pools.map(p => h('div', { class: 'card', style: { marginTop: '12px' } },
      h('div', { class: 'row between' }, h('h2', { style: { margin: 0 } }, POOL_NAMES[p.pool] || p.pool),
        h('span', { class: 'small muted' }, p.classified ? `${p.pool === 'aws-saa-gen' ? '分野割当' : '分野推定'} ${p.classified}問` : '')),
      h('table', { class: 'list' }, h('thead', null, h('tr', null, h('th', null, '試験'), h('th', { class: 'num' }, '取込'), h('th', { class: 'num' }, '確認済み'), h('th', null, '状態'))),
        h('tbody', null, p.exams.map(e => h('tr', null, h('td', null, e.exam_label), h('td', { class: 'num' }, e.total),
          h('td', { class: 'num' }, e.verified),
          h('td', null, e.unverified.length ? badge('warn', `未確認 ${e.unverified.length}（出題しない）`) : badge('ok', 'OK'),
            e.inferred ? h('span', { class: 'small faint' }, ` うち見出し補完${e.inferred}（目視確認済み）`) : null))))))));
}
