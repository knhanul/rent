// 호실 공과금·계량기: 사용 중/지난 고객번호, 검침 이력(사용량), 고지서·납부 기록

import { api } from '../api.js';
import { by, list } from '../store.js';
import { btn, card, empty, field, form, row } from '../ui.js';
import { lab, money, today } from '../util.js';
import { actions } from '../view.js';
import { openEntity } from './entities.js';
import { addRoomTab } from './rooms.js';

const RESET = ['replaced', 'reset'];
const num = (v) => (v != null && /^\d+(\.\d+)?$/.test(String(v).replace(/,/g, '')) ? Number(String(v).replace(/,/g, '')) : null);

// 같은 호실·같은 종류의 검침을 고객번호가 바뀌어도 이어서 보고 직전 값과의 차이를 구한다(계량기 교체·초기화에서 끊음)
export function usageMap(unitId, kind) {
  const ids = new Set(list('utilities').filter((u) => u.unit_id === unitId && u.kind === kind).map((u) => u.id));
  const rs = list('readings')
    .filter((r) => ids.has(r.utility_id))
    .sort((a, b) => (a.reading_date < b.reading_date ? -1 : a.reading_date > b.reading_date ? 1 : a.id - b.id));
  const out = {};
  let prev = null;
  for (const r of rs) {
    const v = num(r.value);
    if (prev != null && v != null && !RESET.includes(r.kind)) out[r.id] = Math.round((v - prev) * 1000) / 1000;
    if (v != null) prev = v;
  }
  return out;
}

function readingRows(u, unitId, usage) {
  return (
    list('readings')
      .filter((r) => r.utility_id === u.id)
      .sort((a, b) => (a.reading_date < b.reading_date ? 1 : -1))
      .map((r) => {
        const d = usage[r.id];
        const used = d == null ? '' : d < 0 ? `직전보다 ${-d} 작음` : `사용 ${d}${r.unit_label ? ' ' + r.unit_label : ''}`;
        return row(
          `${r.reading_date} · ${r.value}${r.unit_label ? ' ' + r.unit_label : ''}`,
          [r.kind !== 'regular' ? lab(r.kind) : '', used, r.source === 'ai' ? 'AI 읽기 확인' : '', r.note].filter(Boolean).join(' · '),
          btn('수정', 'edit:readings:' + r.id) + btn('사진 등록', 'photo:' + unitId + ':' + r.id),
        );
      })
      .join('') || empty('검침 이력 없음')
  );
}

function billRows(u) {
  return list('utility_bills')
    .filter((b) => b.utility_id === u.id)
    .sort((a, b) => ((a.period_end || a.due_date || '') < (b.period_end || b.due_date || '') ? 1 : -1))
    .map((b) => {
      const period = b.period_start || b.period_end ? `${b.period_start || '?'} ~ ${b.period_end || '?'}` : '기간 미입력';
      const state = b.paid_on ? `납부 ${b.paid_on}${b.transaction_id ? ' · 출금 연결' : ''}` : b.due_date && b.due_date < today() ? `미납 (기한 ${b.due_date} 지남)` : `미납${b.due_date ? ' · 기한 ' + b.due_date : ''}`;
      return row(`고지서 ${period} · ${money(b.amount)}`, [state, b.note].filter(Boolean).join(' · '), btn(b.paid_on ? '수정' : '납부 기록', 'edit:utility_bills:' + b.id));
    })
    .join('');
}

function utilityCard(u, unitId) {
  const period = u.ended_on ? `${u.started_on || '?'} ~ ${u.ended_on} (종료)` : u.started_on ? `${u.started_on}부터` : '';
  const head =
    row(
      lab(u.kind),
      [`고객번호 ${u.customer_no || '미등록'}`, `계량기 ${u.meter_no || '미등록'}`, u.provider, u.payer_name ? '명의 ' + u.payer_name : '', period].filter(Boolean).join(' · '),
    ) +
    '<div class="actions utilacts">' +
    btn('수정', 'edit:utilities:' + u.id) +
      (u.ended_on
        ? ''
        : btn('검침 추가', 'reading:' + u.id) +
          (u.kind === 'electric' || u.kind === 'gas' ? btn('사진으로 검침', 'quickmeter:' + u.id, 'primary') : '') +
          btn('고지서 사진', 'quickbill:' + u.id) +
          btn('고지서 입력', 'utilbill:' + u.id) +
          btn('고객번호 변경', 'utilchange:' + u.id)) +
    '</div>';
  const bills = billRows(u);
  return `<div class="card${u.ended_on ? ' ended' : ''}">${head}${readingRows(u, unitId, usageMap(unitId, u.kind))}${bills ? '<h3>고지서</h3>' + bills : ''}</div>`;
}

function utilityTab(unitId) {
  const us = list('utilities').filter((x) => x.unit_id === unitId);
  const current = us.filter((u) => !u.ended_on).map((u) => utilityCard(u, unitId)).join('');
  const past = us.filter((u) => u.ended_on).map((u) => utilityCard(u, unitId)).join('');
  return (
    card('공과금 및 계량기', current || empty(), btn('공과금 등록', 'new:utilities:' + unitId)) +
    (past ? `<details class="card"><summary>지난 고객번호 이력 (${us.length - us.filter((u) => !u.ended_on).length})</summary>${past}</details>` : '')
  );
}

addRoomTab({ key: 'utilities', label: '공과금', render: utilityTab });

Object.assign(actions, {
  utilchange: (k) => {
    const u = by('utilities', k);
    form(
      '고객번호·계량기 변경',
      [
        field('started_on', '새 번호 시작일', 'date', null, true),
        field('customer_no', '새 고객번호'),
        field('meter_no', '계량기 번호 (교체 시)'),
        field('provider', '공급사'),
        field('payer_name', '명의'),
        field('note', '메모', 'textarea'),
      ],
      { started_on: today(), customer_no: u.customer_no, meter_no: u.meter_no, provider: u.provider, payer_name: u.payer_name },
      (x) => api(`/utilities/${u.id}/change`, 'POST', x),
      '<div class="notice full">기존 기록은 시작일 전날로 종료되어 이력에 남고, 새 기록이 추가됩니다. 계량기를 바꿨다면 새 계량기의 첫 검침을 "계량기 교체"로 등록하세요.</div>',
    );
  },
  utilbill: (k) => openEntity('utility_bills', null, null, { utility_id: Number(k) }),
});
