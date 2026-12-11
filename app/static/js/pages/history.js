// 시스템 변경 이력(audit)과 기존 엑셀 참고 이력. 화면을 열 때 따로 받는다.
// (호실별 '업무' 통합 이력은 4단계에서 별도 탭으로 추가한다.)

import { api } from '../api.js';
import { S, cached, owner, unitName } from '../store.js';
import { btn, card, empty, modal, row } from '../ui.js';
import { esc, fmt } from '../util.js';
import { actions, pages } from '../view.js';
import { addRoomTab } from './rooms.js';

const suffix = (unitId) => (unitId ? '?unit_id=' + unitId : '');

async function load(unitId) {
  const [audit, legacy] = await Promise.all([api('/history' + suffix(unitId)), api('/legacy' + suffix(unitId))]);
  S.cache.audit = audit;
  S.cache.legacy = legacy;
}

function historyView() {
  const as = cached('audit') || [];
  const old = cached('legacy') || [];
  const changes = as
    .map((a) =>
      row(`${a.summary} · ${owner(a.user_id)}`, `${fmt(a.created_at)} · ${a.unit_id ? unitName(a.unit_id) : '공통'}`, btn('상세', 'audit:' + a.id)),
    )
    .join('');
  const legacy = old
    .map((a) => row(`${a.sheet} · ${a.row_number}행`, `${a.unit_id ? unitName(a.unit_id) : '호실 미연결'} · 원본 검토용`, btn('열기', 'legacy:' + a.id)))
    .join('');
  return card('변경 이력', `<div class="history">${changes || empty()}</div>`) + card('기존 엑셀 참고 이력', legacy || empty());
}

pages.history = { title: '변경 이력', render: historyView, load: () => load(null) };
addRoomTab({ key: 'history', label: '변경 이력', render: historyView, load });

const json = (v) => `<div class="card"><pre>${esc(JSON.stringify(v, null, 2))}</pre></div>`;
Object.assign(actions, {
  audit: (k) => modal('변경 상세', json((cached('audit') || []).find((a) => a.id === Number(k))?.changes)),
  legacy: (k) => modal('엑셀 원본 참고 기록', json((cached('legacy') || []).find((a) => a.id === Number(k))?.payload)),
});
