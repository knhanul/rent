// 세입자 대화: 대화 묶음 목록, 메신저형 보기, 직접 입력(문자·카톡·통화 메모)
// 캡처에서 추출해 확인·등록한 메시지도 같은 화면에 표시된다(근거 원본 이미지 링크·중복 의심 표시). AI 요약은 따로 표시.

import { api } from '../api.js';
import { S, active, cached, leaseName, list, optionValues, unitName } from '../store.js';
import { btn, card, choices, empty, field, form, modal, opts, toast } from '../ui.js';
import { esc, lab, today } from '../util.js';
import { actions, pages, refresh } from '../view.js';
import { addRoomTab } from './rooms.js';

const key = (unitId) => 'convs:' + (unitId || 'all');

async function load(unitId) {
  S.cache[key(unitId)] = await api('/conversations' + (unitId ? '?unit_id=' + unitId : ''));
}

function convList(unitId) {
  const cs = cached(key(unitId)) || [];
  const body =
    cs
      .map((c) => {
        const title = c.title || c.topic || '제목 없음';
        const where = unitId ? '' : unitName(c.unit_id) + ' · ';
        const sub = `${where}${lab(c.channel)}${c.topic ? ' · ' + c.topic : ''} · 메시지 ${c.message_count}건 · 최근 ${c.last_message_date || '날짜 미상'}`;
        return `<div class="listrow convrow" data-action="conv:${c.id}"><div><strong>${esc(title)}</strong>
          <div class="muted break">${esc(sub)}</div>${c.summary ? `<div class="small break">${esc(c.summary)}</div>` : ''}</div>
          <div class="actions">${btn('보기', 'conv:' + c.id)}</div></div>`;
      })
      .join('') || empty('등록된 대화가 없습니다.');
  const capture = unitId ? btn('캡처 등록', 'quick:conversation:' + unitId, 'primary') : btn('캡처 등록', 'nav:inbox', 'primary');
  return card('세입자 대화', body, btn('직접 입력', 'conv-new:' + (unitId || '')) + capture);
}

function bubble(m) {
  const when = [m.sent_date, m.sent_time || m.time_text].filter(Boolean).join(' ') || '시각 미상';
  const cls = ['bubble', m.direction, m.dup_state === 'suspect' ? 'suspect' : ''].join(' ');
  const source =
    (m.file_id ? ` · <a href="/api/files/${m.file_id}/content" target="_blank" rel="noopener">캡처 원본</a>` : '') +
    (m.dup_state === 'suspect' ? ' · 중복 의심' : '');
  const who = m.direction === 'memo' ? '메모 · ' : m.sender_name ? esc(m.sender_name) + ' · ' : '';
  return `<div class="${cls}">${esc(m.body)}<span class="meta">${who}${esc(when)}${source}</span></div>`;
}

export async function openConversation(id) {
  const c = await api('/conversations/' + id);
  let lastDay = null;
  const chat = c.messages
    .map((m) => {
      const day = m.sent_date && m.sent_date !== lastDay ? `<div class="day">${esc(m.sent_date)}</div>` : '';
      if (m.sent_date) lastDay = m.sent_date;
      return day + bubble(m);
    })
    .join('');
  const captures = c.captures.length
    ? `<div class="captures">${c.captures.map((id, i) => `<a href="/api/files/${id}/content" target="_blank" rel="noopener"><img src="/api/files/${id}/content?thumb=true" alt="캡처 ${i + 1}" loading="lazy"></a>`).join('')}</div>`
    : '';
  const summary = c.summary
    ? `<p class="summary break">${c.summary_source === 'ai' ? '<span class="badge warn">AI 요약</span>' : '<span class="badge">요약</span>'}${esc(c.summary)}</p>`
    : '';
  modal(
    c.title || c.topic || '대화',
    `<div class="card"><div class="muted">${esc(c.lease_id ? leaseName(c.lease_id) : unitName(c.unit_id))} · ${esc(lab(c.channel))}${c.topic ? ' · ' + esc(c.topic) : ''}</div>
    ${summary}${captures}<div class="chat">${chat || '<div class="empty">메시지가 없습니다.</div>'}</div>
    <div class="actions">${btn('정보 수정', 'conv-edit:' + id)}${S.D.ai?.configured && c.messages.length ? btn('AI 요약', 'conv-sum:' + id) : ''}${btn('메시지 추가', 'conv-msg:' + id, 'primary')}</div></div>`,
  );
  return c;
}

const messageFields = [
  field('sent_date', '날짜', 'date'),
  field('sent_time', '시각', 'time'),
  field('direction', '구분', 'select', [['in', '세입자 → 관리자'], ['out', '관리자 → 세입자'], ['memo', '메모 (통화 등)']], true),
  field('body', '대화 내용 (원문 그대로)', 'textarea', null, true),
];

function convFields(unitId) {
  const leases = list('leases').filter((l) => !unitId || l.unit_id === unitId);
  return [
    ...(unitId ? [] : [field('unit_id', '호실', 'select', opts('units', (r) => unitName(r.id)), true)]),
    field('lease_id', '관련 계약', 'select', leases.map((l) => [l.id, leaseName(l.id) + ' / ' + (l.start_date || '미확인')])),
    field('channel', '채널', 'select', choices(['sms', 'kakao', 'call', 'other']), true),
    field('topic', '업무 주제', 'suggest', optionValues('topic')),
    field('title', '제목'),
    field('counterpart', '상대방'),
  ];
}

// 저장 후 대화 창을 다시 열어 이어서 볼 수 있게 한다(폼은 닫지 않음 → false 반환).
async function saveAndReopen(promise, id) {
  const r = await promise;
  await refresh();
  await openConversation(id || r.id);
  toast('저장되었습니다.');
  return false;
}

pages.messages = { title: '세입자 대화', render: () => convList(null), load: () => load(null) };
addRoomTab({ key: 'messages', label: '대화', render: convList, load });

Object.assign(actions, {
  conv: (k) => openConversation(Number(k)),
  'conv-sum': async (k, z, el) => {
    el.disabled = true;
    el.textContent = '요약 중…';
    try {
      await api('/conversations/' + k + '/summarize', 'POST');
    } finally {
      el.disabled = false;
    }
    await refresh();
    await openConversation(Number(k));
    toast('AI 요약을 저장했습니다. 원문 메시지는 바뀌지 않습니다.');
  },
  'conv-new': (k) => {
    const unitId = Number(k) || null;
    form(
      '대화 등록',
      [...convFields(unitId), ...messageFields],
      { channel: 'sms', direction: 'in', sent_date: today(), lease_id: unitId ? active(unitId)?.id : '' },
      (x) => saveAndReopen(api('/conversations', 'POST', { ...x, unit_id: unitId || x.unit_id })),
      '<div class="notice full">대화 묶음을 만들고 첫 메시지를 직접 기록합니다. 카카오톡·문자 캡처 이미지는 \'캡처 등록\'으로 올리세요.</div>',
    );
  },
  'conv-msg': (k) =>
    form('메시지 추가', messageFields, { direction: 'in', sent_date: today() }, (x) =>
      saveAndReopen(api('/conversations/' + k + '/messages', 'POST', x), Number(k)),
    ),
  'conv-edit': async (k) => {
    const c = await api('/conversations/' + k);
    form(
      '대화 정보 수정',
      [...convFields(c.unit_id), field('summary', '요약 (직접 입력)', 'textarea')],
      c,
      (x) => saveAndReopen(api('/conversations/' + k, 'PUT', x), Number(k)),
    );
  },
});
