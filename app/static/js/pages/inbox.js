// 통합 수집함: 어떤 경로로 들어온 자료든(공유·업로드·호실 화면) 같은 편집 화면에서
// 자료 유형·건물·호실·계약을 사용자가 고르고 등록한다. 최근 값은 추천만 하고 자동 선택하지 않는다.

import { api } from '../api.js';
import { prefs } from '../prefs.js';
import { S, by, cached, list, optionValues, owner, tenant, unit, unitName } from '../store.js';
import { $, btn, card, close, empty, field, fieldHtml, form, toast } from '../ui.js';
import { esc, fmt, lab, today } from '../util.js';
import { pickFiles, uploadSummary, uploadToBatch } from '../upload.js';
import { actions, go, pages, render, show } from '../view.js';
import { analysisPending, bankSection, confirmedMessages, confirmedTransactions, extractSection, loadReview, reviewSection, setRerender } from './review.js';

// [유형, 이름, 호실 필수] — 서버 intake.DOC_TYPES 와 같은 목록
export const DOC_TYPES = [
  ['room_photo', '호실 사진', true],
  ['conversation', '문자·카톡 대화', true],
  ['meter_electric', '전기 계량기', true],
  ['meter_gas', '가스 계량기', true],
  ['repair', '시설·수리', true],
  ['contract', '계약서', true],
  ['bank', '은행 입출금', false],
  ['bill', '공과금 고지서', false],
  ['receipt', '영수증', false],
  ['other', '기타 자료', false],
];
export const docLabel = (t) => DOC_TYPES.find((d) => d[0] === t)?.[1] || '유형 미지정';
const needsUnit = (t) => DOC_TYPES.find((d) => d[0] === t)?.[2] ?? true;
const STATUS = {
  needs_info: ['정보 필요', 'warn'],
  held: ['등록 대기', 'good'],
  queued: ['분석 대기', 'warn'],
  analyzing: ['분석 중', 'warn'],
  review: ['확인 필요', 'good'],
  failed: ['분석 실패', 'bad'],
  done: ['등록 완료', ''],
};
const SOURCE = { share: '공유', inbox: '수집함', room: '호실 화면' };
// 등록 뒤 돌아갈 호실 탭
const TAB_FOR = { room_photo: 'photos', contract: 'leases', receipt: 'tasks', other: 'photos', conversation: 'messages', meter_electric: 'utilities', meter_gas: 'utilities', bill: 'utilities', repair: 'tasks' };

const batchKey = () => 'batch:' + S.batchId;
const current = () => cached(batchKey());
S.sel = new Set();

// ── 목록 ─────────────────────────────────────────────
function thumb(it) {
  if (!it) return '<div class="thumb pdf">글</div>';
  return it.mime.startsWith('image/')
    ? `<img class="thumb" src="/api/files/${it.file_id}/content?thumb=true" alt="" loading="lazy">`
    : '<div class="thumb pdf">PDF</div>';
}

function batchRow(b) {
  const [st, cls] = STATUS[b.status] || [lab(b.status), ''];
  const where = b.unit_id ? unitName(b.unit_id) : b.property_id ? by('properties', b.property_id)?.name : '호실 미지정';
  const sub = `${where} · ${b.items.length}개${b.shared_text ? ' + 텍스트' : ''} · ${SOURCE[b.source] || b.source} · ${fmt(b.created_at)} · ${owner(b.user_id)}`;
  return `<div class="listrow batchrow" data-action="batch:${b.id}">${thumb(b.items[0])}<div class="grow"><strong>${esc(docLabel(b.doc_type))}</strong>
    <span class="badge ${cls}">${esc(st)}</span><div class="muted break">${esc(sub)}</div></div></div>`;
}

function inboxPage() {
  const open = cached('inbox:open') || [];
  const done = cached('inbox:done') || [];
  return (
    card(
      '자료 올리기',
      `<div class="notice">사진·캡처·PDF를 올리면 원본이 먼저 안전하게 저장됩니다. 그다음 자료 유형과 호실을 골라 등록하세요.
      갤러리·카카오톡에서 <strong>공유 → 누니렌트</strong>로 보내도 여기로 들어옵니다(앱 설치 필요).</div>
      <div class="bigactions">${btn('촬영', 'inbox-pick:camera', 'primary')}${btn('앨범·파일 선택', 'inbox-pick:album', 'primary')}${btn('텍스트 붙여넣기', 'inbox-text')}</div>`,
    ) +
    card(`정리할 자료 (${open.length})`, open.map(batchRow).join('') || empty('정리할 자료가 없습니다.')) +
    card('최근 등록', done.map(batchRow).join('') || empty('최근 등록한 자료가 없습니다.'))
  );
}

async function loadInbox() {
  const [open, done] = await Promise.all([api('/intake/batches?state=open'), api('/intake/batches?state=done&limit=15')]);
  S.cache['inbox:open'] = open;
  S.cache['inbox:done'] = done;
}

// ── 묶음 편집 ─────────────────────────────────────────
function floorOf(u) {
  if (u.floor) return String(u.floor).replace(/층$/, '') + '층';
  const m = String(u.number).match(/^(B?\d+?)\d{2}$/);
  return m ? m[1] + '층' : '기타';
}

function chip(label, act, on, extra = '') {
  return `<button type="button" class="chip pick ${on ? 'on' : ''} ${extra}" data-action="${esc(act)}" aria-pressed="${on}">${esc(label)}</button>`;
}

function summaryLine(b) {
  const missing = (t) => `<span class="missing">${esc(t)}</span>`;
  const parts = [
    b.doc_type ? esc(docLabel(b.doc_type)) : missing('자료 유형 미선택'),
    b.unit_id ? esc(unitName(b.unit_id)) : needsUnit(b.doc_type) ? missing('호실 미선택') : esc(by('properties', b.property_id)?.name || '건물 전체'),
    b.lease_id ? esc('계약: ' + (tenant(by('leases', b.lease_id)?.tenant_id)?.name || '')) : '계약 연결 안 함',
  ];
  return `<div class="summaryline">${parts.join(' · ')}</div>`;
}

function itemsSection(b) {
  const n = b.items.length;
  const tiles = b.items
    .map((it, i) => {
      const on = S.sel.has(it.id);
      const img = it.mime.startsWith('image/') ? `<img src="/api/files/${it.file_id}/content?thumb=true" alt="${i + 1}번 자료" loading="lazy">` : '<div class="pdf">PDF</div>';
      return `<div class="tile ${on ? 'selected' : ''}"><button type="button" class="tilepick" data-action="b-sel:${it.id}" aria-pressed="${on}">${img}<span class="num">${i + 1}</span>${it.reused ? '<span class="badge reused">기존 파일</span>' : ''}</button>
        <div class="tilebar">${i > 0 ? btn('↑', 'b-move:' + it.id + ':-1', 'quiet') : ''}${i < n - 1 ? btn('↓', 'b-move:' + it.id + ':1', 'quiet') : ''}<a class="btn quiet" href="/api/files/${it.file_id}/content" target="_blank" rel="noopener">원본</a>${btn('빼기', 'b-del:' + it.id, 'quiet')}</div></div>`;
    })
    .join('');
  const text = b.shared_text ? `<div class="sharedtext break"><div class="eyebrow">공유받은 텍스트</div>${esc(b.shared_text)}</div>` : '';
  const sel = [...S.sel].filter((id) => b.items.some((it) => it.id === id)).length;
  return card(
    `자료 ${n}개`,
    `${n ? '<div class="notice">사진을 누르면 선택됩니다. 다른 호실·유형의 사진은 선택한 뒤 <strong>나누기</strong>로 새 묶음을 만드세요.</div>' : ''}<div class="tiles">${tiles}</div>${text}${n || text ? '' : empty('파일이 없습니다.')}
    <div class="bigactions small">${btn('촬영 추가', 'b-add:camera')}${btn('사진 추가', 'b-add:album')}${sel ? btn(`선택 ${sel}개 나누기`, 'b-split', 'primary') : ''}</div>`,
  );
}

function typeSection(b) {
  const recent = prefs.recentTypes();
  const chips = DOC_TYPES.map(([k, t]) => chip(t, 'b-type:' + k, b.doc_type === k, recent[0] === k && b.doc_type !== k ? 'recent' : '')).join('');
  return card('자료 유형', `<div class="chips picker">${chips}</div>`);
}

function roomSection(b) {
  const props = list('properties');
  const pid = b.property_id || (b.unit_id && unit(b.unit_id)?.property_id) || prefs.property || (props.length === 1 ? props[0].id : null);
  const propChips = props.length > 1 ? `<div class="chips picker">${props.map((p) => chip(p.name, 'b-prop:' + p.id, p.id === pid)).join('')}</div>` : '';
  const units = list('units')
    .filter((u) => !pid || u.property_id === pid)
    .sort((a, c) => a.number.localeCompare(c.number, 'ko', { numeric: true }));
  const recent = prefs
    .recentUnits()
    .filter((id) => id !== b.unit_id && units.some((u) => u.id === id))
    .slice(0, 4);
  const recentHtml = recent.length
    ? `<div class="chips picker"><span class="muted small">최근</span>${recent.map((id) => chip(unit(id).number + '호', 'b-unit:' + id, false, 'recent')).join('')}</div>`
    : '';
  const floors = {};
  for (const u of units) (floors[floorOf(u)] ||= []).push(u);
  const grid = Object.entries(floors)
    .sort(([a], [c]) => a.localeCompare(c, 'ko', { numeric: true }))
    .map(([f, us]) => `<div class="floorrow"><span class="floor">${esc(f)}</span><div class="chips picker">${us.map((u) => chip(u.number, 'b-unit:' + u.id, u.id === b.unit_id)).join('')}</div></div>`)
    .join('');
  const none = needsUnit(b.doc_type) ? '' : `<div class="chips picker">${chip('호실 없음 (건물 전체)', 'b-unit:0', !b.unit_id)}</div>`;
  return card('건물 · 호실', propChips + recentHtml + (grid || empty('호실을 먼저 등록하세요.')) + none);
}

function leaseSection(b) {
  if (!b.unit_id) return '';
  const ls = list('leases')
    .filter((l) => l.unit_id === b.unit_id)
    .sort((a, c) => (a.status === 'active' ? -1 : 0) - (c.status === 'active' ? -1 : 0) || (c.start_date || '').localeCompare(a.start_date || ''));
  const chips = ls
    .map((l) => chip(`${tenant(l.tenant_id)?.name || '세입자 미상'} ${l.start_date || '?'}~${l.end_date || '?'} (${lab(l.status)})`, 'b-lease:' + l.id, l.id === b.lease_id, l.status === 'active' && l.id !== b.lease_id ? 'recent' : ''))
    .join('');
  return card('관련 계약', `<div class="chips picker">${chips}${chip('연결 안 함', 'b-lease:0', !b.lease_id)}</div>`);
}

function optionFields(b) {
  const t = b.doc_type;
  const u = b.unit_id;
  if (t === 'room_photo')
    return [
      field('category', '분류', 'suggest', optionValues('photo_category')),
      field('purpose', '촬영 목적', 'suggest', optionValues('photo_purpose')),
      field('captured_at', '촬영일시 (비우면 사진 정보(EXIF) 사용)', 'datetime-local'),
      field('title', '제목 (비우면 "호실 사진")'),
      field('note', '상태 / 설명', 'textarea'),
    ];
  if (t === 'conversation') {
    const convs = (cached('convs:' + u) || []).map((c) => [c.id, `${c.title || c.topic || '제목 없음'} (${lab(c.channel)}, ${c.message_count}건)`]);
    return [
      field('conversation_id', '기존 대화에 추가 (비우면 새 대화)', 'select', convs),
      field('channel', '새 대화 채널', 'select', [['kakao', '카카오톡'], ['sms', '문자'], ['call', '통화'], ['other', '기타']]),
      field('topic', '업무 주제', 'suggest', optionValues('topic')),
      field('title', '새 대화 제목'),
      ...(b.shared_text ? [field('text_direction', '공유 텍스트 구분', 'select', [['in', '세입자 → 관리자'], ['out', '관리자 → 세입자'], ['memo', '메모']])] : []),
    ];
  }
  if (t === 'meter_electric' || t === 'meter_gas') {
    const kind = t.split('_')[1];
    const us = list('utilities').filter((x) => x.unit_id === u && x.kind === kind);
    return [
      field('utility_id', '계량기', 'select', us.map((x) => [x.id, `${lab(x.kind)} ${x.meter_no || x.customer_no || ''}${x.ended_on ? ' (종료)' : ''}`])),
      field('reading_value', '검침값 (사진과 비교해 확인, 비우면 사진만 등록)', 'text'),
      field('unit_label', '단위', 'suggest', kind === 'gas' ? ['㎥'] : ['kWh']),
      field('reading_date', '검침일', 'date'),
      field('reading_kind', '검침 구분', 'select', ['regular', 'move_in', 'move_out', 'replaced', 'reset'].map((k) => [k, lab(k)])),
      field('note', '메모', 'textarea'),
    ];
  }
  if (t === 'bill') {
    const us = list('utilities').filter((x) => !u || x.unit_id === u);
    return [
      field('utility_id', '공과금 (고르면 청구 내역 기록)', 'select', us.map((x) => [x.id, `${unitName(x.unit_id)} ${lab(x.kind)} ${x.customer_no || '고객번호 미등록'}${x.ended_on ? ' (종료)' : ''}`])),
      field('period_start', '청구 기간 시작', 'date'),
      field('period_end', '청구 기간 끝', 'date'),
      field('amount', '청구 금액', 'number'),
      field('due_date', '납부 기한', 'date'),
      field('paid_on', '납부일 (이미 냈으면)', 'date'),
      field('note', '메모', 'textarea'),
    ];
  }
  if (t === 'receipt') {
    const ts = list('tasks').filter((x) => (u ? x.unit_id === u : x.status !== 'done'));
    return [
      field('task_id', '관련 수리·업무 (고르면 연결)', 'select', ts.map((x) => [x.id, `${unitName(x.unit_id)} ${x.title} (${lab(x.status)})`])),
      field('amount', '금액', 'number'),
      field('date', '거래일', 'date'),
      field('vendor', '상호'),
      field('category', '지출 분류', 'suggest', ['수리비', '청소비', '소모품', '공과금', '기타']),
      field('apply_cost', '업무 비용에 반영 (비우면 안 함)', 'select', [['1', '반영 (금액을 업무 비용으로)']]),
      field('record_tx', '출금 거래로 기록 (비우면 안 함)', 'select', [['1', '기록 (장부에 출금 추가)']]),
      field('note', '메모', 'textarea'),
    ];
  }
  if (t === 'repair') {
    const ts = list('tasks').filter((x) => x.unit_id === u && x.status !== 'done');
    return [
      field('task_id', '기존 업무에 연결', 'select', ts.map((x) => [x.id, x.title])),
      field('task_title', '새 수리 업무 제목 (기존 업무가 없을 때)'),
      field('note', '내용', 'textarea'),
    ];
  }
  return [field('title', '제목'), field('note', '메모', 'textarea')];
}

const TYPE_NOTICE = {
  conversation: '캡처 이미지는 대화에 원본으로 연결됩니다. 아래 \'대화 내용\'에서 AI로 글자를 추출하거나 직접 입력한 뒤, 확인한 메시지만 등록됩니다.',
  contract: '관련 계약을 고르면 원본이 계약에 연결됩니다. AI가 읽은 값은 \'계약 정보에 반영\'을 눌러 계약 화면에서 확인 후 저장합니다(자동 변경 없음).',
  bank: '거래내역 캡처를 AI로 읽어 거래 후보를 만듭니다. 이미 등록된 거래·캡처끼리 겹친 거래는 빼 두고, 넣기로 둔 거래만 등록합니다. 수납 배분은 수납 화면에서 직접 합니다.',
  receipt: '수리 업무를 고르면 영수증이 연결되고, 고른 경우에만 업무 비용 반영·출금 거래 기록을 합니다. 아무것도 고르지 않으면 원본만 보관합니다.',
  bill: '공과금(고객번호)을 고르면 청구 내역(기간·금액·기한)이 기록되고, 고르지 않으면 원본만 보관합니다. 호실은 공과금 기록에서 정해집니다.',
};

function optionSection(b) {
  if (!b.doc_type) return '';
  const values = { ...(b.options || {}), conversation_id: b.conversation_id ?? '' };
  if ((b.doc_type === 'meter_electric' || b.doc_type === 'meter_gas') && !values.reading_date) values.reading_date = today();
  const prev = prefs.lastOptions(b.doc_type);
  const notice = TYPE_NOTICE[b.doc_type] ? `<div class="notice full">${esc(TYPE_NOTICE[b.doc_type])}</div>` : '';
  return card(
    docLabel(b.doc_type) + ' 등록 정보',
    `<form class="form" id="batchopts">${notice}${optionFields(b)
      .map((f) => fieldHtml(f, values))
      .join('')}</form>`,
    prev ? btn('이전 설정 사용', 'b-prev') : '',
  );
}

function batchPage() {
  const b = current();
  if (!b) return empty('묶음을 찾을 수 없습니다.') + btn('수집함으로', 'nav:inbox');
  const back = btn('← 수집함', 'nav:inbox', 'quiet') + (b.source === 'room' && b.unit_id ? btn('← ' + unitName(b.unit_id), 'room:' + b.unit_id, 'quiet') : '');
  if (b.status === 'done') {
    return `${back}${card('등록 완료', `${summaryLine(b)}<p class="muted">${fmt(b.completed_at)} 등록 · 파일 ${b.items.length}개</p>`, b.unit_id ? btn('호실 보기', 'room:' + b.unit_id) : '')}`;
  }
  const [st, cls] = STATUS[b.status] || [lab(b.status), ''];
  return `${back}<div class="card sticky">${summaryLine(b)}<span class="badge ${cls}">${esc(st)}</span></div>
    ${itemsSection(b)}${typeSection(b)}${roomSection(b)}${leaseSection(b)}${extractSection(b)}${bankSection(b)}${optionSection(b)}${reviewSection(b)}
    <div class="formfoot batchfoot">${btn('버리기', 'b-discard', 'quiet danger')}${btn('임시 보관', 'b-hold')}${btn('등록', 'b-register', 'primary')}</div>`;
}

async function loadBatch() {
  const b = await api('/intake/batches/' + S.batchId);
  S.cache[batchKey()] = b;
  if (b.doc_type === 'conversation' && b.unit_id) S.cache['convs:' + b.unit_id] = await api('/conversations?unit_id=' + b.unit_id);
  await loadReview(b);
}

// 화면의 입력값(유형별 설정)을 모은다. conversation_id 는 묶음 자체의 값.
function collect() {
  const b = current();
  const f = $('#batchopts');
  const options = { ...(b.options || {}) };
  const out = {};
  if (f) {
    for (const [k, v] of new FormData(f)) {
      if (k === 'conversation_id') out.conversation_id = v || null;
      else options[k] = v;
    }
  }
  out.options = options;
  return out;
}

// 선택을 바꿀 때마다 서버에 바로 저장한다(자동 임시 보관). 입력 중인 값도 함께 보낸다.
async function patch(values) {
  const saved = await api('/intake/batches/' + S.batchId, 'PUT', { ...collect(), ...values });
  S.cache[batchKey()] = saved;
  if (saved.doc_type === 'conversation' && saved.unit_id && !cached('convs:' + saved.unit_id)) {
    S.cache['convs:' + saved.unit_id] = await api('/conversations?unit_id=' + saved.unit_id);
  }
  render();
  return saved;
}

// 서버에 저장하지 않고 다시 그릴 때, 입력 중인 등록 정보를 화면 상태에 옮겨 둔다.
function keepInputs() {
  const opts = collect();
  S.cache[batchKey()].options = opts.options;
  if ('conversation_id' in opts) S.cache[batchKey()].conversation_id = opts.conversation_id;
  render();
}
setRerender(keepInputs);

export async function openBatch(id) {
  S.page = 'batch';
  S.batchId = Number(id);
  S.sel = new Set();
  await show();
  window.scrollTo(0, 0);
}

// 파일을 골라 새 묶음을 만들고 편집 화면을 연다. picked: pickFiles() 의 Promise (클릭 직후 호출해야 함)
export async function startBatch(picked, init) {
  const fs = await picked;
  if (!fs.length) return;
  const { id } = await api('/intake/batches', 'POST', init);
  const r = await uploadToBatch(id, fs);
  await openBatch(id);
  toast(uploadSummary(r));
}

async function upload(camera) {
  const picked = pickFiles({ camera });
  const fs = await picked;
  if (!fs.length) return;
  await patch({});
  const r = await uploadToBatch(S.batchId, fs);
  await show();
  toast(uploadSummary(r));
}

pages.inbox = { title: '수집함', render: inboxPage, load: loadInbox };
pages.batch = { title: '자료 등록', render: batchPage, load: loadBatch };

Object.assign(actions, {
  batch: (k) => openBatch(k),
  'inbox-pick': (k) => startBatch(pickFiles({ camera: k === 'camera' }), { source: 'inbox' }),
  'inbox-text': () =>
    form(
      '텍스트 붙여넣기',
      [field('shared_text', '대화·메모 내용 (원문 그대로)', 'textarea', null, true)],
      {},
      async (x) => {
        const { id } = await api('/intake/batches', 'POST', { source: 'inbox', doc_type: 'conversation', shared_text: x.shared_text });
        close();
        await openBatch(id);
        return false;
      },
    ),
  // 호실 화면에서 바로 등록: 유형·호실을 미리 채운 묶음 (k=유형, z=호실)
  quick: (k, z) => startBatch(pickFiles(), { source: 'room', doc_type: k, unit_id: Number(z) }),
  // 계량기별 사진 검침 (k=계량기 id)
  quickmeter: (k) => {
    const u = by('utilities', k);
    return startBatch(pickFiles(), { source: 'room', doc_type: 'meter_' + u.kind, unit_id: u.unit_id, options: { utility_id: String(u.id) } });
  },
  quickbill: (k) => {
    const u = by('utilities', k);
    return startBatch(pickFiles(), { source: 'room', doc_type: 'bill', unit_id: u.unit_id, options: { utility_id: String(u.id) } });
  },
  'b-type': (k) => patch({ doc_type: k }),
  'b-prop': (k) => {
    prefs.property = Number(k);
    const b = current();
    return patch({ property_id: Number(k), unit_id: b.unit_id && unit(b.unit_id)?.property_id !== Number(k) ? null : b.unit_id });
  },
  'b-unit': (k) => patch({ unit_id: Number(k) || null }),
  'b-lease': (k) => patch({ lease_id: Number(k) || null }),
  'b-prev': () => {
    const prev = prefs.lastOptions(current().doc_type) || {};
    const f = $('#batchopts');
    for (const [k, v] of Object.entries(prev)) if (f.elements[k]) f.elements[k].value = v;
    toast('이전 설정을 채웠습니다. 확인 후 등록하세요.');
  },
  'b-sel': (k) => {
    const id = Number(k);
    if (S.sel.has(id)) S.sel.delete(id);
    else S.sel.add(id);
    keepInputs();
  },
  'b-move': async (k, z) => {
    const ids = current().items.map((it) => it.id);
    const i = ids.indexOf(Number(k));
    const j = i + Number(z);
    if (i < 0 || j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    await patch({});
    await api(`/intake/batches/${S.batchId}/order`, 'PUT', { item_ids: ids });
    await show();
  },
  'b-del': async (k) => {
    if (!confirm('이 파일을 묶음에서 뺄까요? 다른 곳에 쓰이지 않는 파일은 원본도 지워집니다.')) return;
    await patch({});
    await api('/intake/items/' + k, 'DELETE');
    S.sel.delete(Number(k));
    await show();
  },
  'b-add': (k) => upload(k === 'camera'),
  'b-split': async () => {
    const ids = current()
      .items.map((it) => it.id)
      .filter((id) => S.sel.has(id));
    await patch({});
    const { id } = await api(`/intake/batches/${S.batchId}/split`, 'POST', { item_ids: ids });
    toast(`${ids.length}개를 새 묶음으로 옮겼습니다. 새 묶음을 엽니다.`);
    await openBatch(id);
  },
  'b-hold': async () => {
    const b = await patch({});
    toast(b.status === 'held' ? '임시 보관했습니다. 수집함에서 이어서 등록할 수 있습니다.' : '임시 보관했습니다. 등록하려면 빠진 정보를 채워 주세요.');
    await go('inbox');
  },
  'b-discard': async () => {
    if (!confirm('이 묶음을 버릴까요? 다른 곳에 등록되지 않은 원본 파일도 함께 지워집니다.')) return;
    const b = current();
    await api('/intake/batches/' + S.batchId, 'DELETE');
    toast('버렸습니다.');
    if (b.source === 'room' && b.unit_id) return actions.room(b.unit_id);
    return go('inbox');
  },
  'b-analyze': async () => {
    await patch({});
    const r = await api(`/intake/batches/${S.batchId}/analyze`, 'POST');
    toast(`글자 추출을 시작했습니다 (${r.created}장${r.reused ? `, ${r.reused}장은 이전 결과 재사용` : ''}).`);
    await show();
  },
  'b-register': async () => {
    const b = await patch({});
    const body = {};
    if (b.doc_type === 'conversation') {
      if (analysisPending(b) && !confirm('글자 추출이 아직 끝나지 않았습니다. 지금 등록하면 추출 결과 없이 캡처만 대화에 연결됩니다. 등록할까요?')) return;
      body.messages = confirmedMessages();
    }
    if (b.doc_type === 'bank') {
      if (analysisPending(b) && !confirm('거래내역을 아직 읽는 중입니다. 지금 등록하면 원본만 보관됩니다. 등록할까요?')) return;
      body.transactions = confirmedTransactions();
    }
    let r;
    try {
      r = await api(`/intake/batches/${S.batchId}/register`, 'POST', body);
    } catch (err) {
      // 428: 검침값 경고(직전보다 작음 등) — 사용자가 확인하면 그대로 저장
      if (err.status !== 428 || !confirm(err.message + '\n\n확인했으면 그대로 등록할까요?')) throw err;
      r = await api(`/intake/batches/${S.batchId}/register`, 'POST', { ...body, confirm_warnings: true });
    }
    prefs.remember(b.unit_id, b.doc_type, b.options);
    const msgs = r.messages
      ? ` (메시지 ${r.messages}개)`
      : r.transactions
        ? ` (거래 ${r.transactions.length}건${r.skipped ? `, 이미 있는 거래 ${r.skipped}건 제외` : ''})`
        : '';
    toast(`${docLabel(b.doc_type)} ${r.files.length}개${msgs}를 ${b.unit_id ? unitName(b.unit_id) : '건물 자료'}에 등록했습니다.`);
    S.rv = null;
    S.bk = null;
    S.D = await api('/data'); // 검침·고지서·업무 등 장부가 바뀌었을 수 있다
    if (b.source === 'room' && b.unit_id) {
      await actions.room(b.unit_id);
      return actions.tab(TAB_FOR[b.doc_type] || 'photos');
    }
    if (b.doc_type === 'bank' && r.transactions?.some((id) => by('transactions', id)?.direction === 'in')) return go('payments'); // 입금은 수납 배분으로
    return go('inbox');
  },
});
