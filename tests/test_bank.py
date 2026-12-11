"""5단계: 은행 거래내역 캡처 → 거래 후보(중복·의심 표시) → 사용자 확인 → 등록(중복 차단, 자동 배분 없음),
계약서·영수증 AI 읽기(제안) → 사용자 확인, 첨부 다중 연결."""
from datetime import date

from app.services import ai, banktx

from test_ai import fake, jobs, ok, png  # noqa: F401  (fixture 재사용)
from test_intake import setup, upload


def tx(date_text, amount, direction='in', time=None, balance=None, who='김세입', **k):
    return dict(date_text=date_text, time=time, direction=direction, amount=amount, balance=balance, counterpart=who, memo=None,
                truncated=False, **k)


def batch(api, doc_type, colors, **extra):
    b = api.post('/intake/batches', {'source': 'inbox', 'doc_type': doc_type, **extra})['id']
    fids = [upload(api, b, png(c), f'{c}.png')['file_id'] for c in colors]
    return b, fids


def test_date_parsing_and_compare():
    today = date(2026, 12, 11)
    assert banktx.parse_date('2026.11.28', today) == '2026-11-28'
    assert banktx.parse_date('11.28 (목)', today) == '2026-11-28'
    assert banktx.parse_date('12월 25일', today) == '2025-12-25'  # 오늘보다 뒤 → 작년
    assert banktx.parse_date('26.01.03', today) == '2026-01-03'
    assert banktx.parse_date('어제', today) is None and banktx.parse_date('13.45', today) is None
    a = dict(date='2026-11-28', amount=500000, direction='in', time='14:03', balance=1200000, payer='김세입')
    assert banktx.compare(a, dict(a, payer='김세입(301)')) == 'duplicate'
    assert banktx.compare(a, dict(a, balance=1700000)) is None  # 잔액 다름 → 다른 거래
    assert banktx.compare(a, dict(a, time=None, balance=None)) == 'suspect'
    assert banktx.compare(a, dict(a, payer='박이웃')) is None
    assert banktx.compare(dict(a, balance=None), dict(a, balance=None)) == 'duplicate'  # 시각+이름 같음


def test_bank_capture_review_register(api, fake):
    p, u301, u302, lease = setup(api)
    # 이미 장부에 있는 거래(CSV 등으로 등록)
    api.post('/items/transactions', {'date': '2026-11-20', 'direction': 'in', 'amount': 300000, 'payer': '박이웃'})
    b, (f1, f2) = batch(api, 'bank', ['red', 'green'])
    fake.queue = [
        ok({'bank': '국민은행', 'account': '123-**-456', 'transactions': [
            tx('2026.11.28', 500000, time='14:03', balance=1200000),
            tx('2026.11.27', 50000, 'out', time='09:00', balance=700000, who='관리비'),
            tx('11.20', 300000, who='박이웃'),  # 장부와 같아 보임(시각·잔액 없음) → 의심
        ]}),
        ok({'transactions': [
            tx('2026.11.28', 500000, time='14:03', balance=1200000, who='김세입(301)'),  # 앞 캡처와 겹침 → 중복
            tx(None, 70000, time='10:00'),  # 날짜 못 읽음 → 빼 둠
            tx('2026.11.30', 450000, time='18:10', balance=1650000, who='이새입'),
        ]}),
    ]
    assert api.post(f'/intake/batches/{b}/analyze')['created'] == 2
    ai.run_pending()
    rv = api.get(f'/intake/batches/{b}/review')
    cs = rv['candidates']
    state = [(c['amount'], c['dup'], c['include']) for c in cs]
    assert state == [(500000, 'ok', True), (50000, 'ok', True), (300000, 'suspect', False), (500000, 'duplicate', False),
                     (70000, 'incomplete', False), (450000, 'ok', True)]
    assert '앞 캡처' in cs[3]['reason'] and cs[0]['date'] == '2026-11-28'
    # 장부에는 아직 아무것도 없음(AI 결과는 ai_jobs에만)
    assert len(api.get('/data')['transactions']) == 1
    send = [dict(date=c['date'], time=c['time'], direction=c['direction'], amount=c['amount'], payer=c['payer'],
                 balance=c['balance'], note=c['note'], file_id=c['file_id']) for c in cs if c['include']]
    # 사용자가 실수로 겹친 거래를 다시 넣어도 저장되지 않음(차단)
    dup = dict(send[0])
    # 의심 거래를 넣으면 확인 필요(428)
    sus = dict(date='2026-11-20', time=None, direction='in', amount=300000, payer='박이웃', balance=None, note='', file_id=f1)
    r = api.c.post(f'/api/intake/batches/{b}/register', json={'transactions': send + [dup, sus]})
    assert r.status_code == 428 and '박이웃' in r.json()['detail']
    res = api.post(f'/intake/batches/{b}/register', {'transactions': send + [dup], 'confirm_warnings': False})
    assert len(res['transactions']) == 3 and res['skipped'] == 1
    d = api.get('/data')
    assert len(d['transactions']) == 4 and d['allocations'] == []  # 자동 수납 배분 없음
    t = next(x for x in d['transactions'] if x['amount'] == 500000)
    assert t['source'] == 'capture' and t['time'] == '14:03' and t['balance'] == 1200000
    # 캡처 원본이 거래에 연결
    assert [x['type'] for x in api.get(f"/links?type=transaction&id={t['id']}")] == ['file']
    # 같은 캡처를 다시 등록해도 장부 거래와 같아 저장되지 않음
    b2, _ = batch(api, 'bank', ['red'])
    res = api.post(f'/intake/batches/{b2}/register', {'transactions': send[:1]})
    assert res['transactions'] == [] and res['skipped'] == 1
    # 직접 입력도 같은 거래면 확인 필요
    r = api.c.post('/api/items/transactions', json={'date': '2026-11-28', 'direction': 'in', 'amount': 500000, 'payer': '김세입'})
    assert r.status_code == 428


def test_contract_ai_suggestion_and_warnings(api, fake):
    p, u301, u302, lease = setup(api)
    api.put(f'/items/leases/{lease}', {'deposit': 5000000, 'rent': 450000, 'start_date': '2026-01-01'})
    b, _ = batch(api, 'contract', ['red', 'green'], unit_id=u301, lease_id=lease)
    fake.queue = [
        ok({'tenant_name': '김세입', 'unit_no': '302호', 'deposit': '5,000,000', 'rent': 500000, 'start_date': '2026-01-01',
            'end_date': '2027-12-31', 'due_day': 10}),
        ok({'tenant_name': None, 'special_terms': '반려동물 금지', 'rent': None}),
    ]
    api.post(f'/intake/batches/{b}/analyze')
    ai.run_pending()
    rv = api.get(f'/intake/batches/{b}/review')
    sg = rv['suggestion']
    assert sg['deposit'] == 5000000 and sg['rent'] == 500000 and sg['special_terms'] == '반려동물 금지' and sg['due_day'] == 10
    w = ' '.join(rv['warnings'])
    assert '월세' in w and '302호' in w
    # 등록하면 원본만 계약에 연결되고, 계약 정보는 바뀌지 않음(반영은 사용자가 계약 수정에서)
    api.post(f'/intake/batches/{b}/register', {})
    l = next(x for x in api.get('/data')['leases'] if x['id'] == lease)
    assert l['rent'] == 450000
    assert len(api.get(f'/links?type=lease&id={lease}')) == 2


def test_receipt_to_task_and_expense(api, fake):
    p, u301, u302, lease = setup(api)
    task = api.post('/items/tasks', {'unit_id': u301, 'title': '수전 교체', 'kind': '수리', 'status': 'doing'})['id']
    b, (f1,) = batch(api, 'receipt', ['red'])
    fake.queue = [ok({'vendor': '동네설비', 'date': '2026-12-01', 'amount': '85,000원', 'items': '수전 교체', 'payment_method': '이체'})]
    api.post(f'/intake/batches/{b}/analyze')
    ai.run_pending()
    sg = api.get(f'/intake/batches/{b}/review')['suggestion']
    assert sg['amount'] == 85000 and sg['vendor'] == '동네설비'
    opts = {'task_id': str(task), 'amount': '85000', 'date': '2026-12-01', 'vendor': '동네설비', 'apply_cost': '1', 'record_tx': '1',
            'category': '수리비'}
    res = api.post(f'/intake/batches/{b}/register', {'options': opts})
    d = api.get('/data')
    assert next(t for t in d['tasks'] if t['id'] == task)['cost'] == 85000
    out = next(t for t in d['transactions'] if t['id'] == res['transactions'][0])
    assert out['direction'] == 'out' and out['amount'] == 85000 and out['payer'] == '동네설비'
    ls = {(x['type'], x['role']) for x in api.get(f'/links?type=file&id={f1}')}
    assert ls == {('task', 'receipt'), ('transaction', 'receipt')}


def test_file_multi_links(api):
    p, u301, u302, lease = setup(api)
    task = api.post('/items/tasks', {'unit_id': u301, 'title': '도배', 'kind': '수리', 'status': 'open'})['id']
    t = api.post('/items/transactions', {'date': '2026-12-01', 'direction': 'out', 'amount': 120000, 'payer': '도배집'})['id']
    b, (f1,) = batch(api, 'other', ['red'])
    api.post(f'/intake/batches/{b}/register', {})
    # 건물 전체 자료(호실 없음)도 여러 업무에 연결: 계약·업무·거래
    for typ, i in (('lease', lease), ('task', task), ('transaction', t)):
        api.post('/links', {'a_type': 'file', 'a_id': f1, 'b_type': typ, 'b_id': i})
    assert {x['type'] for x in api.get(f'/links?type=file&id={f1}')} == {'lease', 'task', 'transaction'}
    api.post('/links', {'a_type': 'transaction', 'a_id': t, 'b_type': 'task', 'b_id': task}, status=400)  # 파일·대화 연결만
