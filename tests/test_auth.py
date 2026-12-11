"""로그인·접근 제어 (v0.5 테스트를 그대로 옮김)."""
import base64
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from app import nuni_auth as nuni
from app.main import app
from conftest import SUB_A, SUB_B, SUB_X, kakao_login


def test_login_session_and_logout():
    c, r = kakao_login(SUB_A, '관리자 A')
    assert r.status_code == 303 and r.headers['location'] == '/'
    assert 'samesite=lax' in r.headers['set-cookie'].lower()
    c.follow_redirects = True
    assert c.get('/api/me').json()['display_name'] == '관리자 A'
    assert c.post('/api/login', json={'username': 'x', 'password': 'y'}).status_code == 410
    assert TestClient(app).get('/api/data').status_code == 401
    # 다른 사이트에서 온 쓰기 요청 차단
    assert c.post('/api/items/properties', headers={'Origin': 'https://foreign.invalid'}, json={'name': 't'}).status_code == 403
    # 두 관리자는 같은 데이터를 본다
    assert c.post('/api/items/properties', json={'name': '공동'}).status_code == 200
    c2, _ = kakao_login(SUB_B)
    c2.follow_redirects = True
    assert c2.get('/api/data').json()['properties'][0]['name'] == '공동'
    lo = c.post('/api/logout')
    assert lo.status_code == 200 and lo.json()['redirect'].startswith('https://id.nuni.co.kr/oauth/end_session')
    assert c.get('/api/data').status_code == 401


def test_access_policy_and_errors():
    # 허용 목록에 없는 회원은 거절(+회원 ID 안내), 세션 없음
    c, r = kakao_login(SUB_X)
    assert r.status_code == 303 and 'error=not_allowed' in r.headers['location'] and SUB_X in r.headers['location']
    assert c.get('/api/data').status_code == 401
    # 취소 / 잘못된 state / 흐름 쿠키 없음
    c = TestClient(app, follow_redirects=False)
    assert c.get('/auth/nuni/callback?error=access_denied').headers['location'] == '/?error=access_denied'
    assert c.get('/auth/nuni/callback?code=a&state=b').headers['location'] == '/?error=state'
    # 허용 목록에서 빼면 기존 세션도 즉시 무효
    c, _ = kakao_login(SUB_B)
    c.follow_redirects = True
    assert c.get('/api/me').status_code == 200
    os.environ['RENT_ALLOWED_NUNI_SUBS'] = SUB_A
    try:
        assert c.get('/api/me').status_code == 401
    finally:
        os.environ['RENT_ALLOWED_NUNI_SUBS'] = SUB_A + ',' + SUB_B
    # 비상 로그인은 기본 꺼짐
    c = TestClient(app)
    assert c.post('/api/auth/emergency', json={'secret': 'x'}).status_code == 404
    os.environ['RENT_EMERGENCY_LOGIN_SECRET'] = 'k' * 30
    try:
        assert c.post('/api/auth/emergency', json={'secret': 'bad'}).status_code == 401
        assert c.post('/api/auth/emergency', json={'secret': 'k' * 30}).status_code == 200
        assert c.get('/api/me').status_code == 200
    finally:
        del os.environ['RENT_EMERGENCY_LOGIN_SECRET']


def test_id_token_verification():
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub = key.public_key().public_numbers()

    def u(b):
        return base64.urlsafe_b64encode(b).rstrip(b'=').decode()

    def i2b(n):
        return n.to_bytes((n.bit_length() + 7) // 8, 'big')

    cfg = nuni.config({'NUNI_ID_CLIENT_ID': 'nuni-rent-web', 'NUNI_ID_CLIENT_SECRET': 'x'})
    jwks = {
        'issuer': cfg['issuer'],
        'authorization_endpoint': 'a',
        'jwks_uri': 'j',
        'keys': [{'kty': 'RSA', 'kid': 'k1', 'n': u(i2b(pub.n)), 'e': u(i2b(pub.e))}],
    }
    cl = nuni.Client(cfg, fetch=lambda url, data=None, headers=None: (200, jwks))

    def tok(**o):
        p = dict(iss=cfg['issuer'], aud='nuni-rent-web', sub=SUB_A, exp=time.time() + 600, iat=time.time(), nonce='n',
                 brand_id='nuni')
        p.update(o)
        h = u(json.dumps({'alg': 'RS256', 'kid': 'k1'}).encode()) + '.' + u(json.dumps(p).encode())
        return h + '.' + u(key.sign(h.encode(), padding.PKCS1v15(), hashes.SHA256()))

    assert cl.verify_id_token(tok(), 'n')['sub'] == SUB_A
    for bad in (tok(nonce='z'), tok(aud='other'), tok(brand_id='weather'), tok(exp=time.time() - 900),
                tok(iss='https://evil'), tok(sub='nope')):
        with pytest.raises(nuni.NuniError):
            cl.verify_id_token(bad, 'n')
    parts = tok().split('.')
    forged_payload = dict(iss=cfg['issuer'], aud='nuni-rent-web', sub=SUB_X, exp=time.time() + 600, nonce='n', brand_id='nuni')
    forged = parts[0] + '.' + u(json.dumps(forged_payload).encode()) + '.' + parts[2]
    with pytest.raises(nuni.NuniError):
        cl.verify_id_token(forged, 'n')
