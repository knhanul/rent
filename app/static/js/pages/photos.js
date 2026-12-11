// 호실 사진·문서: 촬영일 순 목록, 등록, 정보 수정, 두 장 비교
// 사진 목록은 /api/data 에 없고 탭을 열 때 /api/files?unit_id= 로 받는다.

import { api } from '../api.js';
import { S, active, cached, leaseName, list, optionValues, owner } from '../store.js';
import { btn, card, empty, field, form, modal, toast } from '../ui.js';
import { esc, fmt } from '../util.js';
import { actions, render } from '../view.js';
import { addRoomTab } from './rooms.js';

const key = (unitId) => 'files:' + unitId;
const filesOf = (unitId) => cached(key(unitId)) || [];
const fileById = (id) => filesOf(S.roomId).find((f) => f.id === Number(id));

async function load(unitId) {
  S.cache[key(unitId)] = await api('/files?unit_id=' + unitId);
}

const SOURCE = { exif: 'EXIF', manual: '직접 입력' };

function photoCard(f) {
  const isImage = f.mime.startsWith('image/');
  const preview = isImage
    ? `<a href="/api/files/${f.id}/content" target="_blank" rel="noopener"><img src="/api/files/${f.id}/content?thumb=true" alt="${esc(f.title)}" loading="lazy"></a>`
    : '<div class="empty">PDF 문서</div>';
  const pick = isImage
    ? btn(S.compareIds.includes(f.id) ? '선택 해제' : '비교 선택', 'pick:' + f.id)
    : `<a class="btn" href="/api/files/${f.id}/content">다운로드</a>`;
  return `<article class="photo">${preview}<div class="meta"><strong>${esc(f.title)}</strong>
    <div class="muted">${esc(f.category)} · ${esc(f.purpose)}</div>
    <div class="muted">촬영 ${fmt(f.captured_at)} (${esc(SOURCE[f.capture_source] || '미확인')})</div>
    <div class="muted">등록 ${fmt(f.created_at)} · ${esc(owner(f.user_id))}</div>
    <div class="small break">${esc(f.note)}</div>
    <div class="actions">${btn('정보 수정', 'fileedit:' + f.id)}${pick}</div></div></article>`;
}

function photoTab(unitId) {
  const fs = filesOf(unitId)
    .slice()
    .sort((a, b) => (b.captured_at || '').localeCompare(a.captured_at || '') || b.id - a.id);
  return card(
    '호실 사진 및 문서',
    `<div class="notice">촬영일을 기준으로 정렬합니다. 촬영일 미확인 사진은 등록일과 구분됩니다. 비교할 사진 두 장을 선택하세요.</div>
    <div class="photos">${fs.map(photoCard).join('')}</div>${fs.length ? '' : empty()}`,
    btn('전후 비교', 'cmpgroup') + btn(`사진 비교 (${S.compareIds.length}/2)`, 'compare') + btn('한 장 등록', 'photo:' + unitId) + btn('여러 장 등록', 'quick:room_photo:' + unitId, 'primary'),
  );
}

function photoForm(unitId, readingId) {
  const l = active(unitId);
  form(
    '호실 사진·문서 등록',
    [
      field('kind', '파일 유형', 'select', [['photo', '사진'], ['document', '문서']], true),
      field('title', '제목', 'text', null, true),
      field('category', '분류', 'suggest', optionValues('photo_category')),
      field('purpose', '촬영 목적', 'suggest', optionValues('photo_purpose')),
      field('captured_at', '촬영일시 (미입력 시 EXIF 확인)', 'datetime-local'),
      field('lease_id', '관련 계약', 'select', list('leases').filter((x) => x.unit_id === unitId).map((x) => [x.id, leaseName(x.id) + ' ' + (x.start_date || '')])),
      field('task_id', '관련 수리·업무', 'select', list('tasks').filter((t) => t.unit_id === unitId).map((t) => [t.id, t.title])),
      field('file', '원본 파일', 'file', 'image/jpeg,image/png,image/webp,application/pdf', true),
      field('note', '상태 / 설명', 'textarea'),
    ],
    { kind: 'photo', lease_id: l?.id, category: readingId ? '계량기' : '' },
    (x, fd) => {
      fd.set('unit_id', unitId);
      if (readingId) fd.set('reading_id', readingId);
      return api('/files', 'POST', fd);
    },
    '<div class="notice full">스마트폰에서 사진을 선택하거나 촬영할 수 있습니다. JPG/PNG/WebP/PDF, 최대 20MB. EXIF가 없으면 촬영일 미확인으로 저장됩니다.</div>',
  );
}

// 입주/퇴실, 수리 전/후처럼 촬영 목적 두 개를 골라 같은 분류끼리 나란히 본다
const CMP = { a: null, b: null };
const images = () => filesOf(S.roomId).filter((f) => f.mime.startsWith('image/'));
const purposes = () => [...new Set(images().map((f) => f.purpose || '목적 미입력'))];

function guess(ps, words) {
  return ps.find((p) => words.some((w) => p.includes(w)));
}

function thumb(f) {
  return `<a href="/api/files/${f.id}/content" target="_blank" rel="noopener"><img src="/api/files/${f.id}/content?thumb=true" alt="${esc(f.title)}" loading="lazy"></a>
    <div class="small">${esc(f.title)} · ${f.captured_at ? fmt(f.captured_at) : '촬영일 미확인'}</div>${f.note ? `<div class="small muted break">${esc(f.note)}</div>` : ''}`;
}

function groupCompare() {
  const ps = purposes();
  if (ps.length < 2) throw Error('촬영 목적이 두 가지 이상인 사진이 있어야 비교할 수 있습니다. 사진 정보에서 촬영 목적(입주, 퇴실, 수리 전, 수리 후 등)을 지정하세요.');
  if (!ps.includes(CMP.a)) CMP.a = guess(ps, ['입주', '수리 전', '전']) || ps[0];
  if (!ps.includes(CMP.b) || CMP.b === CMP.a) CMP.b = guess(ps.filter((p) => p !== CMP.a), ['퇴실', '수리 후', '후']) || ps.find((p) => p !== CMP.a);
  const pick = (side) =>
    `<div class="chips">${ps.map((p, i) => btn(p, `cmpset:${side}:${i}`, CMP[side] === p ? 'primary' : '')).join('')}</div>`;
  const of = (p, c) =>
    images()
      .filter((f) => (f.purpose || '목적 미입력') === p && (f.category || '분류 미입력') === c)
      .sort((x, y) => (x.captured_at || '').localeCompare(y.captured_at || ''));
  const cats = [...new Set(images().filter((f) => [CMP.a, CMP.b].includes(f.purpose || '목적 미입력')).map((f) => f.category || '분류 미입력'))].sort();
  const rows = cats
    .map((c) => {
      const col = (p) => of(p, c).map(thumb).join('') || '<div class="empty">사진 없음</div>';
      return `<h3>${esc(c)}</h3><div class="cmpgrid"><div>${col(CMP.a)}</div><div>${col(CMP.b)}</div></div>`;
    })
    .join('');
  modal(
    '전후 사진 비교',
    `<div class="card"><div class="muted">왼쪽</div>${pick('a')}<div class="muted">오른쪽</div>${pick('b')}
    <div class="cmpgrid cmphead"><strong>${esc(CMP.a)}</strong><strong>${esc(CMP.b)}</strong></div>${rows || empty('비교할 사진이 없습니다.')}</div>`,
  );
}

addRoomTab({ key: 'photos', label: '사진·문서', render: photoTab, load });

Object.assign(actions, {
  photo: (k, z) => photoForm(Number(k), Number(z) || null),
  fileedit: (k) => {
    const f = fileById(k);
    form(
      '사진 정보 수정',
      [
        field('title', '제목', 'text', null, true),
        field('category', '분류', 'suggest', optionValues('photo_category')),
        field('purpose', '촬영 목적', 'suggest', optionValues('photo_purpose')),
        field('captured_at', '촬영일시', 'datetime-local'),
        field('note', '설명', 'textarea'),
      ],
      { ...f, captured_at: f.captured_at?.slice(0, 16) },
      (x) => api('/files/' + k + '/metadata', 'PUT', x),
    );
  },
  cmpgroup: () => groupCompare(),
  cmpset: (side, i) => {
    CMP[side] = purposes()[Number(i)];
    groupCompare();
  },
  pick: (k) => {
    const id = Number(k);
    if (S.compareIds.includes(id)) S.compareIds = S.compareIds.filter((i) => i !== id);
    else if (S.compareIds.length < 2) S.compareIds.push(id);
    else toast('두 장만 선택할 수 있습니다.');
    render();
  },
  compare: () => {
    if (S.compareIds.length !== 2) throw Error('사진 두 장을 선택하세요.');
    const body = S.compareIds
      .map((i) => {
        const f = fileById(i);
        return `<div><img src="/api/files/${i}/content?thumb=true" alt="${esc(f.title)}"><strong>${esc(f.title)}</strong>
          <p class="muted">${fmt(f.captured_at)}</p><p class="break">${esc(f.note)}</p></div>`;
      })
      .join('');
    modal('호실 사진 비교', `<div class="card compare">${body}</div>`);
  },
});
