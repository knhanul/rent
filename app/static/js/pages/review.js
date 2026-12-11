// 대화 캡처의 AI 글자 추출 → 확인·수정 화면 (수집함 묶음 편집 화면 안의 한 부분).
// 계량기·고지서는 AI가 읽은 값을 '제안'으로 보여 주고, 사용자가 '이 값 사용'을 눌러야 입력란에 들어간다.
// AI 결과는 서버 ai_jobs 에만 있고, 여기서 사용자가 넣기/빼기·수정한 메시지만 '등록' 때 대화에 저장된다.
// AI가 없어도 같은 목록에 메시지를 직접 추가해 등록할 수 있다.

import { api } from '../api.js';
import { S } from '../store.js';
import { btn, card, close, field, form, toast } from '../ui.js';
import { esc } from '../util.js';
import { actions, render, show } from '../view.js';

const PENDING = ['queued', 'analyzing'];
const AI_STATES = ['queued', 'analyzing', 'review', 'failed'];
const EXTRACT_DOCS = ['meter_electric', 'meter_gas', 'bill'];
let timer = null;
// 다시 그릴 때 입력 중인 등록 정보가 지워지지 않도록 수집함 화면이 처리기를 넘겨준다.
let rerender = render;
export function setRerender(fn) {
  rerender = fn;
}

const rv = () => (S.rv && S.rv.batchId === S.batchId ? S.rv : null);
const ex = () => (S.ex && S.ex.batchId === S.batchId ? S.ex : { jobs: [], results: [], suggestion: {}, warnings: [] });

export async function loadReview(b) {
  clearTimeout(timer);
  const extract = EXTRACT_DOCS.includes(b.doc_type);
  if ((b.doc_type !== 'conversation' && !extract) || !AI_STATES.includes(b.status)) {
    if (!rv()) S.rv = { batchId: b.id, jobs: [], messages: [], warnings: [] };
    S.ex = null;
    return;
  }
  const r = await api(`/intake/batches/${b.id}/review`);
  if (extract) S.ex = { batchId: b.id, ...r };
  else S.rv = { batchId: b.id, ...r };
  if (PENDING.includes(b.status)) {
    // 분석이 끝날 때까지 3초마다 다시 확인 (다른 화면으로 가거나 창을 열면 멈춤)
    timer = setTimeout(() => {
      if (S.page === 'batch' && S.batchId === b.id && !document.querySelector('#modal').open) show();
    }, 3000);
  }
}

// 등록 때 보낼 메시지(사용자가 넣기로 둔 것만)
export function confirmedMessages() {
  const r = rv();
  if (!r) return undefined;
  return r.messages
    .filter((m) => m.include)
    .map((m) => ({
      direction: m.direction,
      body: m.body,
      sent_date: m.sent_date || null,
      sent_time: m.sent_time || null,
      time_text: m.time_text || '',
      sender_name: m.sender_name || '',
      file_id: m.file_id || null,
      dup_state: m.dup === 'suspect' ? 'suspect' : 'ok',
    }));
}
export const analysisPending = (b) => PENDING.includes(b.status);

const WHO = { in: '세입자', out: '관리자', memo: '메모' };

function aiHead(b, jobs, label) {
  const ai = S.D.ai || {};
  const analyzed = new Set(jobs.filter((j) => j.status !== 'failed').map((j) => j.file_id));
  const usable = (it) => it.mime.startsWith('image/') || (b.doc_type === 'bill' && it.mime === 'application/pdf');
  const fresh = b.items.filter((it) => usable(it) && !analyzed.has(it.file_id)).length;
  if (!ai.configured) return `<div class="notice">AI 키가 설정되지 않아 자동 읽기를 쓸 수 없습니다. ${esc(label)}</div>`;
  if (analysisPending(b)) {
    const done = jobs.filter((j) => !PENDING.includes(j.status) && j.status !== 'running').length;
    return `<div class="notice"><strong>AI가 읽는 중…</strong> ${done} / ${jobs.length}장 완료. 화면을 나가도 서버에서 계속 진행됩니다.</div>`;
  }
  if (fresh)
    return `<div class="notice">AI가 ${fresh}장을 읽고 값을 <strong>제안</strong>합니다. 제안을 확인하고 '이 값 사용'을 눌러야 입력란에 들어갑니다.</div>
      <div class="bigactions small">${btn(`AI로 읽기 (${fresh}장)`, 'b-analyze', 'primary')}</div>`;
  return '';
}

function failedRows(jobs) {
  return jobs
    .filter((j) => j.status === 'failed')
    .map((j) => `<div class="listrow"><div><strong>${j.image_no}번 파일 분석 실패</strong><div class="muted break">${esc(j.error)}</div></div><div class="actions">${btn('다시 시도', 'ai-retry:' + j.id)}</div></div>`)
    .join('');
}

const METER_FIELDS = [
  ['value', '검침값'],
  ['unit_label', '단위'],
  ['meter_no', '계량기 번호'],
  ['note', '참고'],
];
const BILL_FIELDS = [
  ['provider', '공급사'],
  ['customer_no', '고객번호'],
  ['period_start', '기간 시작'],
  ['period_end', '기간 끝'],
  ['amount', '청구 금액'],
  ['due_date', '납부 기한'],
  ['usage', '사용량'],
  ['billed_to', '주소·수신'],
  ['note', '참고'],
];

// 계량기·고지서: AI 제안 값과 사진별 결과
export function extractSection(b) {
  if (!EXTRACT_DOCS.includes(b.doc_type)) return '';
  const r = ex();
  const isBill = b.doc_type === 'bill';
  const head = aiHead(b, r.jobs, '사진을 보고 아래 입력란에 직접 입력하세요.');
  if (analysisPending(b)) return card('AI 읽기', head, btn('새로고침', 'b-reload'));
  const sug = r.suggestion || {};
  const names = isBill ? BILL_FIELDS : METER_FIELDS;
  const shown = names.filter(([k]) => sug[k] != null && sug[k] !== '');
  const prev = sug.previous ? `<p class="muted">직전 검침: ${esc(sug.previous.date)} · ${esc(sug.previous.value)}</p>` : '';
  const util = sug.utility_id ? `<p class="muted">맞는 공과금 기록: ${esc(utilName(sug.utility_id))}</p>` : '';
  const sugHtml = shown.length
    ? `<div class="suggest"><div class="eyebrow">AI 제안 (아직 저장되지 않음)</div>${table2(shown.map(([k, t]) => [t, isBill && k === 'amount' ? Number(sug[k]).toLocaleString('ko-KR') + '원' : sug[k]]))}${prev}${util}
      <div class="bigactions small">${btn('이 값 사용', 'ex-use', 'primary')}</div></div>`
    : '';
  const per =
    r.results.length > 1
      ? `<details><summary class="muted">파일별 결과 (${r.results.length})</summary>${r.results
          .map((x) => `<p class="small break">${x.image_no}번: ${esc(names.filter(([k]) => x[k] != null).map(([k, t]) => `${t} ${x[k]}`).join(' · ') || '읽은 값 없음')}</p>`)
          .join('')}</details>`
      : '';
  const warns = r.warnings.map((w) => `<div class="notice warnbox">${esc(w)}</div>`).join('');
  const body = head + warns + failedRows(r.jobs) + sugHtml + per;
  return body ? card('AI 읽기', body) : '';
}

const table2 = (rows) => `<dl class="pairs">${rows.map(([a, v]) => `<dt>${esc(a)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>`;

function utilName(id) {
  const u = (S.D.utilities || []).find((x) => x.id === Number(id));
  if (!u) return '';
  const unit = (S.D.units || []).find((x) => x.id === u.unit_id);
  return `${unit ? unit.number + '호 ' : ''}${u.customer_no || '고객번호 미등록'}${u.ended_on ? ' (종료)' : ''}`;
}

// 제안 값을 입력란에 채운다(사용자가 확인 후 등록)
function useSuggestion() {
  const sug = ex().suggestion || {};
  const f = document.querySelector('#batchopts');
  if (!f) return;
  const map = S.cache['batch:' + S.batchId]?.doc_type === 'bill'
    ? { utility_id: 'utility_id', amount: 'amount', period_start: 'period_start', period_end: 'period_end', due_date: 'due_date' }
    : { value: 'reading_value', unit_label: 'unit_label', utility_id: 'utility_id' };
  let n = 0;
  for (const [from, to] of Object.entries(map)) {
    if (sug[from] != null && sug[from] !== '' && f.elements[to]) {
      f.elements[to].value = sug[from];
      n++;
    }
  }
  toast(n ? `${n}개 값을 입력란에 넣었습니다. 사진과 비교해 확인한 뒤 등록하세요.` : '넣을 값이 없습니다.');
}

function bubble(m, i) {
  const cls = ['bubble', m.direction, m.dup !== 'ok' ? 'suspect' : '', m.include ? '' : 'off'].join(' ');
  const when = [m.sent_date || '날짜 미상', m.sent_time || m.time_text].filter(Boolean).join(' ');
  const who = m.sender_name ? esc(m.sender_name) + ' · ' : '';
  const why = m.dup !== 'ok' ? `<span class="why">${m.dup === 'duplicate' ? '중복' : '중복 의심'}: ${esc(m.reason)}</span>` : '';
  const acts =
    btn(m.include ? '빼기' : '넣기', 'rv-inc:' + i, 'quiet') +
    btn('수정', 'rv-edit:' + i, 'quiet') +
    btn(WHO[m.direction] + ' ↔', 'rv-dir:' + i, 'quiet') +
    (m.dup === 'suspect' ? btn('중복 아님', 'rv-ok:' + i, 'quiet') : '');
  return `<div class="${cls}">${esc(m.body)}<span class="meta">${who}${esc(when)}</span>${why}<span class="bubbleacts">${acts}</span></div>`;
}

function messagesHtml(r) {
  let img = null;
  const parts = r.messages.map((m, i) => {
    let head = '';
    if (m.file_id && m.image_no !== img) {
      img = m.image_no;
      head = `<div class="day"><a href="/api/files/${m.file_id}/content" target="_blank" rel="noopener">${m.image_no}번 캡처 원본 보기</a></div>`;
    } else if (!m.file_id && img !== 'manual') {
      img = 'manual';
      head = '<div class="day">직접 입력</div>';
    }
    return head + bubble(m, i);
  });
  return `<div class="chat review">${parts.join('')}</div>`;
}

export function reviewSection(b) {
  if (b.doc_type !== 'conversation') return '';
  const r = rv() || { jobs: [], messages: [], warnings: [] };
  const ai = S.D.ai || {};
  const images = b.items.filter((it) => it.mime.startsWith('image/')).length;
  const analyzed = new Set(r.jobs.filter((j) => j.status !== 'failed').map((j) => j.file_id));
  const fresh = b.items.filter((it) => it.mime.startsWith('image/') && !analyzed.has(it.file_id)).length;
  let head = '';
  if (!ai.configured) {
    head = '<div class="notice">AI 키가 설정되지 않아 글자 추출을 쓸 수 없습니다. 캡처는 원본으로 대화에 연결되고, 필요한 내용은 아래에서 직접 입력할 수 있습니다.</div>';
  } else if (analysisPending(b)) {
    const done = r.jobs.filter((j) => !PENDING.includes(j.status) && j.status !== 'running').length;
    head = `<div class="notice"><strong>글자 추출 중…</strong> ${done} / ${r.jobs.length}장 완료. 화면을 나가도 서버에서 계속 진행됩니다.</div>`;
  } else if (images && fresh) {
    head = `<div class="notice">캡처 ${fresh}장에서 대화 글자를 추출합니다. 결과는 확인·수정 후 <strong>등록</strong>할 때만 대화에 저장됩니다.</div>
      <div class="bigactions small">${btn(`AI로 글자 추출 (${fresh}장)`, 'b-analyze', 'primary')}</div>`;
  }
  const failed = r.jobs
    .filter((j) => j.status === 'failed')
    .map((j) => `<div class="listrow"><div><strong>${j.image_no}번 캡처 분석 실패</strong><div class="muted break">${esc(j.error)}</div></div><div class="actions">${btn('다시 시도', 'ai-retry:' + j.id)}</div></div>`)
    .join('');
  const warns = r.warnings.map((w) => `<div class="notice warnbox">${esc(w)}</div>`).join('');
  const n = r.messages.filter((m) => m.include).length;
  const sus = r.messages.filter((m) => m.dup === 'suspect').length;
  const reused = r.jobs.filter((j) => j.reused).length;
  const count = r.messages.length
    ? `<p class="muted">등록할 메시지 <strong>${n}</strong>개 / 전체 ${r.messages.length}개${sus ? ` · 중복 의심 ${sus}개(노란 테두리)` : ''}${reused ? ` · ${reused}장은 이전 분석 결과 재사용` : ''}</p>`
    : '';
  return card(
    '대화 내용',
    // 추출 중에는 목록을 보여 주지 않는다(3초마다 새로 받으므로 고친 내용이 사라지지 않게)
    analysisPending(b) ? head : `${head}${warns}${failed}${count}${r.messages.length ? messagesHtml(r) : ''}`,
    analysisPending(b) ? btn('새로고침', 'b-reload') : btn('메시지 직접 추가', 'rv-add'),
  );
}

function editForm(i) {
  const r = rv();
  const m = i == null ? { direction: 'in', body: '', include: true, dup: 'ok', reason: '' } : r.messages[i];
  form(
    i == null ? '메시지 직접 추가' : '메시지 수정',
    [
      field('direction', '구분', 'select', [['in', '세입자 → 관리자'], ['out', '관리자 → 세입자'], ['memo', '메모']], true),
      field('body', '내용 (캡처에 보이는 그대로)', 'textarea', null, true),
      field('sent_date', '날짜 (모르면 비움)', 'date'),
      field('sent_time', '시각', 'time'),
    ],
    m,
    (x) => {
      const v = { ...m, ...x, sent_date: x.sent_date || null, sent_time: x.sent_time || null };
      if (i == null) r.messages.push({ ...v, file_id: null, image_no: null });
      else r.messages[i] = v;
      close();
      rerender();
      return false;
    },
  );
}

Object.assign(actions, {
  'rv-inc': (k) => {
    const m = rv().messages[k];
    m.include = !m.include;
    rerender();
  },
  'rv-dir': (k) => {
    const m = rv().messages[k];
    m.direction = { in: 'out', out: 'memo', memo: 'in' }[m.direction];
    rerender();
  },
  'rv-ok': (k) => {
    Object.assign(rv().messages[k], { dup: 'ok', reason: '', include: true });
    rerender();
  },
  'rv-edit': (k) => editForm(Number(k)),
  'rv-add': () => {
    if (!rv()) S.rv = { batchId: S.batchId, jobs: [], messages: [], warnings: [] };
    editForm(null);
  },
  'b-reload': () => show(),
  'ex-use': () => useSuggestion(),
  'ai-retry': async (k) => {
    await api(`/ai/jobs/${k}/retry`, 'POST');
    toast('다시 분석합니다.');
    await show();
  },
});
