// 누니렌트 서비스워커
// - 앱 화면 파일: 온라인이면 항상 서버에서 새로 받고(네트워크 우선), 끊겼을 때만 저장본 사용
// - API 응답은 저장하지 않는다(업무 데이터는 브라우저에 남기지 않음)
// - 스마트폰 공유(share_target): 받은 파일을 업로드가 끝날 때까지만 임시 보관(rent-share)하고 화면으로 넘긴다
const BUILD = '__BUILD__';
const SHELL = 'rent-shell-' + BUILD;
const SHARE = 'rent-share';
const ASSETS = __ASSETS__;

self.addEventListener('install', (e) => {
  e.waitUntil(
    caches
      .open(SHELL)
      .then((c) => c.addAll(ASSETS))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith('rent-shell-') && k !== SHELL).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (url.origin !== self.location.origin) return;
  if (e.request.method === 'POST' && url.pathname === '/share-target') {
    e.respondWith(receiveShare(e.request));
    return;
  }
  if (e.request.method !== 'GET') return;
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/auth/') || url.pathname.startsWith('/__share/')) return;
  if (e.request.mode === 'navigate') {
    e.respondWith(fetch(e.request).catch(() => caches.match('/')));
    return;
  }
  if (url.pathname.startsWith('/static/') || url.pathname === '/manifest.webmanifest') {
    e.respondWith(networkFirst(e.request));
  }
});

async function networkFirst(request) {
  const cache = await caches.open(SHELL);
  try {
    const r = await fetch(request);
    if (r.ok) cache.put(request, r.clone());
    return r;
  } catch (err) {
    const hit = await cache.match(request);
    if (hit) return hit;
    throw err;
  }
}

async function receiveShare(request) {
  try {
    const form = await request.formData();
    const id = Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
    const cache = await caches.open(SHARE);
    const files = form.getAll('files').filter((f) => f && typeof f !== 'string');
    const text = ['title', 'text', 'url']
      .map((k) => form.get(k))
      .filter((v) => typeof v === 'string' && v.trim())
      .join('\n');
    for (let i = 0; i < files.length; i++) {
      const f = files[i];
      await cache.put(
        `/__share/${id}/file/${i}`,
        new Response(f, {
          headers: { 'content-type': f.type || 'application/octet-stream', 'x-name': encodeURIComponent(f.name || `shared-${i}`) },
        }),
      );
    }
    const meta = { id, count: files.length, text, at: Date.now(), batch: null };
    await cache.put(`/__share/${id}/meta`, new Response(JSON.stringify(meta), { headers: { 'content-type': 'application/json' } }));
    return Response.redirect('/?share=' + id, 303);
  } catch {
    return Response.redirect('/?error=share_failed', 303);
  }
}
