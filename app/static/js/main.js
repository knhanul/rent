// 앱 시작점: 화면 모듈을 모두 불러와 등록하고, 버튼 클릭을 등록된 동작으로 연결한다.

import { api } from './api.js';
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
import './pages/more.js';
import './pages/importer.js';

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

(async () => {
  try {
    S.me = await api('/me');
  } catch {
    return pages.login.render();
  }
  try {
    await refresh();
  } catch (err) {
    toast(err.message);
  }
})();
