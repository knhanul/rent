// 월세 청구·수납, 은행 거래, 입금 연결, 은행 CSV 가져오기

import { api } from '../api.js';
import { S, allocated, balance, by, lease, leaseName, list, paid, tenant } from '../store.js';
import { badge, btn, card, close, empty, field, form, modal, row, table, toast } from '../ui.js';
import { esc, fmt, money } from '../util.js';
import { actions, pages, refresh, render } from '../view.js';
import { addRoomTab } from './rooms.js';

export function chargeList(cs, buttons = '') {
  return card(
    '월별 청구 내역',
    table(
      ['호실 / 계약', '청구월', '납부일', '청구', '수납', '미수', '처리'],
      cs.map((c) => [
        esc(leaseName(c.lease_id)),
        esc(c.month),
        fmt(c.due_date),
        money(c.amount),
        money(paid(c.id)),
        money(balance(c)),
        btn('수정', 'edit:charges:' + c.id) +
          (paid(c.id) > 0 ? btn('연결 내역', 'allocations:' + c.id) : '') +
          (balance(c) > 0 ? btn('입금 연결', 'allocate:' + c.id) : badge('완납', 'good')),
      ]),
    ),
    buttons,
  );
}

function paymentsPage() {
  const cs = list('charges').filter((c) => c.month === S.period);
  const stats = [
    ['청구', cs.reduce((a, c) => a + c.amount, 0)],
    ['수납', cs.reduce((a, c) => a + paid(c.id), 0)],
    ['미수', cs.reduce((a, c) => a + balance(c), 0)],
  ]
    .map(([a, b]) => `<div class="stat"><div class="muted">${a}</div><strong>${money(b)}</strong></div>`)
    .join('');
  return `<div class="toolbar"><input id="period" type="month" value="${esc(S.period)}">${btn('월 청구 자동 생성', 'generate', 'primary')}${btn('직접 청구', 'new:charges')}${btn('은행 거래', 'nav:transactions')}</div>
    <div class="stats">${stats}</div>${chargeList(cs)}`;
}

function transactionsPage() {
  return card(
    '은행 거래내역',
    `<div class="notice">은행 엑셀은 CSV로 변환해 가져오거나 직접 등록합니다. 입금 연결 전에는 수납으로 확정하지 않습니다.</div>${table(
      ['날짜', '구분', '입금자/내용', '금액', '미배분', '처리'],
      list('transactions').map((t) => [
        fmt(t.date) + (t.time ? ' ' + esc(t.time) : ''),
        badge(t.direction),
        esc(t.payer || t.category),
        money(t.amount),
        t.direction === 'in' ? money(t.amount - allocated(t.id)) : '—',
        btn('수정', 'edit:transactions:' + t.id),
      ]),
    )}`,
    btn('CSV 가져오기', 'bankcsv') + btn('거래 등록', 'new:transactions', 'primary'),
  );
}

function openAllocate(id) {
  const c = by('charges', id);
  const l = lease(c.lease_id);
  const name = tenant(l.tenant_id)?.name || '';
  const ts = list('transactions')
    .filter((t) => t.direction === 'in' && t.amount > allocated(t.id))
    .sort((a, b) => Number(b.payer === name) - Number(a.payer === name));
  const likely = ts.find((t) => t.payer === name);
  form(
    '입금 연결',
    [
      field(
        'transaction_id',
        '입금 기록',
        'select',
        ts.map((t) => [t.id, `${t.payer || '미확인'} · ${t.date} · 잔액 ${money(t.amount - allocated(t.id))}`]),
        true,
      ),
      field('amount', '배분 금액', 'number', null, true),
    ],
    {
      transaction_id: likely?.id,
      amount: likely ? Math.min(balance(c), likely.amount - allocated(likely.id)) : balance(c),
    },
    (x) => api('/allocations', 'POST', { ...x, charge_id: id }),
    `<div class="notice full">${esc(leaseName(c.lease_id))} · ${c.month} · 미수 ${money(balance(c))}<br>동일 입금자명 후보를 먼저 표시합니다. 최종 연결은 직접 확인하세요.</div>`,
  );
}

function bankCSV() {
  form(
    '은행 거래 CSV 가져오기',
    [field('file', 'CSV 파일', 'file', '.csv,text/csv', true)],
    {},
    (x, fd) => api('/bank-import', 'POST', fd),
    '<div class="notice full">UTF-8 또는 CP949 CSV. 첫 행: 날짜,구분,금액,입금자,분류,비고,거래번호(선택). 구분은 입금/출금. 날짜 YYYY-MM-DD. 금액은 양수. 동일 거래번호 또는 동일 내용 재업로드는 제외됩니다. 거래번호 없는 동일 거래는 한 건으로 인식할 수 있으니 확인하세요.</div>',
  );
}

pages.payments = { title: '월세 및 수납', render: paymentsPage };
pages.transactions = { title: '은행 입출금', render: transactionsPage };
addRoomTab({
  key: 'charges',
  label: '수납',
  render: (id) =>
    chargeList(
      list('charges').filter((c) => lease(c.lease_id)?.unit_id === id),
      btn('청구 추가', 'new:charges:' + id),
    ),
});

Object.assign(actions, {
  generate: async () => {
    if (!confirm(S.period + ' 월 청구를 생성하시겠습니까? 부분월/미확인 계약은 제외됩니다.')) return;
    const r = await api('/charges/generate', 'POST', { month: S.period });
    await refresh();
    toast(`생성 ${r.created}건 · 수동 검토 ${r.review.length}건`);
  },
  allocate: (k) => openAllocate(Number(k)),
  allocations: (k) => {
    const id = Number(k);
    const body =
      list('allocations')
        .filter((a) => a.charge_id === id)
        .map((a) => {
          const t = by('transactions', a.transaction_id);
          return row(money(a.amount), `${t?.date || ''} · ${t?.payer || ''}`, btn('연결 취소', 'reverse:' + a.id));
        })
        .join('') || empty();
    modal('수납 연결 내역', `<div class="card">${body}</div>`);
  },
  reverse: async (k) => {
    if (!confirm('이 수납 연결을 취소하시겠습니까? 거래 원본은 보존됩니다.')) return;
    await api('/allocations/' + k + '/reverse', 'POST', {});
    close();
    await refresh();
  },
  bankcsv: () => bankCSV(),
});

// 청구월 변경
document.addEventListener('change', (e) => {
  if (e.target.id === 'period') {
    S.period = e.target.value;
    render();
  }
});
