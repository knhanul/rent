"""2단계: Gemini 대화 캡처 글자 추출·겹침 정리·요약. 실제 Gemini 대신 가짜 응답(_post 교체)으로 검증한다."""
import io
import json

import pytest
from PIL import Image
from sqlalchemy import select

from app import db
from app.services import ai, convmerge, gemini
from datetime import date

from test_intake import setup, upload


def png(color, size=(60, 120)):
    buf = io.BytesIO()
    Image.new('RGB', size, color).save(buf, 'PNG')
    return buf.getvalue()


def ok(data, tin=1000, tout=200):
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    return 200, json.dumps({'candidates': [{'content': {'parts': [{'text': text}]}, 'finishReason': 'STOP'}],
                            'usageMetadata': {'promptTokenCount': tin, 'candidatesTokenCount': tout, 'thoughtsTokenCount': 50}})


class Fake:
    def __init__(self):
        self.queue = []
        self.calls = []

    def __call__(self, url, body, headers, timeout):
        self.calls.append((url, json.loads(body), headers))
        assert self.queue, 'Gemini 호출이 예상보다 많음'
        return self.queue.pop(0)


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(gemini, '_post', f)
    monkeypatch.setattr(gemini, '_sleep', lambda s: None)
    monkeypatch.setenv('GEMINI_API_KEY', 'test-key')
    monkeypatch.setenv('GEMINI_MODEL', 'gemini-test-flash')
    monkeypatch.setenv('GEMINI_PRICE_IN', '1')
    monkeypatch.setenv('GEMINI_PRICE_OUT', '10')
    return f


def msg(side, text, time=None, date_text=None, **k):
    return dict(side=side, text=text, time_text=time, date_text=date_text, **k)


IMG1 = {'chat_title': '김세입', 'room_mentions': [], 'messages': [
    msg('left', '보일러가 안 켜져요', '오후 3:01', '2026년 12월 3일 수요일', sender_name='김세입'),
    msg('right', '내일 오전에 기사님 보낼게요', '오후 3:05', '2026년 12월 3일 수요일'),
]}
IMG2 = {'chat_title': '김세입', 'room_mentions': ['302호'], 'messages': [
    msg('left', '보일러가 안 켜져요', '오후 3:01', '2026년 12월 3일 수요일'),
    msg('right', '내일 오전에 기사님 보낼게요', '오후 3:05', '2026년 12월 3일 수요일'),
    msg('left', '감사합니다', '오후 3:06', '2026년 12월 3일 수요일'),
]}


def conv_batch(api, unit, colors=('red', 'green'), **extra):
    bid = api.post('/intake/batches', {'source': 'inbox', 'doc_type': 'conversation', 'unit_id': unit, **extra})['id']
    for c in colors:
        upload(api, bid, png(c), c + '.png')
    return bid


def jobs():
    with db.Session() as s:
        return [dict(r) for r in s.execute(select(db.ai_jobs).order_by(db.ai_jobs.c.id)).mappings()]


# ── 코드 판단(겹침·날짜) ──────────────────────────────────────
def m(d, body, t=None):
    return dict(direction=d, body=body, time_text=t)


def test_merge_rules():
    a = [m('in', '안녕하세요', '오후 1:00'), m('out', '네 말씀하세요', '오후 1:01'), m('in', '월세 보냈어요', '오후 1:02')]
    b = [m('out', '네 말씀하세요', '오후 1:01'), m('in', '월세 보냈어요', '오후 1:02'), m('out', '확인했습니다', '오후 1:03')]
    j = convmerge.join([a, b])
    assert [x['body'] for x in j] == ['안녕하세요', '네 말씀하세요', '월세 보냈어요', '확인했습니다']  # 확실한 겹침 2개 제거
    assert all(x['dup'] == 'ok' for x in j)
    # 짧은 1개 겹침(시각 없음) → 지우지 않고 의심 표시
    j = convmerge.join([[m('in', '네')], [m('in', '네'), m('out', '감사합니다')]])
    assert [x['body'] for x in j] == ['네', '네', '감사합니다'] and j[1]['dup'] == 'suspect'
    # 길고 시각까지 같은 1개 겹침 → 제거
    j = convmerge.join([[m('in', '내일 방문 가능할까요', '오전 9:00')], [m('in', '내일 방문 가능할까요', '오전 9:00'), m('out', '네')]])
    assert [x['body'] for x in j] == ['내일 방문 가능할까요', '네']
    # 같은 이미지 안에서 실제로 두 번 보낸 메시지는 유지
    j = convmerge.join([[m('in', '확인 부탁드려요'), m('in', '확인 부탁드려요')]])
    assert len(j) == 2 and all(x['dup'] == 'ok' for x in j)
    # OCR이 한두 글자 다르게 읽은 겹침 → 의심
    j = convmerge.join([[m('out', '관리비는 오만원입니다', '오후 2:00')], [m('out', '관리비는 오만원 입니다.', '오후 2:00'), m('in', '네')]])
    assert len(j) == 3 and j[1]['dup'] == 'suspect'
    # 경계에서 잘린 말풍선
    j = convmerge.join([[m('in', '보일러가 안 켜'), ], [m('in', '보일러가 안 켜져요'), m('out', '네')]])
    assert j[0]['dup'] == 'suspect' and j[1]['dup'] == 'ok'
    # 기존 대화 끝과 겹침
    e = convmerge.against_existing(a, b)
    assert [x['dup'] for x in e] == ['duplicate', 'duplicate', 'ok']


def test_date_time_parsing():
    today = date(2026, 12, 11)
    assert convmerge.parse_time('오후 3:05') == '15:05'
    assert convmerge.parse_time('오전 12:10') == '00:10'
    assert convmerge.parse_time('21:30') == '21:30'
    assert convmerge.parse_time('어제') is None
    assert convmerge.parse_date('2026년 12월 3일 수요일', today) == date(2026, 12, 3)
    assert convmerge.parse_date('2026.11.30', today) == date(2026, 11, 30)
    assert convmerge.parse_date('12월 25일', today) == date(2025, 12, 25)  # 연도 없으면 가까운 과거
    assert convmerge.parse_date('2026년 2월 30일', today) is None
    ms = convmerge.fill_dates([dict(date_text=None, time_text='오후 1:00'), dict(date_text='2026년 12월 1일', time_text=None),
                               dict(date_text=None, time_text=None)], today)
    assert [x['sent_date'] for x in ms] == [None, '2026-12-01', '2026-12-01']  # 구분선 위쪽은 날짜 미상


def test_long_capture_is_split():
    assert len(ai.image_parts(png('red', (100, 200)))) == 1
    parts = ai.image_parts(png('red', (100, 1000)))
    assert len(parts) == 7  # 높이 200, 150씩 이동
    assert Image.open(io.BytesIO(parts[0])).size == (100, 200)


# ── 키 없음: AI 버튼만 막히고 기본 업무는 그대로 ──────────────────────────
def test_no_key_manual_still_works(api):
    p, u301, u302, lease = setup(api)
    bid = conv_batch(api, u301)
    assert api.get('/data')['ai']['configured'] is False
    r = api.c.post(f'/api/intake/batches/{bid}/analyze')
    assert r.status_code == 400 and 'API 키' in r.json()['detail']
    res = api.post(f'/intake/batches/{bid}/register', {'messages': [{'direction': 'in', 'body': '직접 옮겨 적음'}]})
    c = api.get(f"/conversations/{res['conversation_id']}")
    assert len(c['captures']) == 2 and c['messages'][0]['origin'] == 'manual'
    api.post(f"/conversations/{res['conversation_id']}/summarize", status=400)
    assert api.get('/ai/status')['configured'] is False


# ── 정상 흐름: 두 장 → 겹침 제거 → 확인 → 등록 ─────────────────────────────
def test_extract_review_register(api, fake):
    p, u301, u302, lease = setup(api)
    bid = conv_batch(api, u301)
    fake.queue = [ok(IMG1), ok(IMG2)]
    assert api.post(f'/intake/batches/{bid}/analyze') == {'created': 2, 'reused': 0}
    assert api.get(f'/intake/batches/{bid}')['status'] == 'queued'
    assert ai.run_pending() == 2
    url, body, headers = fake.calls[0]
    assert url.endswith('/models/gemini-test-flash:generateContent') and headers['x-goog-api-key'] == 'test-key'
    assert body['generationConfig']['responseMimeType'] == 'application/json'
    assert body['contents'][0]['parts'][1]['inline_data']['mime_type'] == 'image/jpeg'
    assert api.get(f'/intake/batches/{bid}')['status'] == 'review'

    rv = api.get(f'/intake/batches/{bid}/review')
    bodies = [(x['direction'], x['body'], x['sent_date'], x['sent_time'], x['image_no']) for x in rv['messages']]
    assert bodies == [('in', '보일러가 안 켜져요', '2026-12-03', '15:01', 1), ('out', '내일 오전에 기사님 보낼게요', '2026-12-03', '15:05', 1),
                      ('in', '감사합니다', '2026-12-03', '15:06', 2)]
    assert any('302호' in w for w in rv['warnings'])  # 캡처 속 호실 ≠ 선택한 301호
    # AI 결과는 아직 장부에 없음
    assert api.get('/conversations') == []

    sent = [dict(x, body=x['body'] + ('!' if i == 2 else '')) for i, x in enumerate(rv['messages'])]  # 사용자가 한 글자 고침
    res = api.post(f'/intake/batches/{bid}/register', {'messages': sent, 'options': {'channel': '', 'title': '보일러'}})  # 화면의 빈 선택 = 기본값
    assert res['messages'] == 3
    c = api.get(f"/conversations/{res['conversation_id']}")
    assert [x['body'] for x in c['messages']][-1] == '감사합니다!'
    assert all(x['origin'] == 'ocr' and x['file_id'] for x in c['messages'])
    assert str(c['last_message_date']) == '2026-12-03'
    j = jobs()
    assert [x['status'] for x in j] == ['done', 'done'] and j[0]['input_tokens'] == 1000 and j[0]['output_tokens'] == 250
    assert j[0]['cost_usd_micro'] == 1000 * 1 + 250 * 10
    st = api.get('/ai/status')
    assert st['month']['calls'] == 2 and st['month']['cost_usd'] == 0.007

    # 같은 이미지를 다른 묶음에서 다시 → Gemini 호출 없이 재사용
    bid2 = conv_batch(api, u301, colors=('red',), conversation_id=res['conversation_id'])
    assert api.post(f'/intake/batches/{bid2}/analyze') == {'created': 0, 'reused': 1}
    assert len(fake.calls) == 2 and api.get(f'/intake/batches/{bid2}')['status'] == 'review'
    rv2 = api.get(f'/intake/batches/{bid2}/review')
    assert rv2['jobs'][0]['reused'] is True
    # 겹침은 기존 대화의 '끝부분'만 비교한다(앞쪽 메시지와 같다고 지우지 않음)
    assert [x['dup'] for x in rv2['messages']] == ['ok', 'ok']


def test_existing_conversation_overlap_marked(api, fake):
    p, u301, u302, lease = setup(api)
    cid = api.post('/conversations', {'unit_id': u301, 'channel': 'kakao', 'direction': 'in', 'body': '보일러가 안 켜져요'})['id']
    api.post(f'/conversations/{cid}/messages', {'direction': 'out', 'body': '내일 오전에 기사님 보낼게요'})
    bid = conv_batch(api, u301, colors=('blue',), conversation_id=cid)
    fake.queue = [ok(IMG2)]
    api.post(f'/intake/batches/{bid}/analyze')
    ai.run_pending()
    rv = api.get(f'/intake/batches/{bid}/review')
    assert [(x['dup'], x['include']) for x in rv['messages']] == [('duplicate', False), ('duplicate', False), ('ok', True)]
    keep = [x for x in rv['messages'] if x['include']]
    api.post(f'/intake/batches/{bid}/register', {'messages': keep})
    assert [x['body'] for x in api.get(f'/conversations/{cid}')['messages']] == ['보일러가 안 켜져요', '내일 오전에 기사님 보낼게요', '감사합니다']


# ── 실패·재시도·한도 ─────────────────────────────────────────
def test_bad_json_then_retry(api, fake):
    p, u301, u302, lease = setup(api)
    bid = conv_batch(api, u301, colors=('red',))
    fake.queue = [ok('이건 JSON이 아님')]
    api.post(f'/intake/batches/{bid}/analyze')
    ai.run_pending()
    j = jobs()[0]
    assert j['status'] == 'failed' and 'JSON' in j['error'] and j['input_tokens'] == 1000  # 실패해도 사용량은 기록
    assert api.get(f'/intake/batches/{bid}')['status'] == 'failed'
    # 형식은 JSON이지만 스키마가 틀린 경우도 실패
    fake.queue = [ok({'messages': [{'side': 'top', 'text': 'x'}]})]
    api.post(f"/ai/jobs/{j['id']}/retry")
    ai.run_pending()
    assert jobs()[0]['status'] == 'failed' and '형식' in jobs()[0]['error']
    fake.queue = [ok(IMG1)]
    api.post(f"/ai/jobs/{j['id']}/retry")
    assert api.get(f'/intake/batches/{bid}')['status'] == 'queued'
    ai.run_pending()
    assert jobs()[0]['status'] == 'done' and jobs()[0]['attempts'] == 3
    assert api.get(f'/intake/batches/{bid}')['status'] == 'review'
    api.post(f"/ai/jobs/{j['id']}/retry", status=400)  # 성공한 작업은 다시 하지 않음
    # 실패해도 직접 입력으로 등록 가능
    api.post(f'/intake/batches/{bid}/register', {'messages': []})


def test_retry_on_429_and_5xx(api, fake):
    p, u301, u302, lease = setup(api)
    bid = conv_batch(api, u301, colors=('red', 'green'))
    err = (429, json.dumps({'error': {'message': 'Resource exhausted'}}))
    fake.queue = [err, err, ok(IMG1), (503, '{}'), (503, '{}'), (503, '{}')]
    api.post(f'/intake/batches/{bid}/analyze')
    ai.run_pending()
    a, b = jobs()
    assert a['status'] == 'done' and len(fake.calls) == 6  # 429 두 번 뒤 성공 / 503 세 번(최대 2회 재시도) 뒤 실패
    assert b['status'] == 'failed' and 'Gemini 오류 503' in b['error']
    assert api.get(f'/intake/batches/{bid}')['status'] == 'review'  # 일부 성공 → 확인 가능, 실패한 장은 다시 시도 가능
    rv = api.get(f'/intake/batches/{bid}/review')
    assert [x['status'] for x in rv['jobs']] == ['done', 'failed']


def test_bad_key_not_retried(api, fake):
    p, u301, u302, lease = setup(api)
    bid = conv_batch(api, u301, colors=('red',))
    fake.queue = [(400, json.dumps({'error': {'message': 'API key not valid'}}))]
    api.post(f'/intake/batches/{bid}/analyze')
    ai.run_pending()
    assert len(fake.calls) == 1 and 'API key not valid' in jobs()[0]['error']


def test_monthly_limit(api, fake, monkeypatch):
    p, u301, u302, lease = setup(api)
    bid = conv_batch(api, u301, colors=('red', 'green'))
    monkeypatch.setenv('AI_MONTHLY_LIMIT_USD', '0.001')  # 첫 작업 비용(0.0035달러)으로 한도 초과
    fake.queue = [ok(IMG1)]
    api.post(f'/intake/batches/{bid}/analyze')
    ai.run_pending()
    a, b = jobs()
    assert a['status'] == 'done' and b['status'] == 'failed' and '한도' in b['error'] and len(fake.calls) == 1
    bid2 = conv_batch(api, u301, colors=('blue',))
    r = api.c.post(f'/api/intake/batches/{bid2}/analyze')
    assert r.status_code == 400 and '한도' in r.json()['detail']
    assert api.get('/ai/status')['over_limit'] is True


def test_long_capture_slices_merged(api, fake):
    p, u301, u302, lease = setup(api)
    bid = api.post('/intake/batches', {'doc_type': 'conversation', 'unit_id': u301})['id']
    upload(api, bid, png('red', (100, 350)), 'long.png')  # 높이 > 2.4배 → 200px 조각 2개(150~350)
    s1 = {'messages': [msg('left', '첫 메시지입니다', '오후 1:00'), msg('right', '두번째 메시지', '오후 1:01')]}
    s2 = {'messages': [msg('left', '첫 메시지입니다', '오후 1:00'), msg('right', '두번째 메시지', '오후 1:01'), msg('left', '세번째', '오후 1:02')]}
    fake.queue = [ok(s1), ok(s2)]
    api.post(f'/intake/batches/{bid}/analyze')
    ai.run_pending()
    assert len(fake.calls) == 2 and jobs()[0]['result']['slices'] == 2
    assert [x['body'] for x in api.get(f'/intake/batches/{bid}/review')['messages']] == ['첫 메시지입니다', '두번째 메시지', '세번째']


def test_register_validation(api, fake):
    p, u301, u302, lease = setup(api)
    bid = conv_batch(api, u301, colors=('red',))
    other = conv_batch(api, u301, colors=('green',))
    fid = api.get(f'/intake/batches/{other}')['items'][0]['file_id']
    api.post(f'/intake/batches/{bid}/register', {'messages': [{'direction': 'in', 'body': 'x', 'file_id': fid}]}, status=400)
    api.post(f'/intake/batches/{bid}/register', {'messages': [{'direction': 'in', 'body': '  '}]}, status=400)
    api.post(f'/intake/batches/{bid}/register', {'messages': [{'direction': 'left', 'body': 'x'}]}, status=400)
    # 등록된 '중복 의심'은 표시가 남는다
    fid = api.get(f'/intake/batches/{bid}')['items'][0]['file_id']
    r = api.post(f'/intake/batches/{bid}/register', {'messages': [{'direction': 'in', 'body': '네', 'file_id': fid, 'dup_state': 'suspect'}]})
    assert api.get(f"/conversations/{r['conversation_id']}")['messages'][0]['dup_state'] == 'suspect'
    # 대화가 아닌 묶음은 분석 불가
    pb = api.post('/intake/batches', {'doc_type': 'room_photo', 'unit_id': u301})['id']
    api.post(f'/intake/batches/{pb}/analyze', status=400)


# ── 요약·연결 테스트 ─────────────────────────────────────────
def test_summarize_and_connection_test(api, fake):
    p, u301, u302, lease = setup(api)
    cid = api.post('/conversations', {'unit_id': u301, 'channel': 'sms', 'direction': 'in', 'body': '12월 월세 보냈습니다'})['id']
    fake.queue = [ok({'title': '12월 월세 입금 알림', 'summary': '세입자가 12월 월세를 보냈다고 알림.'})]
    r = api.post(f'/conversations/{cid}/summarize')
    c = api.get(f'/conversations/{cid}')
    assert c['summary_source'] == 'ai' and c['summary'] == r['summary'] and c['title'] == '12월 월세 입금 알림'
    sent = fake.calls[0][1]['contents'][0]['parts'][0]['text']
    assert '12월 월세 보냈습니다' in sent and 'inline_data' not in json.dumps(fake.calls[0][1])  # 텍스트만 전송
    # 제목이 이미 있으면 바꾸지 않음, 요약은 새로 씀
    fake.queue = [ok({'title': '다른 제목', 'summary': '새 요약'})]
    api.post(f'/conversations/{cid}/summarize')
    c = api.get(f'/conversations/{cid}')
    assert c['title'] == '12월 월세 입금 알림' and c['summary'] == '새 요약'
    # 실패해도 기록이 남고 오류 메시지
    fake.queue = [(500, '{}')] * 3
    r = api.c.post(f'/api/conversations/{cid}/summarize')
    assert r.status_code == 502
    assert jobs()[-1]['status'] == 'failed' and jobs()[-1]['kind'] == 'summary'
    # 연결 테스트
    fake.queue = [ok('OK')]
    assert api.post('/ai/test')['reply'] == 'OK'
    fake.queue = [(404, json.dumps({'error': {'message': 'models/x is not found'}}))]
    r = api.c.post('/api/ai/test')
    assert r.status_code == 502 and '모델 이름' in r.json()['detail']


def test_background_worker_and_recover(api, fake):
    import time

    p, u301, u302, lease = setup(api)
    bid = conv_batch(api, u301, colors=('red',))
    # 서버가 '실행 중'에 멈췄던 작업 → 재시작 때 대기로 복구
    fake.queue = [ok(IMG1)]
    api.post(f'/intake/batches/{bid}/analyze')
    with db.Session.begin() as s:
        s.execute(db.ai_jobs.update().values(status='running'))
    ai.WORKER.start()  # recover() 후 스레드 시작
    try:
        for _ in range(50):
            if api.get(f'/intake/batches/{bid}')['status'] == 'review':
                break
            time.sleep(0.1)
        assert api.get(f'/intake/batches/{bid}')['status'] == 'review'
        assert ai.WORKER.alive() and api.get('/ai/status')['worker'] is True
    finally:
        ai.WORKER.stop = True
        ai.WORKER.wake()
        ai.WORKER.thread.join(5)
