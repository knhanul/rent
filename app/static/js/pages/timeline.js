// 호실 통합 업무 이력: 계약·갱신·수납·대화·사진·검침·시설·정산을 날짜순으로 한 곳에서 본다.
// 여러 장부에서 모아 보여 주기만 한다(저장 없음). 시스템 변경 이력은 '변경 이력' 탭에서 따로 본다.

import { api } from '../api.js';
import { S, cached, list, tenant } from '../store.js';
import { btn, card, chip, empty, row } from '../ui.js';
import { addDays, esc, lab, today } from '../util.js';
import { actions, render } from '../view.js';
import { addRoomTab } from './rooms.js';

const KINDS = [
  ['', '전체'],
  ['lease', '계약'],
  ['renewal', '갱신'],
  ['payment', '수납'],
  ['conversation', '대화'],
  ['file', '사진·문서'],
  ['utility', '검침·공과금'],
  ['task', '시설·수리'],
  ['settlement', '정산'],
];
const KIND_NAME = Object.fromEntries(KINDS);
const PERIODS = [
  ['', '전체 기간'],
  ['90', '최근 3개월'],
  ['365', '최근 1년'],
];

const key = (unitId) => 'timeline:' + unitId;
// 필터는 호실을 바꾸면 처음으로
const F = () => (S.tl?.unit === S.roomId ? S.tl : (S.tl = { unit: S.roomId, kind: '', lease: '', tenant: '', period: '' }));

async function load(unitId) {
  S.cache[key(unitId)] = await api(`/units/${unitId}/timeline`);
}

// 연결된 기록 바로 열기
function openBtn(x) {
  const [t, id] = x.ref || [];
  if (t === 'conversation') return btn('보기', 'conv:' + id);
  if (t === 'task') return btn('수정', 'edit:tasks:' + id) + btn('연결 자료', `links:task.${id}.${S.roomId}`);
  if (t === 'settlement') return btn('정산서', 'settlementview:' + id);
  if (t === 'leases') return btn('계약', 'edit:leases:' + id);
  if (t === 'files') return btn('사진 탭', 'tab:photos');
  if (t === 'reading') return btn('검침', 'edit:readings:' + id);
  if (t === 'bill') return btn('고지서', 'edit:utility_bills:' + id);
  return '';
}

function timelineTab(unitId) {
  const f = F();
  const all = cached(key(unitId)) || [];
  const leases = list('leases')
    .filter((l) => l.unit_id === unitId)
    .sort((a, b) => (b.start_date || '').localeCompare(a.start_date || ''));
  const tenantIds = [...new Set(leases.map((l) => l.tenant_id))];
  const tenantLeases = (tid) => leases.filter((l) => l.tenant_id === tid).map((l) => l.id);
  const from = f.period ? addDays(-Number(f.period), today()) : '';
  const shown = all.filter(
    (x) =>
      (!f.kind || x.kind === f.kind) &&
      (!f.lease || x.lease_id === Number(f.lease)) &&
      (!f.tenant || tenantLeases(Number(f.tenant)).includes(x.lease_id)) &&
      (!from || (x.date && x.date >= from)),
  );
  const chips = (items, name, cur) => `<div class="chips">${items.map(([k, t]) => chip(t, `tl:${name}:${k}`, String(cur) === String(k))).join('')}</div>`;
  const leaseChips = leases.length > 1 ? chips([['', '모든 계약'], ...leases.map((l) => [l.id, `${tenant(l.tenant_id)?.name || '?'} ${l.start_date || '?'}~ (${lab(l.status)})`])], 'lease', f.lease) : '';
  const tenantChips = tenantIds.length > 1 ? chips([['', '모든 세입자'], ...tenantIds.map((t) => [t, tenant(t)?.name || '?'])], 'tenant', f.tenant) : '';
  let lastMonth = '';
  const rows = shown
    .map((x) => {
      const m = (x.date || '날짜 미상').slice(0, 7);
      const head = m !== lastMonth ? `<h3 class="bucket">${esc(m)}</h3>` : '';
      lastMonth = m;
      return `${head}<div class="tl tl-${esc(x.kind)}">${row(`${x.date || '날짜 미상'} · ${x.title}`, [KIND_NAME[x.kind], x.sub].filter(Boolean).join(' · '), openBtn(x))}</div>`;
    })
    .join('');
  return card(
    '업무 이력',
    `${chips(KINDS, 'kind', f.kind)}${chips(PERIODS, 'period', f.period)}${leaseChips}${tenantChips}
    <div class="muted">${shown.length}건 / 전체 ${all.length}건 · 계약이 지정되지 않은 기록은 날짜가 계약 기간에 들면 그 계약으로 봅니다.</div>
    ${rows || empty('조건에 맞는 업무 이력이 없습니다.')}`,
    btn('변경 이력(시스템)', 'tab:history'),
  );
}

addRoomTab({ key: 'timeline', label: '업무 이력', render: timelineTab, load });

Object.assign(actions, {
  tl: (k, z) => {
    F()[k] = z || '';
    render();
  },
});
