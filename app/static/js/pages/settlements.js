// 퇴실 보증금 정산: 초안 작성(일할 계산), 정산서 보기·인쇄, 확정

import { api } from '../api.js';
import { active, amount, balance, by, lease, leaseName, list } from '../store.js';
import { $, btn, card, empty, field, form, modal, row, table } from '../ui.js';
import { esc, fmt, lab, money, today } from '../util.js';
import { actions, pages, refresh } from '../view.js';
import { addRoomTab } from './rooms.js';

const ITEMS = ['일할 월세', '미납 월세', '전기요금', '가스요금', '청소비', '중개수수료', '폐기물', '수리 및 기타', '선지급금', '추가 반환액'];
const ADD_INDEX = 9; // '추가 반환액'만 더하는 항목

function settlementList(unitId) {
  const ss = list('settlements').filter((s) => !unitId || lease(s.lease_id)?.unit_id === unitId);
  const body =
    ss
      .map((s) =>
        row(
          leaseName(s.lease_id),
          `${s.move_date} · 보증금 ${money(s.deposit)} · 반환 ${money(s.refund)} · ${lab(s.status)}`,
          btn('정산서', 'settlementview:' + s.id) +
            btn('연결 자료', `links:settlement.${s.id}.${lease(s.lease_id)?.unit_id}`) +
            (s.status === 'draft' ? btn('확정', 'finalize:' + s.id) : ''),
        ),
      )
      .join('') || empty();
  return card('입퇴실 보증금 정산', body, btn('정산 작성', 'settle:' + (unitId || ''), 'primary'));
}

// 계약에 연결된 입주·퇴실 검침으로 사용량을 보여 준다(요금 계산은 사용자가 고지서 기준으로 직접)
export function meterSummary(leaseId) {
  const l = lease(leaseId);
  if (!l) return '';
  const lines = list('utilities')
    .filter((u) => u.unit_id === l.unit_id)
    .map((u) => {
      const rs = list('readings').filter((r) => r.utility_id === u.id && r.lease_id === l.id);
      const pick = (k) => rs.filter((r) => r.kind === k).sort((a, b) => (a.reading_date < b.reading_date ? 1 : -1))[0];
      const a = pick('move_in');
      const b = pick('move_out');
      if (!a && !b) return null;
      const n = (r) => Number(String(r.value).replace(/,/g, ''));
      const used = a && b && !isNaN(n(a)) && !isNaN(n(b)) ? Math.round((n(b) - n(a)) * 1000) / 1000 : null;
      const lb = (b || a).unit_label ? ' ' + (b || a).unit_label : '';
      return `${lab(u.kind)}${u.customer_no ? ' (' + u.customer_no + ')' : ''}: 입주 ${a ? a.value + ' (' + a.reading_date + ')' : '미등록'} → 퇴실 ${b ? b.value + ' (' + b.reading_date + ')' : '미등록'}${used != null ? ' · 사용 ' + used + lb : ''}`;
    })
    .filter(Boolean);
  return lines.length
    ? '계량기 검침 — ' + lines.join(' / ')
    : '이 계약에 연결된 입주·퇴실 검침이 없습니다. 공과금 탭에서 검침 구분과 관련 계약을 지정해 등록하세요.';
}

const unpaidOf = (leaseId) =>
  list('charges')
    .filter((c) => c.lease_id === leaseId)
    .reduce((s, c) => s + balance(c), 0);

function openSettlement(unitId) {
  const ls = list('leases').filter((l) => !unitId || l.unit_id === unitId);
  const l = unitId ? active(unitId) : ls.find((x) => x.status === 'active');
  const fs = [
    field('lease_id', '관련 계약', 'select', ls.map((x) => [x.id, leaseName(x.id)]), true),
    field('move_date', '퇴실일', 'date', null, true),
    field('deposit', '보증금', 'number', null, true),
    field('daily_rent', '일할 계산 월 납입액', 'number'),
    field('days', '추가 사용일수', 'number'),
    field('month_days', '일할 계산 기준일수', 'number'),
    ...ITEMS.map((n, i) => field('item' + i, n, 'number')),
    field('note', '정산 메모', 'textarea'),
  ];
  form(
    '퇴실 정산 작성',
    fs,
    {
      lease_id: l?.id,
      move_date: today(),
      deposit: l?.deposit,
      daily_rent: amount(l),
      month_days: 31,
      days: 0,
      item1: l ? unpaidOf(l.id) : 0,
    },
    (x) =>
      api('/settlements', 'POST', {
        lease_id: x.lease_id,
        move_date: x.move_date,
        deposit: x.deposit,
        note: x.note,
        items: ITEMS.map((label, i) => ({ label, amount: Number(x['item' + i] || 0), type: i === ADD_INDEX ? 'add' : 'deduct' })).filter(
          (i) => i.amount > 0,
        ),
      }),
    '<div class="notice full">공제 항목의 계약상 근거를 확인하세요. 초안 저장 후 정산서에서 반환액을 확인합니다. 송금은 직접 진행합니다.</div><div id="settle-meters" class="notice full"></div><div id="settle-preview" class="notice full"></div>',
  );
  const f = $('#dialogform');
  function calc() {
    const x = Object.fromEntries(new FormData(f));
    if (Number(x.month_days) > 0) f.elements.item0.value = Math.round((Number(x.daily_rent || 0) * Number(x.days || 0)) / Number(x.month_days));
    const deducted = ITEMS.slice(0, ADD_INDEX).reduce((s, n, i) => s + Number(f.elements['item' + i].value || 0), 0);
    $('#settle-preview').textContent =
      '예상 반환액: ' + money(Number(f.elements.deposit.value || 0) - deducted + Number(f.elements['item' + ADD_INDEX].value || 0));
  }
  f.addEventListener('input', (e) => {
    if (e.target.name === 'lease_id') {
      const picked = lease(e.target.value);
      f.elements.deposit.value = picked?.deposit ?? '';
      f.elements.daily_rent.value = amount(picked) ?? '';
      f.elements.item1.value = picked ? unpaidOf(picked.id) : 0;
      $('#settle-meters').textContent = meterSummary(picked?.id);
    }
    calc();
  });
  $('#settle-meters').textContent = meterSummary(l?.id);
  calc();
}

function settlementView(id) {
  const s = by('settlements', id);
  const lines = [
    ['보증금', money(s.deposit)],
    ...s.items.map((i) => [esc(i.label), (i.type === 'deduct' ? '-' : '+') + money(i.amount)]),
    ['<strong>반환 예정액</strong>', `<strong>${money(s.refund)}</strong>`],
  ];
  modal(
    '보증금 정산서',
    `<section class="card" id="receipt"><h2>${esc(leaseName(s.lease_id))}</h2><p>퇴실일 ${fmt(s.move_date)} · ${lab(s.status)}</p>
    ${table(['항목', '금액'], lines)}<p class="muted break">${esc(meterSummary(s.lease_id))}</p><p class="break">${esc(s.note)}</p>
    <div class="muted">정산 확정은 실제 송금 완료를 의미하지 않습니다.</div><div class="actions">${btn('인쇄 / PDF 저장', 'printreceipt')}</div></section>`,
  );
}

pages.settlements = { title: '입퇴실 정산', render: () => settlementList() };
addRoomTab({ key: 'settlement', label: '정산', render: (id) => settlementList(id) });

Object.assign(actions, {
  settle: (k) => openSettlement(Number(k) || null),
  settlementview: (k) => settlementView(Number(k)),
  finalize: async (k) => {
    if (!confirm('정산을 확정하고 계약을 종료하시겠습니까? 실제 송금은 별도입니다.')) return;
    await api('/settlements/' + k + '/finalize', 'POST', {});
    await refresh();
  },
  printreceipt: () => {
    const html = $('#receipt').cloneNode(true);
    html.querySelector('.actions')?.remove();
    const w = window.open('', '_blank');
    if (!w) throw Error('팝업을 허용해 주세요.');
    w.document.title = '보증금 정산서';
    w.document.body.append(html);
    w.print();
  },
});
