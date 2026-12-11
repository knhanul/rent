"""NUNI RENT 웹 앱 진입점: 보안 헤더, 라우터 연결, 정적 파일."""
import hashlib
import json
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .config import APP_VERSION, ORIGIN, ROOT, TODAY  # noqa: F401  (TODAY: 테스트에서 사용)
from .core import conn
import os

from .routes import ai as ai_routes
from .routes import auth, conversations, data, files, importer, intake, ledger, utilities, work
from .services import ai

@asynccontextmanager
async def lifespan(app):
    # AI 작업 처리기(백그라운드 스레드 1개). 테스트는 AI_WORKER=0 으로 끄고 ai.run_pending()을 직접 부른다.
    if os.getenv('AI_WORKER', '1') != '0':
        ai.WORKER.start()
    yield
    ai.WORKER.stop = True
    ai.WORKER.wake()


app = FastAPI(title='NUNI RENT', version=APP_VERSION, docs_url=None, redoc_url=None, openapi_url=None,
              lifespan=lifespan)

CSP = (
    "default-src 'self'; img-src 'self' blob:; style-src 'self'; script-src 'self'; connect-src 'self'; "
    "object-src 'none'; frame-ancestors 'none'"
)


@app.middleware('http')
async def security(req, call_next):
    # 다른 사이트에서 보낸 쓰기 요청 차단 (쿠키 로그인 보호)
    # /share-target 은 안드로이드 공유 시트가 보내므로 Origin 이 없거나 다를 수 있다(로그인은 여전히 필요).
    if req.method not in ('GET', 'HEAD', 'OPTIONS') and req.url.path != '/share-target':
        origin = req.headers.get('origin')
        expected = ORIGIN or str(req.base_url).rstrip('/')
        if (origin and origin != expected) or req.headers.get('sec-fetch-site') == 'cross-site':
            return JSONResponse({'detail': '허용되지 않은 요청 출처입니다.'}, 403)
    r = await call_next(req)
    r.headers['X-Content-Type-Options'] = 'nosniff'
    r.headers['X-Frame-Options'] = 'DENY'
    r.headers['Referrer-Policy'] = 'no-referrer'
    r.headers['Content-Security-Policy'] = CSP
    path = req.url.path
    if path.startswith('/api'):
        r.headers['Cache-Control'] = 'no-store'
    elif path.startswith('/static/'):
        r.headers['Cache-Control'] = 'no-cache'  # 배포 직후 새 화면 파일을 바로 받도록 매번 확인
    return r


@app.exception_handler(IntegrityError)
async def conflict(req, exc):
    return JSONResponse({'detail': '중복된 기록 또는 연결된 데이터가 있습니다.'}, 409)


@app.get('/healthz')
def healthz(s=Depends(conn)):
    s.execute(select(1))
    return {'ok': True, 'version': APP_VERSION}


for module in (auth, data, ledger, files, conversations, importer, intake, utilities, work, ai_routes):
    app.include_router(module.router)



# ── PWA ─────────────────────────────────────────────────
STATIC = ROOT / 'static'
SHELL_ASSETS = ['/'] + sorted(
    '/static/' + p.relative_to(STATIC).as_posix()
    for p in STATIC.rglob('*')
    if p.is_file() and p.suffix in ('.js', '.css', '.png', '.webmanifest') and p.name != 'sw.js'
)


def _build_id():
    """정적 파일 내용이 바뀌면 값이 바뀐다 → 서비스워커가 새 버전을 설치."""
    h = hashlib.sha256(APP_VERSION.encode())
    for p in sorted(STATIC.rglob('*')):
        if p.is_file():
            h.update(p.relative_to(STATIC).as_posix().encode())
            h.update(p.read_bytes())
    return APP_VERSION + '-' + h.hexdigest()[:10]


SW_SOURCE = (
    (STATIC / 'sw.js').read_text(encoding='utf-8').replace('__BUILD__', _build_id()).replace('__ASSETS__', json.dumps(SHELL_ASSETS))
)


@app.get('/sw.js')
def service_worker():
    return Response(SW_SOURCE, media_type='text/javascript', headers={'Cache-Control': 'no-cache'})


@app.get('/manifest.webmanifest')
def manifest():
    return FileResponse(STATIC / 'manifest.webmanifest', media_type='application/manifest+json', headers={'Cache-Control': 'no-cache'})


@app.get('/')
def index():
    return FileResponse(ROOT / 'static/index.html', headers={'Cache-Control': 'no-cache'})


app.mount('/static', StaticFiles(directory=ROOT / 'static'), name='static')
