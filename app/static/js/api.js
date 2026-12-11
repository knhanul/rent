// 서버 API 호출. 로그인 만료(401)는 등록된 처리기로 넘긴다.

let onUnauthorized = () => {};
export function setUnauthorizedHandler(fn) {
  onUnauthorized = fn;
}

export async function api(path, method = 'GET', body) {
  const options = { method, credentials: 'same-origin' };
  if (body instanceof FormData) options.body = body;
  else if (body !== undefined) {
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(body);
  }
  let r;
  try {
    r = await fetch('/api' + path, options);
  } catch {
    throw Error('서버에 연결하지 못했습니다. 인터넷 연결을 확인하세요.');
  }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    if (r.status === 401 && !path.startsWith('/auth/')) onUnauthorized();
    const err = Error(typeof j.detail === 'string' ? j.detail : '요청을 처리하지 못했습니다.');
    err.status = r.status; // 연결 실패는 status 없음
    throw err;
  }
  return j;
}
