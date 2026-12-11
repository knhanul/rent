// 파일 선택과 수집함 업로드(한 장씩 순서대로, 진행 표시).
// 한 장이 실패해도 나머지는 계속 올리고, 실패한 파일만 알려 준다.

import { api } from './api.js';
import { $, close, modal } from './ui.js';

export const ACCEPT = 'image/jpeg,image/png,image/webp,application/pdf';

// 버튼 클릭 처리 안에서 (await 전에) 불러야 파일 선택 창이 열린다.
export function pickFiles({ camera = false } = {}) {
  return new Promise((resolve) => {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = camera ? 'image/*' : ACCEPT;
    input.multiple = !camera;
    if (camera) input.capture = 'environment';
    input.hidden = true;
    document.body.append(input);
    const done = (fs) => {
      input.remove();
      resolve(fs);
    };
    input.addEventListener('change', () => done([...input.files]));
    input.addEventListener('cancel', () => done([]));
    input.click();
  });
}

export function progress(n, total, name = '') {
  if (!$('#upload-progress')) {
    modal('자료 올리기', '<div id="upload-progress" class="card"><p></p><div class="bar"><span></span></div><p class="muted small break"></p></div>');
  }
  const [count, , file] = $('#upload-progress').children;
  count.textContent = `${n} / ${total} 올리는 중…`;
  file.textContent = name;
  // CSP가 style 속성을 막으므로 너비는 스크립트(CSSOM)로 지정
  $('#upload-progress .bar span').style.width = (total ? Math.round((n / total) * 100) : 0) + '%';
}

export function uploadOne(batchId, blob, name) {
  const fd = new FormData();
  fd.append('file', blob, name);
  return api(`/intake/batches/${batchId}/files`, 'POST', fd);
}

// 결과: { ok: [...응답], failed: [{name, error}] }
export async function uploadToBatch(batchId, files) {
  const ok = [];
  const failed = [];
  for (let i = 0; i < files.length; i++) {
    const name = files[i].name || `file-${i + 1}`;
    progress(i, files.length, name);
    try {
      ok.push(await uploadOne(batchId, files[i], name));
    } catch (err) {
      failed.push({ name, error: err.message });
    }
  }
  close();
  return { ok, failed };
}

export function uploadSummary({ ok, failed }) {
  const reused = ok.filter((r) => r.reused && !r.same_batch).length;
  const same = ok.filter((r) => r.same_batch).length;
  const parts = [`${ok.length - same}개 올림`];
  if (reused) parts.push(`${reused}개는 이미 저장된 파일(원본 재사용)`);
  if (same) parts.push(`${same}개는 이 묶음에 이미 있음`);
  if (failed.length) parts.push(`${failed.length}개 실패: ${failed.map((f) => f.name + ' – ' + f.error).join(', ')}`);
  return parts.join(' · ');
}
