"""NUNI RENT 웹 앱 진입점: 보안 헤더, 라우터 연결, 정적 파일."""
from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .config import APP_VERSION, ORIGIN, ROOT, TODAY  # noqa: F401  (TODAY: 테스트에서 사용)
from .core import conn
from .routes import auth, conversations, data, files, importer, ledger

app = FastAPI(title='NUNI RENT', version=APP_VERSION, docs_url=None, redoc_url=None)

CSP = (
    "default-src 'self'; img-src 'self' blob:; style-src 'self'; script-src 'self'; connect-src 'self'; "
    "object-src 'none'; frame-ancestors 'none'"
)


@app.middleware('http')
async def security(req, call_next):
    # 다른 사이트에서 보낸 쓰기 요청 차단 (쿠키 로그인 보호)
    if req.method not in ('GET', 'HEAD', 'OPTIONS'):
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


for module in (auth, data, ledger, files, conversations, importer):
    app.include_router(module.router)


@app.get('/')
def index():
    return FileResponse(ROOT / 'static/index.html', headers={'Cache-Control': 'no-cache'})


app.mount('/static', StaticFiles(directory=ROOT / 'static'), name='static')
