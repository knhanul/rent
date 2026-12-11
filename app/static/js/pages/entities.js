// 일반 장부 항목(건물·호실·세입자·계약·청구·거래·공과금·검침·시설)의 목록과 등록/수정 폼

import { api } from '../api.js';
import { S, active, amount, by, leaseName, list, owner, unitName } from '../store.js';
import { btn, card, choices, empty, field, form, opts, row } from '../ui.js';
import { lab, money, today } from '../util.js';
import { actions, pages, refresh } from '../view.js';

export const names = {
  properties: '건물',
  units: '호실',
  tenants: '세입자',
  leases: '계약',
  charges: '청구',
  transactions: '은행 거래',
  utilities: '공과금',
  readings: '검침',
  utility_bills: '공과금 고지서',
  tasks: '시설·업무',
};

export function fields(k) {
  const f = field;
  const ro = opts('units', (r) => unitName(r.id));
  const le = opts('leases', (r) => leaseName(r.id) + ' / ' + (r.start_date || '미확인'));
  const us = opts('users', (r) => r.display_name);
  return (
    {
      properties: [f('name', '건물 이름', 'text', null, true), f('address', '주소'), f('note', '비고', 'textarea')],
      units: [
        f('property_id', '건물', 'select', opts('properties', (p) => p.name), true),
        f('number', '호실', 'text', null, true),
        f('floor', '층'),
        f('note', '비고', 'textarea'),
      ],
      tenants: [f('name', '이름', 'text', null, true), f('phone', '연락처'), f('note', '비고', 'textarea')],
      leases: [
        f('unit_id', '호실', 'select', ro, true),
        f('tenant_id', '세입자', 'select', opts('tenants', (t) => t.name), true),
        f('start_date', '계약 시작일', 'date'),
        f('end_date', '계약 만기일', 'date'),
        f('deposit', '보증금', 'number'),
        f('rent', '월세', 'number'),
        f('fee', '관리비', 'number'),
        f('agreed_total', '월 납입 합계 (별도 약정 시)', 'number'),
        f('due_day', '납부일 (1~31)', 'number'),
        f('status', '상태', 'select', choices(['active', 'planned', 'ended']), true),
        f('note', '비고', 'textarea'),
      ],
      charges: [
        f('lease_id', '계약', 'select', le, true),
        f('month', '청구월', 'month', null, true),
        f('due_date', '납부일', 'date'),
        f('amount', '청구 금액', 'number', null, true),
        f('note', '비고', 'textarea'),
      ],
      transactions: [
        f('date', '거래일', 'date', null, true),
        f('time', '거래 시각', 'time'),
        f('direction', '구분', 'select', choices(['in', 'out']), true),
        f('amount', '금액', 'number', null, true),
        f('payer', '입금자/거래처'),
        f('category', '분류'),
        f('account', '계좌 별칭'),
        f('note', '비고', 'textarea'),
      ],
      utilities: [
        f('unit_id', '호실', 'select', ro, true),
        f('kind', '종류', 'select', choices(['electric', 'gas', 'water', 'other']), true),
        f('customer_no', '납입자 / 고객번호'),
        f('meter_no', '계량기 번호'),
        f('provider', '공급사'),
        f('payer_name', '납부 명의'),
        f('started_on', '사용 시작일', 'date'),
        f('ended_on', '사용 종료일 (번호 변경 시)', 'date'),
        f('note', '비고', 'textarea'),
      ],
      readings: [
        f('utility_id', '계량기', 'select', opts('utilities', (u) => unitName(u.unit_id) + ' ' + lab(u.kind)), true),
        f('reading_date', '검침일', 'date', null, true),
        f('value', '검침값', 'text', null, true),
        f('unit_label', '단위 (kWh, m³)'),
        f('kind', '검침 구분', 'select', choices(['regular', 'move_in', 'move_out', 'replaced', 'reset'])),
        f('lease_id', '관련 계약 (입주·퇴실)', 'select', le),
        f('note', '비고', 'textarea'),
      ],
      utility_bills: [
        f('utility_id', '공과금', 'select', opts('utilities', (u) => `${unitName(u.unit_id)} ${lab(u.kind)} ${u.customer_no || ''}`), true),
        f('period_start', '청구 기간 시작', 'date'),
        f('period_end', '청구 기간 끝', 'date'),
        f('amount', '청구 금액', 'number'),
        f('due_date', '납부 기한', 'date'),
        f('paid_on', '납부일', 'date'),
        f(
          'transaction_id',
          '납부한 출금 거래 (증빙)',
          'select',
          list('transactions')
            .filter((t) => t.direction === 'out')
            .map((t) => [t.id, `${t.date} ${money(t.amount)} ${t.payer || ''}`]),
        ),
        f('note', '비고', 'textarea'),
      ],
      tasks: [
        f('unit_id', '호실', 'select', ro, true),
        f('title', '업무 제목', 'text', null, true),
        f('kind', '유형', 'select', ['수리', '점검', '입퇴실', '계약', '기타'].map((x) => [x, x]), true),
        f('status', '진행 상태', 'select', choices(['open', 'doing', 'done']), true),
        f('due_date', '예정일', 'date'),
        f('cost', '비용', 'number'),
        f('assigned_to', '담당자', 'select', us),
        f('note', '설명', 'textarea'),
      ],
    }[k] || []
  );
}

function describe(k, r) {
  if (k === 'leases')
    return [leaseName(r.id), `${r.start_date || '미확인'} ~ ${r.end_date || '미확인'} · ${lab(r.status)} · 월 ${money(amount(r))}`];
  if (k === 'tenants') return [r.name, r.phone || '연락처 미등록'];
  if (k === 'tasks')
    return [r.title, `${unitName(r.unit_id)} · ${lab(r.status)} · ${r.due_date || '일정 없음'} · ${owner(r.assigned_to)}`];
  return [r.name || r.title || String(r.id), r.note || ''];
}

export function entityList(k, rs, actions = '') {
  const body =
    rs
      .map((r) => {
        const [title, sub] = describe(k, r);
        const extra =
          k === 'leases' && r.status === 'planned'
            ? btn('활성화', 'activate:' + r.id)
            : k === 'tasks'
              ? btn('연결 자료', `links:task.${r.id}.${r.unit_id}`)
              : '';
        return row(title, sub, btn('수정', 'edit:' + k + ':' + r.id) + extra);
      })
      .join('') || empty();
  return card(names[k] + ' 목록', body, actions);
}

export const entitiesPage = (k) => entityList(k, list(k), btn(names[k] + ' 추가', 'new:' + k, 'primary'));

// seed: 새 기록의 기본값, override: 기존 기록 위에 덮어 보여 줄 값(예: 계약서에서 읽은 값 — 저장은 사용자가 누름)
export function openEntity(k, id, unitId, seed = {}, override = {}) {
  const old = id ? by(k, id) : null;
  const l = unitId ? active(unitId) : null;
  const v = {
    status: k === 'leases' ? 'active' : 'open',
    direction: 'in',
    date: today(),
    reading_date: today(),
    month: S.period,
    unit_id: unitId || '',
    lease_id: l?.id || '',
    ...seed,
    ...old,
    ...override,
  };
  if (k === 'readings' && !old) v.lease_id = seed.lease_id || '';
  form(
    names[k] + (id ? ' 수정' : ' 등록'),
    fields(k),
    v,
    (x) => api('/items/' + k + (id ? '/' + id : ''), id ? 'PUT' : 'POST', x),
    k === 'leases'
      ? '<div class="notice full">계약을 갱신할 때는 기존 계약을 직접 수정하지 말고 갱신 메뉴에서 새 계약을 생성하세요. 신규 계약 등록 전 세입자를 등록해야 합니다.</div>'
      : '',
  );
}

pages.tenants = { title: '세입자 관리', render: () => entitiesPage('tenants') };
pages.leases = { title: '계약 관리', render: () => entitiesPage('leases') };
pages.tasks = { title: '시설 및 일정', render: () => entitiesPage('tasks') };

Object.assign(actions, {
  new: (k, z) => openEntity(k, null, Number(z) || null),
  edit: (k, z) => openEntity(k, Number(z)),
  reading: (k) => openEntity('readings', null, null, { utility_id: Number(k) }),
  activate: async (k) => {
    if (!confirm('예정 계약을 활성화하시겠습니까?')) return;
    await api('/leases/' + k + '/activate', 'POST', {});
    await refresh();
  },
});
