// 첨부자료: 등록된 모든 원본 파일을 자료 유형별로 본다(호실·계약·대화 연결 표시).

import { api } from '../api.js';
import { S, cached, owner, unitName } from '../store.js';
import { btn, card, empty } from '../ui.js';
import { esc, fmt } from '../util.js';
import { actions, pages, show } from '../view.js';
import { DOC_TYPES, docLabel } from './inbox.js';

const LIMIT = 300;
const LINK = { conversation: '대화', reading: '검침', task: '업무', lease: '계약', transaction: '거래', bill: '고지서', settlement: '정산', renewal: '갱신' };
S.fileType = '';

function tile(f) {
  const img = f.mime.startsWith('image/')
    ? `<img src="/api/files/${f.id}/content?thumb=true" alt="${esc(f.title)}" loading="lazy">`
    : '<div class="empty">PDF 문서</div>';
  const linked = (f.links || []).map((l) => LINK[l.type] || l.type).join(', ');
  return `<article class="photo"><a href="/api/files/${f.id}/content" target="_blank" rel="noopener">${img}</a><div class="meta">
    <strong>${esc(f.title || f.original_name)}</strong>
    <div class="muted">${esc(docLabel(f.doc_type) === '유형 미지정' ? f.category || '분류 없음' : docLabel(f.doc_type))} · ${esc(f.unit_id ? unitName(f.unit_id) : '건물 전체')}</div>
    <div class="muted">촬영 ${fmt(f.captured_at)} · 등록 ${fmt(f.created_at)} · ${esc(owner(f.user_id))}</div>
    ${linked ? `<div class="small">연결: ${esc(linked)}</div>` : ''}<div class="actions">${btn('연결', 'filelinks:' + f.id)}</div></div></article>`;
}

function render() {
  const fs = cached('files:all') || [];
  const chips = [['', '전체'], ...DOC_TYPES]
    .map(([k, t]) => `<button type="button" class="chip pick ${S.fileType === k ? 'on' : ''}" data-action="filetype:${k}">${esc(t)}</button>`)
    .join('');
  const more = fs.length >= LIMIT ? `<div class="notice">최근 ${LIMIT}개만 표시합니다. 유형을 골라 좁혀 보세요.</div>` : '';
  return card('첨부자료', `<div class="chips">${chips}</div>${more}<div class="photos">${fs.map(tile).join('')}</div>${fs.length ? '' : empty()}`);
}

async function load() {
  S.cache['files:all'] = await api(`/files?limit=${LIMIT}${S.fileType ? '&doc_type=' + S.fileType : ''}`);
}

pages.files = { title: '첨부자료', render, load };

Object.assign(actions, {
  filetype: (k) => {
    S.fileType = k || '';
    return show();
  },
});
