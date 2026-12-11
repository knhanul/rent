// 앱 시작점: 화면 모듈을 모두 불러와 등록하고, 버튼 클릭을 등록된 동작으로 연결한다.

import { api } from './api.js';
import { processShares, registerServiceWorker } from './pwa.js';
import { S } from './store.js';
import { toast } from './ui.js';
import { actions, pages, refresh } from './view.js';

import './pages/login.js';
import './pages/entities.js';
import './pages/rooms.js';
import './pages/home.js';
import './pages/renewals.js';
import './pages/payments.js';
import './pages/settlements.js';
import './pages/utilities.js';
import './pages/photos.js';
import './pages/conversations.js';
import './pages/history.js';
import './pages/timeline.js';
import './pages/links.js';
import './pages/more.js';
import './pages/importer.js';
import './pages/inbox.js';
import './pages/files.js';
import './pages/aisettings.js';

// data-action="동작:값:값" → actions[동작](값, 값, 버튼)
document.addEventListener('click', async (e) => {
  const b = e.target.closest('[data-action]');
  if (!b || b.disabled) return;
  const [name, k, z] = b.dataset.action.split(':');
  const fn = actions[name];
  if (!fn) return;
  try {
    await fn(k, z, b);
  } catch (err) {
    toast(err.message);
  }
});

// 스마트폰 공유로 들어온 자료(서비스워커 임시 보관)를 수집함에 올리고 그 묶음을 연다.
async function receiveShares(q) {
  const r = await processShares();
  if (r.stopped) toast('공유받은 자료를 다 올리지 못했습니다. 연결을 확인하면 다음에 이어서 올립니다. (' + r.stopped + ')');
  else if (r.failed.length) toast(`${r.failed.length}개는 올리지 못했습니다: ` + r.failed.map((f) => f.name + ' – ' + f.error).join(', '));
  else if (q.get('error') === 'share_failed') toast('공유받은 파일을 처리하지 못했습니다. 다시 공유해 주세요.');
  const batch = r.batch || Number(q.get('batch')) || null;
  if (batch) await actions.batch(batch);
}

registerServiceWorker();

(async () => {
  try {
    S.me = await api('/me');
  } catch {
    return pages.login.render();
  }
  const q = new URLSearchParams(location.search);
  if (q.has('share') || q.has('batch') || q.has('error')) history.replaceState({}, '', '/');
  try {
    await refresh();
    await receiveShares(q);
  } catch (err) {
    toast(err.message);
  }
})();
