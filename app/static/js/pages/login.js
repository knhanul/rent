// 로그인 화면 (누니 ID / 카카오). 비상 로그인은 ?emergency=1 일 때만 보인다.

import { api } from '../api.js';
import { S } from '../store.js';
import { $, toast } from '../ui.js';
import { esc } from '../util.js';
import { pages, refresh } from '../view.js';

const ERRORS = {
  not_allowed: '이 계정은 접속이 허용되지 않았어요. 아래 회원 ID를 관리자에게 알려 주세요.',
  access_denied: '카카오 로그인이 취소되었어요.',
  state: '로그인 시간이 지났어요. 다시 시도해 주세요.',
  token: '누니 ID 확인에 실패했어요. 다시 시도해 주세요.',
  nuni_unavailable: '누니 ID 서버에 연결하지 못했어요. 잠시 후 다시 시도해 주세요.',
  nuni_error: '누니 ID 로그인 중 오류가 났어요.',
  not_configured: '누니 ID 로그인이 아직 설정되지 않았어요.',
  share_login: '로그인한 뒤 다시 공유해 주세요.',
  share_failed: '공유받은 파일을 처리하지 못했어요. 로그인 후 다시 공유해 주세요.',
};

function render() {
  const q = new URLSearchParams(location.search);
  const err = q.get('error');
  const member = q.get('member');
  $('#app').innerHTML = `<main class="login"><div class="brand"><span class="brandmark">N</span>NUNI RENT</div>
    <div class="card"><div class="eyebrow">PRIVATE WORKSPACE</div><h1>누니 임대관리</h1><p class="muted">원룸 운영을 한곳에서 관리하세요.</p>
    ${err ? `<p class="error" role="alert">${esc(ERRORS[err] || '로그인하지 못했어요.')}</p>` : ''}
    ${err === 'not_allowed' && member ? `<p class="muted">회원 ID: <code>${esc(member)}</code></p>` : ''}
    <a class="primary btn kakao" id="nuni-login" href="/auth/nuni/login">카카오로 로그인 (nuni-id)</a>
    <form id="emergency" class="form" hidden><div class="field"><label for="esecret">비상 로그인 키</label>
    <input id="esecret" name="secret" type="password" autocomplete="off" required></div><button class="primary">비상 로그인</button></form>
    </div></main>`;
  if (q.has('error') || q.has('member')) history.replaceState({}, '', '/' + (q.has('emergency') ? '?emergency=1' : ''));
  api('/auth/info')
    .then((i) => {
      if (i.emergency && q.has('emergency')) $('#emergency').hidden = false;
    })
    .catch(() => {});
  $('#emergency').onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api('/auth/emergency', 'POST', Object.fromEntries(new FormData(e.target)));
      S.me = await api('/me');
      await refresh();
    } catch (x) {
      toast(x.message);
    }
  };
}

pages.login = { title: '로그인', render };
