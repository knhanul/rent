"""Google Gemini REST 호출 (서버 전용, 표준 라이브러리 urllib 사용 — 의존성 추가 없음).

설정은 호출할 때마다 환경변수에서 읽는다(.env 수정 후 컨테이너 재시작으로 반영).
  GEMINI_API_KEY        비어 있으면 AI 기능만 꺼진다(나머지 업무는 그대로).
  GEMINI_MODEL          기본 gemini-flash-latest (Google이 최신 Flash를 가리키게 하는 별칭)
  GEMINI_PRICE_IN/OUT   100만 토큰당 달러(추정 비용 계산용, 공식 가격표에 맞춰 수정)
  GEMINI_THINKING_LEVEL 비우면 보내지 않음. 모델이 지원하면 low/minimal 등으로 비용·지연을 줄일 수 있다.
  AI_MONTHLY_LIMIT_USD  월 추정 비용 한도. 넘으면 새 분석을 멈춘다.
"""
import json
import os
import time
import urllib.error
import urllib.request

API = 'https://generativelanguage.googleapis.com/v1beta'
RETRY_STATUS = (429, 500, 502, 503, 504)
MAX_RETRY = 2


class AIError(Exception):
    def __init__(self, msg, *, raw='', usage=None):
        super().__init__(msg)
        self.raw = raw
        self.usage = usage or {}


def settings():
    def num(k, d):
        try:
            return float(os.getenv(k, '') or d)
        except ValueError:
            return float(d)

    return dict(
        key=os.getenv('GEMINI_API_KEY', '').strip(),
        model=os.getenv('GEMINI_MODEL', '').strip() or 'gemini-flash-latest',
        price_in=num('GEMINI_PRICE_IN', 1.5),
        price_out=num('GEMINI_PRICE_OUT', 7.5),
        thinking=os.getenv('GEMINI_THINKING_LEVEL', '').strip(),
        limit_usd=num('AI_MONTHLY_LIMIT_USD', 10),
    )


def configured():
    return bool(settings()['key'])


def _post(url, body, headers, timeout):
    """(HTTP 상태, 응답 본문). 테스트에서 이 함수를 바꿔 끼운다."""
    req = urllib.request.Request(url, data=body, headers=headers, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace')
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return 0, str(e)


_sleep = time.sleep


def cost_micro(usage, cfg=None):
    """추정 비용(백만분의 1달러). 생각(thinking) 토큰은 출력 가격으로 계산한다."""
    cfg = cfg or settings()
    out = usage.get('output_tokens', 0)
    return round(usage.get('input_tokens', 0) * cfg['price_in'] + out * cfg['price_out'])


def generate(parts, schema=None, *, timeout=120):
    """parts: [{'text': ...} | {'inline_data': {'mime_type':..., 'data': base64}}]
    돌려줌: (결과 dict 또는 텍스트, 원문 응답, 사용량 {input_tokens, output_tokens, attempts})
    429·5xx·연결 오류만 최대 2번 다시 시도(2초, 4초 대기). 그 밖의 오류와 잘못된 JSON은 바로 AIError.
    """
    cfg = settings()
    if not cfg['key']:
        raise AIError('Gemini API 키가 설정되지 않았습니다(.env 의 GEMINI_API_KEY).')
    gen = {'temperature': 0}
    if schema:
        gen.update(responseMimeType='application/json', responseSchema=schema)
    if cfg['thinking']:
        gen['thinkingConfig'] = {'thinkingLevel': cfg['thinking']}
    body = json.dumps({'contents': [{'role': 'user', 'parts': parts}], 'generationConfig': gen}).encode()
    url = f"{API}/models/{cfg['model']}:generateContent"
    headers = {'Content-Type': 'application/json', 'x-goog-api-key': cfg['key']}
    attempts = 0
    while True:
        attempts += 1
        status, text = _post(url, body, headers, timeout)
        if status == 200:
            break
        if (status in RETRY_STATUS or status == 0) and attempts <= MAX_RETRY:
            _sleep(2 ** attempts)
            continue
        raise AIError(_error_text(status, text), raw=text[:20000], usage={'attempts': attempts})
    try:
        j = json.loads(text)
    except ValueError:
        raise AIError('Gemini 응답을 읽지 못했습니다.', raw=text[:20000], usage={'attempts': attempts})
    meta = j.get('usageMetadata') or {}
    usage = dict(
        input_tokens=int(meta.get('promptTokenCount') or 0),
        output_tokens=int(meta.get('candidatesTokenCount') or 0) + int(meta.get('thoughtsTokenCount') or 0),
        attempts=attempts,
    )
    cand = (j.get('candidates') or [{}])[0]
    out = ''.join(p.get('text', '') for p in (cand.get('content') or {}).get('parts', []) if not p.get('thought'))
    if not out:
        reason = cand.get('finishReason') or (j.get('promptFeedback') or {}).get('blockReason') or '빈 응답'
        raise AIError(f'Gemini가 결과를 주지 않았습니다({reason}).', raw=text[:20000], usage=usage)
    if not schema:
        return out, text, usage
    try:
        return json.loads(out), text, usage
    except ValueError:
        raise AIError('Gemini 결과가 올바른 JSON이 아닙니다.', raw=text[:20000], usage=usage)


def _error_text(status, text):
    if status == 0:
        return 'Gemini 서버에 연결하지 못했습니다: ' + text[:200]
    try:
        msg = json.loads(text).get('error', {}).get('message', '')
    except ValueError:
        msg = text[:200]
    hint = {400: '요청 형식 또는 모델 설정 확인', 401: 'API 키 확인', 403: 'API 키 권한 확인', 404: '모델 이름 확인(GEMINI_MODEL)',
            429: '사용량 한도 초과 — 잠시 후 다시 시도'}.get(status, '잠시 후 다시 시도')
    return f'Gemini 오류 {status} ({hint}): {msg[:300]}'
