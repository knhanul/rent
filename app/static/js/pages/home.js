// 홈: 운영 현황 요약

import { S, amount, balance, leaseName, list, unitName } from '../store.js';
import { btn, card, empty, row } from '../ui.js';
import { addDays, money, month } from '../util.js';
import { pages } from '../view.js';
import { roomGrid } from './rooms.js';

function render() {
  const units = list('units');
  const ls = list('leases').filter((l) => l.status === 'active');
  const cs = list('charges').filter((c) => c.month === month());
  const due = ls.filter((l) => l.end_date && l.end_date <= addDays(90));
  const unpaid = cs.reduce((s, c) => s + balance(c), 0);
  const stats = [
    ['월 약정 수납액', money(ls.reduce((s, l) => s + (amount(l) || 0), 0)), `${ls.filter((l) => amount(l) == null).length}건 금액 미입력`],
    ['입주 현황', `${ls.length} / ${units.length}`, '활성 계약 기준'],
    ['이번 달 미수금', money(unpaid), `${cs.length}건 청구 기준`],
    ['만기 확인', `${due.length}건`, '90일 이내 및 경과'],
  ]
    .map(([a, b, c]) => `<div class="stat"><div class="muted">${a}</div><strong>${b}</strong><div class="muted">${c}</div></div>`)
    .join('');
  const renewals = due.length
    ? due.map((l) => row(leaseName(l.id), `만기 ${l.end_date}`, btn('확인', 'renew:' + l.id))).join('')
    : empty('확인할 계약이 없습니다.');
  const tasks =
    list('tasks')
      .filter((t) => t.status !== 'done')
      .slice(0, 8)
      .map((t) => row(t.title, `${unitName(t.unit_id)} · ${t.due_date || '일정 없음'}`, btn('열기', 'edit:tasks:' + t.id)))
      .join('') || empty();
  const inbox = S.D.intake_open
    ? card('수집함', `<div class="notice">정리할 자료 ${S.D.intake_open}묶음이 있습니다.</div>`, btn('수집함 열기', 'nav:inbox', 'primary'))
    : '';
  return `<div class="stats">${stats}</div>${inbox}
    ${card('호실 현황', roomGrid(), btn('전체 호실', 'nav:rooms'))}
    <div class="two">${card('갱신 확인', renewals, btn('전체', 'nav:renewals'))}${card('미처리 업무', tasks, btn('업무 추가', 'new:tasks'))}</div>`;
}

pages.home = { title: '운영 현황', render };
