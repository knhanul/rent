// 계약 갱신: 만기 예정 목록, 6개 상태(미확인·고민 중·갱신 희망·조건 협의 중·퇴실 희망·갱신 완료),
// 의사·협의 기록(누적), 계약서 작성 여부, 근거 대화 연결, AI 의사 제안(사용자가 확인해야 기록), 갱신 계약 확정

import { api } from '../api.js';
import { S, amount, by, cached, lease, leaseName, list, owner } from '../store.js';
import { badge, btn, card, chip, choices, empty, field, form, modal, opts, row, toast } from '../ui.js';
import { addDays, esc, fmt, lab, money, today } from '../util.js';
import { actions, pages, render } from '../view.js';
import { fields } from './entities.js';
import { addRoomTab } from './rooms.js';

const INTENTS = ['unknown', 'thinking', 'renew', 'negotiating', 'leave'];
const GOOD = { renew: 'good', renewed: 'good', leave: 'bad' };
const FILTERS = [
  ['soon', '만기 90일 이내'],
  ['all', '진행 중 전체'],
  ['done', '갱신 완료·종료'],
];

const days = (d) => Math.round((new Date(d + 'T00:00:00') - new Date(today() + 'T00:00:00')) / 86400000);

function dday(l) {
  if (!l.end_date) return '만기일 미입력';
  const n = days(l.end_date);
  return n < 0 ? `만기 ${-n}일 지남` : n === 0 ? '오늘 만기' : `D-${n}`;
}

function bucket(l) {
  if (!l.end_date) return '만기일 미입력';
  const n = days(l.end_date);
  if (n < 0) return '만기 지남';
  if (n <= 30) return '30일 이내';
  if (n <= 60) return '31~60일';
  if (n <= 90) return '61~90일';
  return '90일 이후';
}
const BUCKETS = ['만기 지남', '30일 이내', '31~60일', '61~90일', '90일 이후', '만기일 미입력'];

const renewalOf = (leaseId) => list('renewals').find((x) => x.lease_id === leaseId);

function targets(unitId) {
  const f = S.renewFilter || 'soon';
  return list('leases')
    .filter((l) => !unitId || l.unit_id === unitId)
    .filter((l) => {
      const r = renewalOf(l.id);
      const closed = r?.stage === 'closed';
      if (f === 'done') return closed;
      if (closed) return false;
      if (l.status !== 'active' && !r) return false;
      return f === 'all' || unitId || !l.end_date || days(l.end_date) <= 90;
    })
    .sort((a, b) => (a.end_date || '9999').localeCompare(b.end_date || '9999'));
}

function renewalCard(l) {
  const r = renewalOf(l.id);
  const intent = r?.intent || 'unknown';
  const events = list('renewal_events')
    .filter((e) => e.renewal_id === r?.id)
    .sort((a, b) => b.id - a.id);
  const open = r?.stage !== 'closed';
  const buttons =
    (open ? btn('의사·협의 기록', 'renew:' + l.id, 'primary') : '') +
    (open ? btn('대화·AI 의사 찾기', 'renewconv:' + l.id) : '') +
    (r ? btn('연결 자료', `links:renewal.${r.id}.${l.unit_id}`) : '') +
    (['renew', 'negotiating'].includes(intent) && open && l.status === 'active' ? btn('갱신 계약 확정', 'confirm:' + r.id) : '') +
    btn('호실 보기', 'room:' + l.unit_id);
  const history = events.length
    ? `<details><summary>협의 이력 ${events.length}건</summary>${events
        .map((e) => row(`${e.event_date} · ${lab(e.intent)} / ${lab(e.stage)}`, `${owner(e.user_id)} · ${e.note}`))
        .join('')}</details>`
    : '';
  const written = ['renew', 'negotiating', 'renewed'].includes(intent) ? badge(r?.contract_written ? '계약서 작성' : '계약서 미작성', r?.contract_written ? 'good' : 'warn') : '';
  return `<div class="card renewcard"><div class="listrow"><div><strong>${esc(leaseName(l.id))}</strong>
    <div class="muted">만기 ${fmt(l.end_date)} (${esc(dday(l))}) · 월 ${money(amount(l))}</div></div>
    <div>${badge(intent, GOOD[intent] || 'warn')}${written}</div></div>
    <div class="muted">진행: ${esc(lab(r?.stage || 'open'))} · 다음 확인: ${fmt(r?.next_date)}${r?.assigned_to ? ' · 담당 ' + esc(owner(r.assigned_to)) : ''}</div>
    <p class="break">${esc(r?.note || '아직 협의 내용이 없습니다.')}</p>
    <div class="actions">${buttons}</div>${history}</div>`;
}

function renewalList(unitId) {
  const ls = targets(unitId);
  const f = S.renewFilter || 'soon';
  let body;
  if (unitId || f === 'done') body = ls.map(renewalCard).join('');
  else
    body = BUCKETS.map((b) => {
      const g = ls.filter((l) => bucket(l) === b);
      return g.length ? `<h3 class="bucket">${esc(b)} (${g.length})</h3>${g.map(renewalCard).join('')}` : '';
    }).join('');
  const chips = unitId ? '' : `<div class="chips">${FILTERS.map(([k, t]) => chip(t, 'renewfilter:' + k, f === k)).join('')}</div>`;
  return card(
    unitId ? '계약 갱신' : '만기 예정 · 갱신 진행',
    `${chips}<div class="notice">세입자의 의사와 협의 과정을 각각 기록합니다(이력은 누적). AI는 대화에서 의사를 <strong>제안만</strong> 하며, 기록은 직접 확인 후 저장합니다. 만기일은 법적 통지 기한이 아닌 업무 확인용입니다.</div>${body || empty()}`,
  );
}

function openRenew(leaseId, seed = {}) {
  const l = lease(leaseId);
  const r = renewalOf(leaseId);
  const convs = cached('convs:' + l.unit_id) || [];
  form(
    '갱신 의사 및 협의 기록',
    [
      field('intent', '세입자 의사', 'select', choices(INTENTS), true),
      field('stage', '진행 단계', 'select', choices(['open', 'negotiating', 'agreed', 'leave_planned']), true),
      field('contact_date', '의사 확인일', 'date', null, true),
      field('next_date', '다음 확인 예정일', 'date'),
      field('proposed_deposit', '변경 보증금', 'number'),
      field('proposed_rent', '변경 월세', 'number'),
      field('proposed_fee', '변경 관리비', 'number'),
      field('contract_written', '갱신 계약서', 'select', [
        ['false', '미작성'],
        ['true', '작성 완료'],
      ]),
      field('assigned_to', '담당자', 'select', opts('users', (u) => u.display_name)),
      field('conversation_id', '근거 대화 (연결)', 'select', convs.map((c) => [c.id, `${c.title || c.topic || '제목 없음'} ${c.last_message_date || ''}`])),
      field('note', '협의 및 답변 내용', 'textarea'),
    ],
    {
      intent: 'unknown',
      stage: 'open',
      proposed_deposit: l.deposit,
      proposed_rent: l.rent,
      proposed_fee: l.fee,
      ...r,
      contract_written: String(!!r?.contract_written),
      contact_date: today(),
      note: '',
      ...seed,
    },
    (x) => api('/renewals', 'POST', { ...x, lease_id: leaseId }),
    `<div class="notice full">${esc(leaseName(leaseId))} · 만기 ${fmt(l.end_date)}<br>매번 저장할 때 새로운 협의 이력이 남습니다.${seed.ai ? '<br><strong>AI 제안을 채웠습니다. 대화와 비교해 확인·수정한 뒤 저장하세요.</strong>' : ''}</div>`,
  );
}

function openConfirm(id) {
  const r = by('renewals', id);
  const l = lease(r.lease_id);
  const start = l.end_date ? addDays(1, l.end_date) : '';
  const keys = ['start_date', 'end_date', 'deposit', 'rent', 'fee', 'agreed_total', 'due_day', 'note'];
  form(
    '갱신 계약 확정',
    [
      ...fields('leases').filter((f) => keys.includes(f.key)),
      field('contract_written', '갱신 계약서', 'select', [
        ['false', '미작성'],
        ['true', '작성 완료'],
      ]),
    ],
    {
      start_date: start,
      deposit: r.proposed_deposit ?? l.deposit,
      rent: r.proposed_rent ?? l.rent,
      fee: r.proposed_fee ?? l.fee,
      due_day: l.due_day,
      contract_written: String(!!r.contract_written),
    },
    (x) =>
      api('/renewals/' + id + '/confirm', 'POST', {
        ...x,
        contract_written: x.contract_written === 'true',
        activate_now: !!(x.start_date <= today() && confirm('기존 계약을 종료하고 새 계약을 즉시 활성화하시겠습니까?')),
      }),
    '<div class="notice full">기존 계약은 보존됩니다. 확정하면 상태가 "갱신 완료"가 됩니다. 미래 시작일인 경우 예정 계약으로 저장되며 시작일 이후 계약 메뉴에서 활성화할 수 있습니다.</div>',
  );
}

// ── 대화에서 갱신 의사 찾기 (AI 제안 → 사용자가 확인해 기록) ─────────────
const sugKey = (convId) => 'rsug:' + convId;

function suggestionHtml(leaseId, c) {
  const s = cached(sugKey(c.id));
  if (!s) return '';
  const money2 = (k, t) => (s[k] != null ? `${t} ${money(s[k])}` : '');
  const terms = [money2('proposed_deposit', '보증금'), money2('proposed_rent', '월세'), money2('proposed_fee', '관리비'), s.move_out_date ? '퇴실일 ' + s.move_out_date : '']
    .filter(Boolean)
    .join(' · ');
  const ev = s.evidence?.length ? s.evidence.map((e) => `<blockquote class="break">${esc(e)}</blockquote>`).join('') : '<div class="muted">근거 문장 없음</div>';
  const dropped = s.dropped_evidence ? `<div class="notice warnbox">대화에 없는 근거 문장 ${s.dropped_evidence}개는 버렸습니다.</div>` : '';
  return `<div class="suggest"><div class="eyebrow">AI 제안 (아직 기록되지 않음)</div>
    <p><strong>${esc(lab(s.intent))}</strong>${terms ? ' · ' + esc(terms) : ''}</p>${ev}${dropped}<p class="muted break">${esc(s.note || '')}</p>
    <div class="bigactions small">${btn('확인하고 기록하기', `renewfromai:${leaseId}:${c.id}`, 'primary')}</div></div>`;
}

async function openRenewConv(leaseId) {
  const l = lease(leaseId);
  const convs = await api('/conversations?unit_id=' + l.unit_id);
  S.cache['convs:' + l.unit_id] = convs;
  const r = renewalOf(leaseId);
  const linked = r ? new Set((await api(`/links?type=renewal&id=${r.id}`)).filter((x) => x.type === 'conversation').map((x) => x.id)) : new Set();
  await Promise.all(
    convs.map(async (c) => {
      if (cached(sugKey(c.id)) === undefined) S.cache[sugKey(c.id)] = (await api(`/conversations/${c.id}/renewal-suggest`)).suggestion;
    }),
  );
  const sorted = convs.slice().sort((a, b) => (b.topic === '계약 갱신') - (a.topic === '계약 갱신') || (b.last_message_date || '').localeCompare(a.last_message_date || ''));
  const aiOn = S.D.ai?.configured;
  const body =
    sorted
      .map(
        (c) => `<div class="card">${row(
          (linked.has(c.id) ? '[연결됨] ' : '') + (c.title || c.topic || '제목 없음'),
          [c.topic, fmt(c.last_message_date), c.summary ? c.summary.slice(0, 60) : ''].filter(Boolean).join(' · '),
          btn('보기', 'conv:' + c.id) + (aiOn ? btn('AI 의사 찾기', `renewai:${leaseId}:${c.id}`) : '') + btn('이 대화로 기록', `renewwith:${leaseId}:${c.id}`),
        )}${suggestionHtml(leaseId, c)}</div>`,
      )
      .join('') || empty('이 호실의 대화가 없습니다. 대화 탭에서 먼저 등록하세요.');
  modal(
    '갱신 대화',
    `<div class="notice">${esc(leaseName(leaseId))}${aiOn ? ' · AI는 대화 글자만 보내 의사를 제안합니다. 기록은 직접 확인 후 저장합니다.' : ' · AI가 설정되지 않아 직접 기록만 할 수 있습니다.'}</div>${body}`,
  );
}

pages.renewals = { title: '계약 갱신', render: () => renewalList() };
addRoomTab({ key: 'renewal', label: '갱신', render: (id) => renewalList(id) });

Object.assign(actions, {
  renew: async (k) => {
    const l = lease(Number(k));
    if (!cached('convs:' + l.unit_id)) S.cache['convs:' + l.unit_id] = await api('/conversations?unit_id=' + l.unit_id);
    openRenew(Number(k));
  },
  confirm: (k) => openConfirm(Number(k)),
  renewfilter: (k) => {
    S.renewFilter = k;
    render();
  },
  renewconv: (k) => openRenewConv(Number(k)),
  renewai: async (k, z, el) => {
    if (el) el.disabled = true;
    const r = await api(`/conversations/${z}/renewal-suggest`, 'POST');
    S.cache[sugKey(Number(z))] = r.suggestion;
    toast(r.suggestion.reused ? '대화가 그대로라 이전 제안을 보여 줍니다.' : 'AI 제안을 받았습니다. 확인 후 기록하세요.');
    await openRenewConv(Number(k));
  },
  renewwith: (k, z) => openRenew(Number(k), { conversation_id: z }),
  renewfromai: (k, z) => {
    const s = cached(sugKey(Number(z)));
    const seed = { conversation_id: z, intent: s.intent, ai: true, note: s.evidence?.length ? '대화 근거: ' + s.evidence.join(' / ') : '' };
    for (const f of ['proposed_deposit', 'proposed_rent', 'proposed_fee']) if (s[f] != null) seed[f] = s[f];
    if (s.intent === 'negotiating') seed.stage = 'negotiating';
    if (s.intent === 'leave') seed.stage = 'leave_planned';
    openRenew(Number(k), seed);
  },
});
