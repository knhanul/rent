// 화면 조각(HTML 문자열)과 모달·폼·알림.
// 모든 사용자 값은 esc()로 감싼다. data-action="이름:값:값" 버튼은 main.js가 처리한다.

import { esc, lab } from './util.js';
import { list } from './store.js';

export const $ = (s) => document.querySelector(s);

let toastTimer;
export function toast(msg) {
  const t = $('#toast');
  t.textContent = msg;
  t.style.display = 'block';
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.style.display = 'none'), 5000);
}

export const btn = (label, act, cls = '') =>
  `<button type="button" class="${cls}" data-action="${esc(act)}">${esc(label)}</button>`;
export const badge = (v, cls = '') => `<span class="badge ${cls}">${esc(lab(v))}</span>`;
export const empty = (s = '등록된 기록이 없습니다.') => `<div class="empty">${esc(s)}</div>`;
export const card = (title, body, actions = '') =>
  `<section class="card"><div class="listrow"><h2>${esc(title)}</h2><div class="actions">${actions}</div></div>${body}</section>`;
export const row = (title, sub, actions = '') =>
  `<div class="listrow"><div><strong>${esc(title)}</strong><div class="muted break">${esc(sub)}</div></div><div class="actions">${actions}</div></div>`;

export function table(headers, rows) {
  if (!rows.length) return empty();
  const head = headers.map((h) => `<th>${esc(h)}</th>`).join('');
  const body = rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join('')}</tr>`).join('');
  return `<div class="tablewrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

// ── 폼 ──────────────────────────────────────────────
// type: text / number / date / month / datetime-local / time / textarea / select / file / suggest(직접 입력 + 추천 목록)
export const field = (key, label, type = 'text', options = null, required = false) => ({ key, label, type, options, required });
export const opts = (k, fn) => list(k).map((r) => [r.id, fn(r)]);
export const choices = (a) => a.map((x) => [x, lab(x)]);

export function fieldHtml(f, v) {
  const value = v[f.key] ?? '';
  const id = 'field-' + f.key;
  const req = f.required ? ' required' : '';
  const full = f.type === 'textarea' || f.type === 'file' ? ' full' : '';
  let input;
  if (f.type === 'select') {
    const options = (f.options || [])
      .map(([a, b]) => `<option value="${esc(a)}"${String(a) === String(value) ? ' selected' : ''}>${esc(b)}</option>`)
      .join('');
    input = `<select id="${id}" name="${f.key}"${req}><option value="">선택</option>${options}</select>`;
  } else if (f.type === 'textarea') {
    input = `<textarea id="${id}" name="${f.key}"${req}>${esc(value)}</textarea>`;
  } else if (f.type === 'file') {
    input = `<input id="${id}" name="${f.key}" type="file" accept="${esc(f.options || '')}"${req}>`;
  } else if (f.type === 'suggest') {
    const items = (f.options || []).map((o) => `<option value="${esc(o)}">`).join('');
    input = `<input id="${id}" name="${f.key}" type="text" list="${id}-list" value="${esc(value)}"${req}><datalist id="${id}-list">${items}</datalist>`;
  } else {
    const num = f.type === 'number' ? ' min="0" step="1" inputmode="numeric"' : '';
    input = `<input id="${id}" name="${f.key}" type="${f.type}" value="${esc(value)}"${num}${req}>`;
  }
  return `<div class="field${full}"><label for="${id}">${esc(f.label)}${f.required ? ' *' : ''}</label>${input}</div>`;
}

export function modal(title, html) {
  $('#modal-body').innerHTML = `<header class="modalhead"><h2>${esc(title)}</h2>${btn('닫기', 'close', 'quiet')}</header>${html}`;
  if (!$('#modal').open) $('#modal').showModal();
}
export function close() {
  $('#modal').close();
}

// 저장 후 화면 새로고침 (view.js가 등록)
let afterSave = async () => {};
export function setAfterSave(fn) {
  afterSave = fn;
}

export function form(title, fs, values, submit, extra = '') {
  modal(
    title,
    `<form class="form" id="dialogform">${extra}${fs.map((f) => fieldHtml(f, values)).join('')}<div class="formfoot">${btn('취소', 'close')}<button class="primary" type="submit">저장</button></div></form>`,
  );
  $('#dialogform').onsubmit = async (e) => {
    e.preventDefault();
    const b = e.target.querySelector('[type=submit]');
    b.disabled = true;
    try {
      const x = Object.fromEntries(new FormData(e.target));
      let result;
      try {
        result = await submit(x, new FormData(e.target));
      } catch (err) {
        // 428: 저장 전 확인이 필요한 경고(예: 검침값이 직전보다 작음)
        if (err.status !== 428 || !confirm(err.message + '\n\n확인했으면 그대로 저장할까요?')) throw err;
        const fd = new FormData(e.target);
        fd.set('confirm_warnings', 'true');
        result = await submit({ ...x, confirm_warnings: true }, fd);
      }
      if (result !== false) {
        close();
        await afterSave(result);
        toast(result?.duplicate ? '이미 등록된 파일이라 기존 파일에 연결했습니다.' : '저장되었습니다.');
      }
    } catch (err) {
      toast(err.message);
    } finally {
      b.disabled = false;
    }
  };
}

// 고르기 칩(필터·선택). on 이면 강조
export const chip = (label, act, on = false, extra = '') =>
  `<button type="button" class="chip pick ${on ? 'on' : ''} ${extra}" data-action="${esc(act)}" aria-pressed="${on}">${esc(label)}</button>`;
