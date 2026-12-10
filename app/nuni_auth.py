"""누니 ID(OIDC) 로그인 — rent 는 비밀번호 로그인이 없다. 카카오는 id.nuni.co.kr 가 맡는다.
Authorization Code + PKCE(S256) + state + nonce, id_token(RS256)은 JWKS 로 검증. 토큰·시크릿은 로그에 남기지 않는다.
허용 목록(RENT_ALLOWED_NUNI_SUBS)에 있는 누니 회원 ID(sub)만 들어올 수 있다."""
import os, re, json, time, hmac, base64, hashlib, secrets, urllib.request, urllib.parse, urllib.error
from cryptography.hazmat.primitives.asymmetric import rsa, padding
from cryptography.hazmat.primitives import hashes

UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
NO_PASSWORD = '!nuni-id'  # scrypt 해시 형식이 아니므로 어떤 비밀번호도 맞지 않음
b64u = lambda b: base64.urlsafe_b64encode(b).rstrip(b'=').decode()
unb64u = lambda s: base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))

class NuniError(Exception):
    def __init__(self, code, detail=''): super().__init__(code); self.code = code; self.detail = detail

def config(env=None):
    e = env if env is not None else os.environ
    g = lambda k, d='': str(e.get(k, d) or d).strip()
    return dict(
        issuer=g('NUNI_ID_ISSUER', 'https://id.nuni.co.kr').rstrip('/'),
        client_id=g('NUNI_ID_CLIENT_ID'), client_secret=g('NUNI_ID_CLIENT_SECRET'),
        redirect_uri=g('NUNI_ID_REDIRECT_URI', 'https://rent.nuni.co.kr/auth/nuni/callback'),
        post_logout_uri=g('NUNI_ID_POST_LOGOUT_URI', 'https://rent.nuni.co.kr/'),
        brand=g('NUNI_ID_BRAND', 'nuni'), idp_hint=g('NUNI_ID_IDP_HINT', 'kakao'),
        logout_sso=g('NUNI_ID_LOGOUT_SSO', '1') != '0')

def configured(env=None):
    c = config(env); return bool(c['issuer'] and c['client_id'] and c['client_secret'])

def allowed_subs(env=None):
    e = env if env is not None else os.environ
    return {x.strip().lower() for x in re.split(r'[,\s]+', str(e.get('RENT_ALLOWED_NUNI_SUBS', ''))) if UUID_RE.match(x.strip().lower())}

def emergency_secret(env=None):
    s = str((env if env is not None else os.environ).get('RENT_EMERGENCY_LOGIN_SECRET', '') or '')
    return s if len(s) >= 24 else ''

def username_for(sub): return 'nuni:' + sub
def sub_from_username(u): return u[5:] if isinstance(u, str) and u.startswith('nuni:') else None

# 흐름 쿠키(서명) — 키는 클라이언트 시크릿에서 파생
def _key(cfg): return hashlib.sha256(b'rent-oidc-flow:' + cfg['client_secret'].encode()).digest()
def sign_blob(obj, cfg):
    p = b64u(json.dumps(obj, separators=(',', ':')).encode())
    return p + '.' + b64u(hmac.new(_key(cfg), b'flow:' + p.encode(), hashlib.sha256).digest())
def read_blob(v, cfg):
    try:
        p, s = str(v or '').split('.')
        if not hmac.compare_digest(s, b64u(hmac.new(_key(cfg), b'flow:' + p.encode(), hashlib.sha256).digest())): return None
        o = json.loads(unb64u(p)); return o if o.get('exp', 0) > time.time() else None
    except Exception: return None

def http_json(url, data=None, headers=None, timeout=10):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method='POST' if data is not None else 'GET')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r: return r.status, json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b'{}')
        except Exception: return e.code, {}
    except Exception as e: raise NuniError('nuni_unavailable', type(e).__name__)

class Client:
    def __init__(self, cfg, fetch=http_json): self.cfg = cfg; self.fetch = fetch; self._d = None; self._dt = 0; self._jwks = {}; self._jt = 0
    def discovery(self):
        if self._d and time.time() - self._dt < 3600: return self._d
        st, d = self.fetch(self.cfg['issuer'] + '/.well-known/openid-configuration')
        if st != 200 or not d.get('authorization_endpoint') or d.get('issuer') != self.cfg['issuer']: raise NuniError('nuni_unavailable', 'discovery')
        self._d, self._dt = d, time.time(); return d
    def _key_for(self, kid):
        if not self._jwks or kid not in self._jwks and time.time() - self._jt > 60 or time.time() - self._jt > 600:
            st, j = self.fetch(self.discovery()['jwks_uri'])
            if st != 200: raise NuniError('token', 'jwks')
            self._jwks = {k['kid']: rsa.RSAPublicNumbers(int.from_bytes(unb64u(k['e']), 'big'), int.from_bytes(unb64u(k['n']), 'big')).public_key()
                          for k in j.get('keys', []) if k.get('kty') == 'RSA' and k.get('kid')}
            self._jt = time.time()
        return self._jwks.get(kid)
    def verify_id_token(self, tok, nonce=None, access_token=None):
        c = self.cfg; parts = str(tok or '').split('.')
        if len(parts) != 3: raise NuniError('token', 'malformed')
        try: h = json.loads(unb64u(parts[0])); p = json.loads(unb64u(parts[1])); sig = unb64u(parts[2])
        except Exception: raise NuniError('token', 'malformed')
        if h.get('alg') != 'RS256': raise NuniError('token', 'alg')
        key = self._key_for(h.get('kid'))
        if not key: raise NuniError('token', 'kid')
        try: key.verify(sig, f'{parts[0]}.{parts[1]}'.encode(), padding.PKCS1v15(), hashes.SHA256())
        except Exception: raise NuniError('token', 'signature')
        now = time.time()
        if p.get('iss') != c['issuer']: raise NuniError('token', 'iss')
        aud = p.get('aud') if isinstance(p.get('aud'), list) else [p.get('aud')]
        if c['client_id'] not in aud or (len(aud) > 1 and p.get('azp') != c['client_id']): raise NuniError('token', 'aud')
        if not isinstance(p.get('exp'), (int, float)) or p['exp'] + 60 < now: raise NuniError('token', 'expired')
        if isinstance(p.get('iat'), (int, float)) and p['iat'] - 60 > now: raise NuniError('token', 'iat')
        if nonce is not None and (not p.get('nonce') or p['nonce'] != nonce): raise NuniError('token', 'nonce')
        if not UUID_RE.match(str(p.get('sub', ''))): raise NuniError('token', 'sub')
        if p.get('brand_id') != c['brand']: raise NuniError('token', 'brand')
        if access_token and p.get('at_hash') and p['at_hash'] != b64u(hashlib.sha256(access_token.encode()).digest()[:16]): raise NuniError('token', 'at_hash')
        nick = next((str(p[k]).strip()[:40] for k in ('nickname', 'preferred_username') if isinstance(p.get(k), str) and p[k].strip()), None)
        return dict(sub=p['sub'].lower(), nickname=nick)
    def authorize_url(self, state, nonce, verifier, force_login=False):
        c = self.cfg
        q = {'response_type': 'code', 'client_id': c['client_id'], 'redirect_uri': c['redirect_uri'], 'scope': 'openid', 'state': state, 'nonce': nonce,
             'code_challenge': b64u(hashlib.sha256(verifier.encode()).digest()), 'code_challenge_method': 'S256'}
        if c['idp_hint']: q['idp_hint'] = c['idp_hint']
        if force_login: q['prompt'] = 'login'
        return self.discovery()['authorization_endpoint'] + '?' + urllib.parse.urlencode(q)
    def exchange(self, code, verifier, nonce):
        c = self.cfg; d = self.discovery()
        basic = base64.b64encode(f"{urllib.parse.quote(c['client_id'], safe='')}:{urllib.parse.quote(c['client_secret'], safe='')}".encode()).decode()
        hdr = {'Content-Type': 'application/x-www-form-urlencoded', 'Authorization': 'Basic ' + basic}
        st, t = self.fetch(d['token_endpoint'], urllib.parse.urlencode({'grant_type': 'authorization_code', 'code': code, 'redirect_uri': c['redirect_uri'], 'code_verifier': verifier}).encode(), hdr)
        if st != 200 or not t.get('id_token'): raise NuniError('token', f"HTTP {st} {str(t.get('error', ''))[:40]}")
        claims = self.verify_id_token(t['id_token'], nonce, t.get('access_token'))
        if t.get('refresh_token'):  # refresh token 은 쓰지 않음 → 바로 폐기
            try: self.fetch(d.get('revocation_endpoint') or c['issuer'] + '/oauth/revoke', urllib.parse.urlencode({'token': t['refresh_token'], 'token_type_hint': 'refresh_token'}).encode(), hdr)
            except Exception: pass
        claims['id_token'] = t['id_token']; return claims
    def end_session_url(self, id_token_hint):
        d = self.discovery()
        if not d.get('end_session_endpoint'): return None
        q = {'client_id': self.cfg['client_id'], 'post_logout_redirect_uri': self.cfg['post_logout_uri']}
        if id_token_hint: q['id_token_hint'] = id_token_hint
        return d['end_session_endpoint'] + '?' + urllib.parse.urlencode(q)

_client = None
def get_client():
    global _client
    if _client is None: _client = Client(config())
    return _client
