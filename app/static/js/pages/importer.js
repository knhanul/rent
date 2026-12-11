// 기존 엑셀 장부 가져오기 (미리보기 → 확인 후 등록)

import { api } from '../api.js';
import { $, btn, card, field, fieldHtml, opts, table, toast } from '../ui.js';
import { esc } from '../util.js';
import { pages, refresh } from '../view.js';

function importPage() {
  const kinds = [
    ['rent', '현재 임대 장부'],
    ['rent_history', '과거 임대 장부 (참고 이력)'],
    ['settlement', '이사보증금 정산'],
  ];
  return card(
    '기존 엑셀 가져오기',
    `<div class="notice">트라움 장부 형식은 호실·세입자·계약으로 가져오고, 기존 납부 메모는 원본 참고 이력으로 보존합니다. 정산 장부는 과거 정산 기록으로 보존하며 자동으로 보증금 반환 처리하지 않습니다.</div>
    <form class="form" id="importform">
      ${fieldHtml(field('kind', '자료 유형', 'select', kinds, true), { kind: 'rent' })}
      ${fieldHtml(field('property_id', '건물', 'select', opts('properties', (p) => p.name), true), {})}
      ${fieldHtml(field('sheet', '시트 이름 (비워두면 기본 시트)'), {})}
      ${fieldHtml(field('file', 'Excel 파일', 'file', '.xlsx', true), {})}
      <div class="formfoot"><button class="primary" type="submit">미리보기</button></div>
    </form><div id="importresult"></div>`,
    btn('건물 추가', 'new:properties'),
  );
}

pages.import = { title: '엑셀 가져오기', render: importPage };

document.addEventListener('submit', async (e) => {
  if (e.target.id !== 'importform') return;
  e.preventDefault();
  try {
    const fd = new FormData(e.target);
    fd.set('mode', 'preview');
    const d = await api('/import', 'POST', fd);
    $('#importresult').innerHTML = `<h3>${esc(d.sheet)} · ${d.rows.length}건</h3><p class="muted">시트: ${esc(d.sheets.join(', '))}</p>
      ${table(['호실', '이름 / 기록', '확인 사항'], d.rows.map((r) => [esc(r.room), esc(r.tenant || r.title), esc(r.warnings.join(' / '))]))}
      <div class="actions"><button type="button" class="primary" id="importcommit">검토 후 가져오기</button></div>`;
    $('#importcommit').onclick = async () => {
      if (!confirm('현재 미리보기 자료를 가져오시겠습니까? 실제 계약 및 납부일을 별도로 확인하세요.')) return;
      try {
        fd.set('mode', 'commit');
        const res = await api('/import', 'POST', fd);
        await refresh();
        toast(`${res.created}건 등록, ${res.skipped}건 중복 제외`);
      } catch (err) {
        toast(err.message);
      }
    };
  } catch (err) {
    toast(err.message);
  }
});
