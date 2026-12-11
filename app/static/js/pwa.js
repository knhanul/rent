// 앱 설치(PWA)와 스마트폰 공유 처리.
// 서비스워커(sw.js)가 공유받은 파일을 Cache 'rent-share'에 잠시 넣어 두면,
// 로그인된 화면에서 여기서 수집함 묶음을 만들고 한 장씩 올린 뒤 임시 보관본을 지운다.
// 올리다 끊기면 보관본이 남아 있어 다음에 앱을 열 때 이어서 올린다(같은 묶음, 중복은 서버가 걸러 냄).

import { api } from './api.js';
import { close } from './ui.js';
import { progress, uploadOne } from './upload.js';

const SHARE = 'rent-share';
let installEvent = null;

export function registerServiceWorker() {
  if (!('serviceWorker' in navigator)) return;
  navigator.serviceWorker.register('/sw.js').catch(() => {
    /* 서비스워커 없이도 앱은 동작한다(공유는 서버 대비 경로 사용) */
  });
  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    installEvent = e;
  });
}

export const canInstall = () => !!installEvent;
export async function install() {
  if (!installEvent) throw Error('이 브라우저에서는 메뉴의 "홈 화면에 추가"로 설치하세요.');
  installEvent.prompt();
  await installEvent.userChoice;
  installEvent = null;
}

async function pendingShares(cache) {
  const metas = [];
  for (const req of await cache.keys()) {
    if (new URL(req.url).pathname.endsWith('/meta')) {
      const r = await cache.match(req);
      metas.push(await r.json());
    }
  }
  return metas.sort((a, b) => a.at - b.at);
}

// 남은 공유를 모두 수집함에 올린다. 결과: { batch: 마지막 묶음 id, failed: [...], stopped: 연결 끊김 여부 }
export async function processShares() {
  if (!('caches' in window)) return { batch: null, failed: [] };
  const cache = await caches.open(SHARE);
  const metas = await pendingShares(cache);
  const failed = [];
  let batch = null;
  try {
    for (const meta of metas) {
      const base = `/__share/${meta.id}`;
      if (!meta.batch) {
        meta.batch = (await api('/intake/batches', 'POST', { source: 'share', shared_text: meta.text || '' })).id;
        await cache.put(base + '/meta', new Response(JSON.stringify(meta), { headers: { 'content-type': 'application/json' } }));
      }
      batch = meta.batch;
      for (let i = 0; i < meta.count; i++) {
        const r = await cache.match(`${base}/file/${i}`);
        if (!r) continue; // 이미 올린 파일
        const name = decodeURIComponent(r.headers.get('x-name') || `shared-${i + 1}`);
        progress(i, meta.count, name);
        try {
          await uploadOne(meta.batch, await r.blob(), name);
        } catch (err) {
          // 연결 끊김·서버 오류(5xx)는 보관본을 남겨 두고 다음에 다시 시도
          if (!err.status || err.status >= 500) throw err;
          failed.push({ name, error: err.message }); // 형식 오류 등은 다시 해도 같으므로 알리고 버린다
        }
        await cache.delete(`${base}/file/${i}`);
      }
      await cache.delete(base + '/meta');
    }
  } catch (err) {
    close();
    return { batch, failed, stopped: err.message };
  }
  if (metas.length) close();
  return { batch, failed };
}
