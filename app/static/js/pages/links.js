// 업무 연결: 수리·정산·갱신 기록에 같은 호실의 대화·사진·첨부를 연결(복제 없이 연결만 추가)
// 사용자가 만든 연결만 해제할 수 있고, 등록할 때 생긴 근거 연결(캡처·계량기 사진 등)은 그대로 둔다.

import { api } from '../api.js';
import { S, cached } from '../store.js';
import { btn, empty, modal, row, toast } from '../ui.js';
import { esc, fmt } from '../util.js';
import { actions } from '../view.js';

const TITLE = { task: '시설·수리 업무', settlement: '퇴실 정산', renewal: '계약 갱신' };
const TYPE = { file: '사진·문서', conversation: '대화', renewal: '갱신', task: '업무', settlement: '정산', reading: '검침', bill: '고지서', lease: '계약' };
const ROLE = { capture: '캡처 원본', meter_photo: '계량기 사진', repair_photo: '수리 사진', contract: '계약서', bill: '고지서 원본' };

const linksKey = (type, id) => `links:${type}:${id}`;

export async function loadLinks(type, id) {
  S.cache[linksKey(type, id)] = await api(`/links?type=${type}&id=${id}`);
  return S.cache[linksKey(type, id)];
}

export const linksOf = (type, id) => cached(linksKey(type, id)) || [];

function linkedRow(type, id, unitId, x) {
  const open =
    x.type === 'conversation'
      ? btn('보기', 'conv:' + x.id)
      : x.type === 'file'
        ? `<a class="btn" href="/api/files/${x.id}/content" target="_blank" rel="noopener">원본</a>`
        : '';
  const thumb = x.type === 'file' && x.mime?.startsWith('image/') ? `<img class="linkthumb" src="/api/files/${x.id}/content?thumb=true" alt="">` : '';
  const off = x.removable ? btn('연결 해제', `unlink:${type}.${id}.${unitId}:${x.link_id}`) : '';
  return `<div class="linkrow">${thumb}${row(x.title, [TYPE[x.type] || x.type, ROLE[x.role] || '', x.date].filter(Boolean).join(' · '), open + off)}</div>`;
}

// 연결 자료 창: 연결된 목록 + 같은 호실의 대화·사진 중 골라 연결
export async function openLinks(type, id, unitId) {
  const [ls, convs, fs] = await Promise.all([
    loadLinks(type, id),
    api('/conversations?unit_id=' + unitId),
    api('/files?unit_id=' + unitId),
  ]);
  const has = new Set(ls.map((x) => x.type + ':' + x.id));
  const linked = ls.map((x) => linkedRow(type, id, unitId, x)).join('') || empty('연결된 자료가 없습니다.');
  const convRows =
    convs
      .filter((c) => !has.has('conversation:' + c.id))
      .map((c) => row(c.title || c.topic || '제목 없음', [c.topic, fmt(c.last_message_date)].filter(Boolean).join(' · '), btn('연결', `linkadd:${type}.${id}.${unitId}:conversation.${c.id}`)))
      .join('') || empty('연결할 대화가 없습니다.');
  const fileTiles =
    fs
      .filter((f) => !has.has('file:' + f.id))
      .map(
        (f) => `<article class="photo">${f.mime.startsWith('image/') ? `<img src="/api/files/${f.id}/content?thumb=true" alt="${esc(f.title)}" loading="lazy">` : '<div class="empty">PDF 문서</div>'}
        <div class="meta"><strong>${esc(f.title || f.original_name)}</strong><div class="muted">${esc([f.category, f.purpose].filter(Boolean).join(' · '))} · ${fmt(f.captured_at || f.created_at)}</div>
        <div class="actions">${btn('연결', `linkadd:${type}.${id}.${unitId}:file.${f.id}`)}</div></div></article>`,
      )
      .join('');
  modal(
    '연결 자료',
    `<div class="notice">${esc(TITLE[type] || type)} 기록에 같은 호실의 대화·사진·문서를 연결합니다. 자료는 복제되지 않고, 직접 만든 연결만 해제할 수 있습니다.</div>
    <section class="card"><h3>연결된 자료</h3>${linked}</section>
    <section class="card"><h3>대화 연결</h3>${convRows}</section>
    <section class="card"><h3>사진·문서 연결</h3><div class="photos">${fileTiles}</div>${fileTiles ? '' : empty('연결할 사진·문서가 없습니다.')}</section>`,
  );
}

// data-action 값은 두 칸만 쓰므로 '종류.번호.호실' 형태로 묶어 보낸다
const ctx = (k) => {
  const [type, id, unitId] = k.split('.');
  return [type, Number(id), Number(unitId)];
};
export const linksAction = (type, id, unitId) => `links:${type}.${id}.${unitId}`;

Object.assign(actions, {
  links: (k) => openLinks(...ctx(k)),
  linkadd: async (k, z) => {
    const [type, id, unitId] = ctx(k);
    const [bType, bId] = z.split('.');
    await api('/links', 'POST', { a_type: bType, a_id: Number(bId), b_type: type, b_id: id });
    toast('연결했습니다.');
    await openLinks(type, id, unitId);
  },
  unlink: async (k, z) => {
    if (!confirm('이 연결을 해제할까요? 자료 자체는 지워지지 않습니다.')) return;
    await api('/links/' + z, 'DELETE');
    await openLinks(...ctx(k));
  },
});
