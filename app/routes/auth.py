"""누니 ID(카카오) 로그인·로그아웃·비상 로그인. 비밀번호 로그인은 없다."""
import hmac
import secrets
import time
import urllib.parse
from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select, update

from .. import nuni_auth as nuni
from ..config import SECURE
from ..core import add, auth, conn, digest, fail
from ..db import now, sessions, users

router = APIRouter()


def start_session(s, user_id, response, days=7):
    token = secrets.token_urlsafe(48)
    add(s, sessions, dict(user_id=user_id, token_hash=digest(token), expires_at=now() + timedelta(days=days)))
    response.set_cookie('rent_session', token, httponly=True, secure=SECURE, samesite='lax', max_age=days * 86400, path='/')


def ensure_member(s, sub, nickname=None):
    r = s.execute(select(users).where(users.c.username == nuni.username_for(sub))).mappings().first()
    if r:
        if nickname and nickname != r['display_name']:
            s.execute(update(users).where(users.c.id == r['id']).values(display_name=nickname, active=True))
        elif not r['active']:
            s.execute(update(users).where(users.c.id == r['id']).values(active=True))
        return r['id']
    return add(
        s,
        users,
        dict(username=nuni.username_for(sub), display_name=nickname or '누니 회원', password_hash=nuni.NO_PASSWORD),
    )


def flow_cookie(response, value, age):
    response.set_cookie('rent_oidc', value, httponly=True, secure=SECURE, samesite='lax', max_age=age, path='/auth/nuni')


def home(error=None, member=None):
    q = urllib.parse.urlencode({k: v for k, v in (('error', error), ('member', member)) if v})
    return RedirectResponse('/' + ('?' + q if q else ''), 303)


@router.get('/api/auth/info')
def auth_info():
    return {'login': 'nuni-id', 'configured': nuni.configured(), 'emergency': bool(nuni.emergency_secret())}


@router.post('/api/login')
def login_removed():
    fail('비밀번호 로그인은 사용하지 않습니다. 카카오(누니 ID)로 로그인하세요.', 410)


@router.get('/auth/nuni/login')
def nuni_login(req: Request):
    if not nuni.configured():
        return home('not_configured')
    cfg = nuni.config()
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    try:
        url = nuni.get_client().authorize_url(state, nonce, verifier, force_login=req.cookies.get('rent_relogin') == '1')
    except nuni.NuniError:
        return home('nuni_unavailable')
    r = RedirectResponse(url, 303)
    flow_cookie(r, nuni.sign_blob(dict(state=state, nonce=nonce, verifier=verifier, exp=time.time() + 600), cfg), 600)
    r.delete_cookie('rent_relogin', path='/')
    return r


@router.get('/auth/nuni/callback')
def nuni_callback(req: Request, s=Depends(conn)):
    if not nuni.configured():
        return home('not_configured')
    cfg = nuni.config()
    flow = nuni.read_blob(req.cookies.get('rent_oidc'), cfg)

    def done(r):
        flow_cookie(r, '', 0)
        return r

    err = req.query_params.get('error')
    if err:
        return done(home('access_denied' if err == 'access_denied' else 'nuni_error'))
    code = req.query_params.get('code', '')
    state = req.query_params.get('state', '')
    if not flow or not code or not hmac.compare_digest(state, flow['state']):
        return done(home('state'))
    try:
        claims = nuni.get_client().exchange(code, flow['verifier'], flow['nonce'])
    except nuni.NuniError as e:
        print('nuni-id login failed:', e.code, e.detail, flush=True)
        return done(home(e.code))
    if claims['sub'] not in nuni.allowed_subs():
        print('nuni-id login refused: member not on allowlist', flush=True)
        return done(home('not_allowed', claims['sub']))
    uid = ensure_member(s, claims['sub'], claims['nickname'])
    r = RedirectResponse('/', 303)
    start_session(s, uid, r)
    r.set_cookie('rent_idt', claims['id_token'], httponly=True, secure=SECURE, samesite='lax', max_age=7 * 86400, path='/')
    return done(r)


@router.post('/api/auth/emergency')
def emergency(v: dict, response: Response, s=Depends(conn)):
    sec = nuni.emergency_secret()
    if not sec:
        fail('찾을 수 없습니다.', 404)
    if not hmac.compare_digest(str(v.get('secret', ''))[:512].encode(), sec.encode()):
        fail('비상 로그인 실패', 401)
    subs = sorted(nuni.allowed_subs())
    if not subs:
        fail('허용된 회원이 없습니다.', 409)
    print('rent emergency login used', flush=True)
    start_session(s, ensure_member(s, subs[0]), response, days=1)
    return {'ok': True}


@router.post('/api/logout')
def logout(req: Request, response: Response, s=Depends(conn)):
    s.execute(delete(sessions).where(sessions.c.token_hash == digest(req.cookies.get('rent_session', ''))))
    to = '/'
    if nuni.configured() and nuni.config()['logout_sso']:
        try:
            to = nuni.get_client().end_session_url(req.cookies.get('rent_idt')) or '/'
        except nuni.NuniError:
            pass
    response.delete_cookie('rent_session', path='/', secure=SECURE, samesite='lax')
    response.delete_cookie('rent_idt', path='/', secure=SECURE, samesite='lax')
    response.set_cookie('rent_relogin', '1', httponly=True, secure=SECURE, samesite='lax', max_age=30 * 86400, path='/')
    return {'ok': True, 'redirect': to}


@router.get('/api/me')
def me(u=Depends(auth)):
    return u
