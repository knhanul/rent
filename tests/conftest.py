"""테스트 설정.

기본: 임시 SQLite (빠른 계약 테스트)
PostgreSQL: TEST_DATABASE_URL=postgresql+psycopg://.../<이름>_test python -m pytest -q tests
  (DB 이름이 _test 로 끝나야 하며, 테스트마다 모든 테이블을 지우고 다시 만든다)
"""
import os
import tempfile
from pathlib import Path

import pytest

SUB_A = '01a0dff1-0842-7fa3-a626-459e980ce819'
SUB_B = '22222222-2222-4222-8222-222222222222'
SUB_X = '33333333-3333-4333-8333-333333333333'

_tmp = tempfile.TemporaryDirectory()
_pg = os.environ.get('TEST_DATABASE_URL', '')
if _pg:
    if not _pg.rsplit('/', 1)[-1].split('?')[0].endswith('_test'):
        raise RuntimeError('TEST_DATABASE_URL 의 DB 이름은 _test 로 끝나야 합니다(운영 DB 보호).')
    os.environ['DATABASE_URL'] = _pg
else:
    os.environ['DATABASE_URL'] = 'sqlite:///' + str(Path(_tmp.name) / 'test.db')
    os.environ['ALLOW_SQLITE_TEST'] = '1'
os.environ.update(
    COOKIE_SECURE='false',
    PUBLIC_ORIGIN='http://testserver',
    UPLOAD_DIR=str(Path(_tmp.name) / 'files'),
    NUNI_ID_CLIENT_ID='nuni-rent-web',
    NUNI_ID_CLIENT_SECRET='test-secret',
    RENT_ALLOWED_NUNI_SUBS=SUB_A + ',' + SUB_B,
    AI_WORKER='0',  # AI 작업은 테스트에서 ai.run_pending()으로 직접 처리
    GEMINI_API_KEY='',
)

from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app import nuni_auth as nuni  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    db.reset_db()
    yield


class FakeClient:
    def __init__(self, sub, nick=None):
        self.sub = sub
        self.nick = nick
        self.n = None

    def authorize_url(self, state, nonce, verifier, force_login=False):
        self.n = (state, nonce, verifier)
        return 'https://id.nuni.co.kr/oauth/authorize?state=' + state

    def exchange(self, code, verifier, nonce):
        assert (verifier, nonce) == (self.n[2], self.n[1])
        return dict(sub=self.sub, nickname=self.nick, id_token='idt')

    def end_session_url(self, hint):
        return 'https://id.nuni.co.kr/oauth/end_session?hint=' + str(hint)


def kakao_login(sub, nick=None):
    cl = FakeClient(sub, nick)
    nuni._client = cl
    c = TestClient(app, follow_redirects=False)
    r = c.get('/auth/nuni/login')
    assert r.status_code == 303 and r.headers['location'].startswith('https://id.nuni.co.kr/')
    r = c.get('/auth/nuni/callback?code=abc&state=' + cl.n[0])
    return c, r


class Api:
    """로그인된 클라이언트 + 성공을 기대하는 짧은 호출."""

    def __init__(self, client):
        self.c = client

    def post(self, path, obj=None, status=200):
        r = self.c.post('/api' + path, json=obj if obj is not None else {})
        assert r.status_code == status, (path, r.status_code, r.text)
        return r.json()

    def put(self, path, obj, status=200):
        r = self.c.put('/api' + path, json=obj)
        assert r.status_code == status, (path, r.status_code, r.text)
        return r.json()

    def get(self, path, status=200):
        r = self.c.get('/api' + path)
        assert r.status_code == status, (path, r.status_code, r.text)
        return r.json()


@pytest.fixture
def api():
    c, r = kakao_login(SUB_A, '관리자 A')
    assert r.status_code == 303 and r.headers['location'] == '/'
    c.follow_redirects = True
    return Api(c)
