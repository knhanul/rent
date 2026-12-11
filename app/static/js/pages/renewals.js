// 계약 갱신: 의사·협의 기록(누적), 갱신 계약 확정

import { api } from '../api.js';
import { amount, by, lease, leaseName, list, owner } from '../store.js';
import { badge, btn, card, choices, empty, field, form, opts, row } from '../ui.js';
import { addDays, esc, fmt, lab, money, today } from '../util.js';
import { actions, pages } from '../view.js';
import { addRoomTab } from './rooms.js';
import { fields } from './entities.js';

function renewalList(unitId) {
  const ls = list('leases')
    .filter((l) => (l.status === 'active' || list('renewals').some((r) => r.lease_id === l.id)) && (!unitId || l.unit_id === unitId))
    .sort((a, b) => (a.end_date || '9999').localeCompare(b.end_date || '9999'));
  const items = ls
    .map((l) => {
      const r = list('renewals').find((x) => x.lease_id === l.id);
      const events = list('renewal_events').filter((e) => e.renewal_id === r?.id);
      const buttons =
        (r?.stage !== 'closed' ? btn('의사·협의 기록', 'renew:' + l.id, 'primary') : '') +
        (r?.intent === 'renew' && r.stage !== 'closed' && l.status === 'active' ? btn('갱신 계약 확정', 'confirm:' + r.id) : '') +
        btn('호실 보기', 'room:' + l.unit_id);
      const history = events.length
        ? `<details><summary>협의 이력 ${events.length}건</summary>${events
            .map((e) => row(`${e.event_date} · ${lab(e.intent)} / ${lab(e.stage)}`, `${owner(e.user_id)} · ${e.note}`))
            .join('')}</details>`
        : '';
      return `<div class="card"><div class="listrow"><div><strong>${esc(leaseName(l.id))}</strong>
        <div class="muted">만기 ${fmt(l.end_date)} · 월 ${money(amount(l))}</div></div>
        ${badge(r?.intent || 'unknown', r?.intent === 'renew' ? 'good' : 'warn')}</div>
        <div class="muted">진행: ${esc(lab(r?.stage || 'open'))} · 다음 확인: ${fmt(r?.next_date)}</div>
        <p class="break">${esc(r?.note || '아직 협의 내용이 없습니다.')}</p>
        <div class="actions">${buttons}</div>${history}</div>`;
    })
    .join('');
  return card(
    '갱신 진행 현황',
    `<div class="notice">세입자의 의사와 협의 과정을 각각 기록합니다. 만기일은 법적 통지 기한이 아닌 업무 확인용입니다.</div>${items || empty()}`,
  );
}

function openRenew(leaseId) {
  const l = lease(leaseId);
  const r = list('renewals').find((x) => x.lease_id === leaseId);
  form(
    '갱신 의사 및 협의 기록',
    [
      field('intent', '세입자 의사', 'select', choices(['unknown', 'thinking', 'renew', 'negotiating', 'leave']), true),
      field('stage', '진행 단계', 'select', choices(['open', 'negotiating', 'agreed', 'leave_planned']), true),
      field('contact_date', '의사 확인일', 'date', null, true),
      field('next_date', '다음 확인 예정일', 'date'),
      field('proposed_deposit', '변경 보증금', 'number'),
      field('proposed_rent', '변경 월세', 'number'),
      field('proposed_fee', '변경 관리비', 'number'),
      field('assigned_to', '담당자', 'select', opts('users', (u) => u.display_name)),
      field('note', '협의 및 답변 내용', 'textarea'),
    ],
    {
      intent: 'unknown',
      stage: 'open',
      proposed_deposit: l.deposit,
      proposed_rent: l.rent,
      proposed_fee: l.fee,
      ...r,
      contact_date: today(),
      note: '',
    },
    (x) => api('/renewals', 'POST', { ...x, lease_id: leaseId }),
    `<div class="notice full">${esc(leaseName(leaseId))} · 만기 ${fmt(l.end_date)}<br>매번 저장할 때 새로운 협의 이력이 남습니다.</div>`,
  );
}

function openConfirm(id) {
  const r = by('renewals', id);
  const l = lease(r.lease_id);
  const start = l.end_date ? addDays(1, l.end_date) : '';
  const keys = ['start_date', 'end_date', 'deposit', 'rent', 'fee', 'agreed_total', 'due_day', 'note'];
  form(
    '갱신 계약 확정',
    fields('leases').filter((f) => keys.includes(f.key)),
    {
      start_date: start,
      deposit: r.proposed_deposit ?? l.deposit,
      rent: r.proposed_rent ?? l.rent,
      fee: r.proposed_fee ?? l.fee,
      due_day: l.due_day,
    },
    (x) =>
      api('/renewals/' + id + '/confirm', 'POST', {
        ...x,
        activate_now: !!(x.start_date <= today() && confirm('기존 계약을 종료하고 새 계약을 즉시 활성화하시겠습니까?')),
      }),
    '<div class="notice full">기존 계약은 보존됩니다. 미래 시작일인 경우 예정 계약으로 저장되며 시작일 이후 계약 메뉴에서 활성화할 수 있습니다.</div>',
  );
}

pages.renewals = { title: '계약 갱신', render: () => renewalList() };
addRoomTab({ key: 'renewal', label: '갱신', render: (id) => renewalList(id) });

Object.assign(actions, {
  renew: (k) => openRenew(Number(k)),
  confirm: (k) => openConfirm(Number(k)),
});
