"""3단계: 검침값 점검(코드 규칙), 고객번호 변경 이력, 계량기·고지서 AI 읽기(가짜 Gemini) → 사용자 확인 → 등록."""
import json

from sqlalchemy import select

from app import db
from app.services import ai

from test_ai import fake, ok, png  # noqa: F401  (fixture 재사용)
from test_intake import setup, upload


def util(api, unit, kind='electric', **k):
    return api.post('/items/utilities', {'unit_id': unit, 'kind': kind, **k})['id']


def reading(api, uid, d, value, status=200, **k):
    r = api.c.post('/api/items/readings', json={'utility_id': uid, 'reading_date': d, 'value': value, **k})
    assert r.status_code == status, r.text
    return r.json()


def test_reading_checks(api):
    p, u301, u302, lease = setup(api)
    e = util(api, u301, customer_no='111', meter_no='M-1')
    reading(api, e, '2026-09-01', '01000', unit_label='kWh')
    reading(api, e, '2026-10-01', '01300')  # 하루 10
    # 숫자가 아니면 오류
    assert 'detail' in reading(api, e, '2026-10-15', '1,2a', status=400)
    # 직전보다 작음 → 428(확인 필요) → 확인하면 저장
    r = reading(api, e, '2026-11-01', '01250', status=428)
    assert '직전 검침' in r['detail']
    reading(api, e, '2026-11-01', '01250', confirm_warnings=True)
    # 계량기 교체는 작아도 경고 없음
    reading(api, e, '2026-11-02', '00010', kind='replaced')
    # 교체 이후 기준으로 평소 사용량 비교: 교체 후 두 검침(하루 10) 다음 크게 뛰면 경고
    reading(api, e, '2026-11-12', '00110')
    chk = api.get(f'/utilities/{e}/check?value=02000&reading_date=2026-11-22')
    assert chk['usage'] == 1890 and any('배 많습니다' in w for w in chk['warnings'])
    assert api.get(f'/utilities/{e}/check?value=00210&reading_date=2026-11-22')['warnings'] == []
    # 입주·퇴실 검침은 계약 연결 필요(경고), 미래 날짜 경고
    chk = api.get(f'/utilities/{e}/check?value=00300&reading_date=2099-01-01&kind=move_out')
    assert len(chk['warnings']) == 2
    reading(api, e, '2026-11-20', '00200', kind='move_out', lease_id=lease)
    # 수정할 때는 자기 자신을 빼고 비교
    rid = reading(api, e, '2026-11-25', '00250')['id']
    r = api.c.put(f'/api/items/readings/{rid}', json={'value': '00260'})
    assert r.status_code == 200, r.text


def test_customer_number_change_keeps_history(api):
    p, u301, u302, lease = setup(api)
    e = util(api, u301, customer_no='111', meter_no='M-1', started_on='2025-01-01')
    reading(api, e, '2026-09-01', '05000')
    api.post(f'/utilities/{e}/change', {'customer_no': '222', 'payer_name': '김세입'}, status=400)  # 적용일 필수
    new = api.post(f'/utilities/{e}/change', {'customer_no': '222', 'payer_name': '김세입', 'started_on': '2026-10-01'})['id']
    us = {x['id']: x for x in api.get('/data')['utilities']}
    assert str(us[e]['ended_on']) == '2026-09-30' and us[e]['customer_no'] == '111'  # 이전 기록 보존
    assert us[new]['customer_no'] == '222' and us[new]['meter_no'] == 'M-1' and str(us[new]['started_on']) == '2026-10-01'
    api.post(f'/utilities/{e}/change', {'customer_no': '333', 'started_on': '2026-11-01'}, status=400)  # 종료된 기록
    # 새 기록의 검침도 같은 호실·종류의 이전 기록과 이어서 비교
    assert reading(api, new, '2026-10-02', '04000', status=428)
    assert any('종료' in w for w in api.get(f'/utilities/{e}/check?value=05100&reading_date=2026-10-05')['warnings'])


METER = {'value': '01300', 'unit_label': 'kWh', 'meter_no': 'M-1', 'note': None}


def meter_batch(api, unit, colors=('red',), **opts):
    bid = api.post('/intake/batches', {'doc_type': 'meter_electric', 'unit_id': unit, 'options': opts})['id']
    for c in colors:
        upload(api, bid, png(c), c + '.png')
    return bid


def test_meter_ai_suggestion_and_register(api, fake):  # noqa: F811
    p, u301, u302, lease = setup(api)
    e = util(api, u301, meter_no='M-1')
    reading(api, e, '2026-10-01', '01000')
    bid = meter_batch(api, u301)
    fake.queue = [ok(METER)]
    assert api.post(f'/intake/batches/{bid}/analyze')['created'] == 1
    ai.run_pending()
    rv = api.get(f'/intake/batches/{bid}/review')
    sug = rv['suggestion']
    assert sug['value'] == '01300' and sug['utility_id'] == e and sug['previous'] == {'date': '2026-10-01', 'value': '01000'}
    assert rv['warnings'] == []
    assert 'inline_data' in json.dumps(fake.calls[0][1]) and '계량기' in fake.calls[0][1]['contents'][0]['parts'][0]['text']
    # AI 값은 장부에 아직 없음 → 사용자가 입력란에 넣고 등록
    assert len(api.get('/data')['readings']) == 1
    res = api.post(f'/intake/batches/{bid}/register', {'options': {'utility_id': str(e), 'reading_value': '01300',
                                                                     'reading_date': '2026-11-01', 'unit_label': 'kWh'}})
    r = next(x for x in api.get('/data')['readings'] if x['id'] == res['reading_id'])
    assert r['source'] == 'ai' and r['value'] == '01300'
    # 사용자가 값을 고치면 직접 입력으로 기록, 직전보다 작으면 확인 필요
    bid2 = meter_batch(api, u301, colors=('red',))
    fake.queue = []
    api.post(f'/intake/batches/{bid2}/analyze')  # 같은 사진 → 재사용, 호출 없음
    assert len(fake.calls) == 1
    o = {'utility_id': str(e), 'reading_value': '01200', 'reading_date': '2026-11-02'}
    api.post(f'/intake/batches/{bid2}/register', {'options': o}, status=428)
    res = api.post(f'/intake/batches/{bid2}/register', {'options': o, 'confirm_warnings': True})
    assert next(x for x in api.get('/data')['readings'] if x['id'] == res['reading_id'])['source'] == 'manual'


def test_meter_ai_unreadable_and_mismatch(api, fake):  # noqa: F811
    p, u301, u302, lease = setup(api)
    e = util(api, u301, meter_no='M-1')
    bid = meter_batch(api, u301, colors=('red', 'green'), utility_id=str(e))
    fake.queue = [ok({'value': '12?4', 'unit_label': None, 'meter_no': 'X-9', 'note': '흐림'}), ok({'value': None, 'note': '가려짐'})]
    api.post(f'/intake/batches/{bid}/analyze')
    ai.run_pending()
    rv = api.get(f'/intake/batches/{bid}/review')
    assert rv['suggestion']['value'] is None
    assert any('숫자가 아님' in (r['note'] or '') for r in rv['results'])
    text = ' '.join(rv['warnings'])
    assert '읽지 못했습니다' in text and '선택한 계량기와 다릅니다' in text and '기록에 없습니다' in text
    # 유형을 바꾸면 이전 유형의 AI 상태는 사라짐
    assert api.put(f'/intake/batches/{bid}', {'doc_type': 'room_photo'})['status'] == 'held'
    assert api.put(f'/intake/batches/{bid}', {'doc_type': 'meter_electric'})['status'] == 'review'


BILL = {'provider': '한국전력공사', 'customer_no': '01-2345-6789', 'period_start': '2026-10-01', 'period_end': '2026-10-31',
        'amount': 45210, 'due_date': '2026-11-25', 'usage': '300', 'usage_unit': 'kWh', 'billed_to': '트라움 301호', 'note': None}


def test_bill_ai_and_register(api, fake):  # noqa: F811
    p, u301, u302, lease = setup(api)
    e = util(api, u301, customer_no='0123456789')
    bid = api.post('/intake/batches', {'doc_type': 'bill'})['id']  # 호실 없이 시작 가능
    upload(api, bid, png('red'), 'bill.png')
    pdf = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF'
    r = api.c.post(f'/api/intake/batches/{bid}/files', files={'file': ('bill.pdf', pdf, 'application/pdf')})
    assert r.status_code == 200
    fake.queue = [ok(BILL), ok({'amount': '45,210', 'period_start': '2026-13-01', 'customer_no': None})]
    api.post(f'/intake/batches/{bid}/analyze')
    ai.run_pending()
    assert fake.calls[1][1]['contents'][0]['parts'][1]['inline_data']['mime_type'] == 'application/pdf'
    rv = api.get(f'/intake/batches/{bid}/review')
    sug = rv['suggestion']
    assert sug['amount'] == 45210 and sug['utility_id'] == e and sug['unit_id'] == u301 and rv['warnings'] == []
    assert rv['results'][1]['amount'] == 45210 and rv['results'][1]['period_start'] is None  # 잘못된 날짜는 비움
    res = api.post(f'/intake/batches/{bid}/register', {'options': {
        'utility_id': str(e), 'amount': '45210', 'period_start': '2026-10-01', 'period_end': '2026-10-31', 'due_date': '2026-11-25'}})
    bill = next(x for x in api.get('/data')['utility_bills'] if x['id'] == res['bill_id'])
    assert bill['amount'] == 45210 and bill['paid_on'] is None
    fs = api.get(f'/files?unit_id={u301}')
    assert len(fs) == 2 and all(f['doc_type'] == 'bill' and {'type': 'bill', 'id': bill['id'], 'role': 'bill'} in f['links'] for f in fs)
    # 납부 기록은 장부에서 수정
    api.put(f"/items/utility_bills/{bill['id']}", {'paid_on': '2026-11-20'})


def test_bill_without_utility_keeps_original_only(api, fake):  # noqa: F811
    p, u301, u302, lease = setup(api)
    bid = api.post('/intake/batches', {'doc_type': 'bill'})['id']
    upload(api, bid, png('red'), 'bill.png')
    fake.queue = [ok(dict(BILL, customer_no='999'))]
    api.post(f'/intake/batches/{bid}/analyze')
    ai.run_pending()
    assert any('같은 공과금 기록이 없습니다' in w for w in api.get(f'/intake/batches/{bid}/review')['warnings'])
    api.post(f'/intake/batches/{bid}/register', {'options': {'amount': '45210'}}, status=400)  # 내역은 공과금 선택 필요
    res = api.post(f'/intake/batches/{bid}/register', {'options': {}})
    assert 'bill_id' not in res
    with db.Session() as s:
        assert s.execute(select(db.utility_bills)).first() is None
