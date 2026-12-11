// 호실 목록과 호실 상세(탭)

import { S, active, amount, by, list, tenant, unit } from '../store.js';
import { badge, btn, card, empty, row } from '../ui.js';
import { addDays, esc, money } from '../util.js';
import { pages, roomTabs } from '../view.js';
import { entityList } from './entities.js';

export function roomGrid() {
  return (
    list('properties')
      .slice()
      .reverse()
      .map((p) => {
        const rooms =
          list('units')
            .filter((r) => r.property_id === p.id)
            .sort((a, b) => a.number.localeCompare(b.number, 'ko', { numeric: true }))
            .map((r) => {
              const l = active(r.id);
              const cls = l ? (l.end_date && l.end_date <= addDays(90) ? 'warning' : 'occupied') : 'vacant';
              return `<button class="room ${cls}" data-action="room:${r.id}"><strong>${esc(r.number)}호</strong>
                <span class="muted">${esc(l ? tenant(l.tenant_id)?.name : '공실 / 미등록')}</span>
                <span class="muted">${l ? money(amount(l)) : '—'}</span></button>`;
            })
            .join('') || empty();
        return `<h3>${esc(p.name)}</h3><div class="roomgrid">${rooms}</div>`;
      })
      .join('') || empty('먼저 건물을 등록하세요.')
  );
}

function roomsPage() {
  const settings = list('properties')
    .map((p) => row(p.name, p.address, btn('수정', 'edit:properties:' + p.id)))
    .join('');
  return (
    card('건물 및 호실', roomGrid(), btn('건물 추가', 'new:properties') + btn('호실 추가', 'new:units', 'primary')) +
    card('건물 설정', settings || empty())
  );
}

function roomPage() {
  const r = unit(S.roomId);
  if (!r) return roomsPage();
  const l = active(r.id);
  const tab = roomTabs.find((t) => t.key === S.tab) || roomTabs[0];
  const tabs = roomTabs.map((t) => btn(t.label, 'tab:' + t.key, t.key === tab.key ? 'active' : '')).join('');
  return `${btn('← 호실 목록', 'nav:rooms', 'quiet')}
    <div class="card"><div class="eyebrow">${esc(by('properties', r.property_id)?.name)}</div>
      <h2>${esc(r.number)}호 ${badge(l ? 'active' : 'vacant')}</h2>
      <div class="muted">${esc(l ? tenant(l.tenant_id)?.name : '활성 계약 없음')} · ${l ? money(amount(l)) : '—'}</div></div>
    <div class="tabs">${tabs}</div>${tab.render(r.id)}`;
}

function summaryTab(unitId) {
  const r = unit(unitId);
  const l = active(unitId);
  const current = l
    ? row(
        tenant(l.tenant_id)?.name || '',
        `${l.start_date || '미확인'} ~ ${l.end_date || '미확인'} · 보증금 ${money(l.deposit)} · 월 ${money(amount(l))}`,
        btn('수정', 'edit:leases:' + l.id) + btn('갱신 기록', 'renew:' + l.id),
      )
    : empty('활성 계약 없음');
  return (
    card('현재 계약', current, btn('계약 추가', 'new:leases:' + unitId)) +
    card('호실 정보', row(r.number + '호', r.note || r.floor || '—', btn('수정', 'edit:units:' + unitId)))
  );
}

pages.rooms = { title: '호실 관리', render: roomsPage };
pages.room = { title: '호실 상세', render: roomPage };

// 탭 순서: 각 모듈이 등록하는 순서와 무관하게 이 목록 순서를 따른다.
export const TAB_ORDER = ['summary', 'leases', 'renewal', 'charges', 'messages', 'photos', 'utilities', 'tasks', 'settlement', 'timeline', 'history'];
export function addRoomTab(tab) {
  roomTabs.push(tab);
  roomTabs.sort((a, b) => TAB_ORDER.indexOf(a.key) - TAB_ORDER.indexOf(b.key));
}

addRoomTab({ key: 'summary', label: '기본정보', render: summaryTab });
addRoomTab({
  key: 'leases',
  label: '계약',
  render: (id) => entityList('leases', list('leases').filter((x) => x.unit_id === id), btn('계약 추가', 'new:leases:' + id)),
});
addRoomTab({
  key: 'tasks',
  label: '시설·일정',
  render: (id) =>
    entityList('tasks', list('tasks').filter((x) => x.unit_id === id), btn('업무 추가', 'new:tasks:' + id) + btn('수리 사진 등록', 'quick:repair:' + id)),
});

