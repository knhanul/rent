"""기본 장부 업무 흐름: 계약·갱신·청구·수납·공과금·정산 (v0.5 흐름 유지 확인)."""
import io
from datetime import timedelta

from openpyxl import Workbook

from app.config import TODAY
from app.imports import parse_workbook


def setup_lease(api, days_left=100):
    p = api.post('/items/properties', {'name': '테스트건물'})['id']
    u = api.post('/items/units', {'property_id': p, 'number': '101'})['id']
    t = api.post('/items/tenants', {'name': '테스트 세입자'})['id']
    today = TODAY()
    end = today + timedelta(days=days_left)
    lease = api.post('/items/leases', {
        'unit_id': u, 'tenant_id': t, 'start_date': str(today - timedelta(days=500)), 'end_date': str(end),
        'deposit': 5000000, 'rent': 500000, 'fee': 50000, 'due_day': 10, 'status': 'active',
    })['id']
    return p, u, t, lease, end


def test_workflow(api):
    p, u, t, lease, end = setup_lease(api)
    today = TODAY()
    # 같은 호실에 활성 계약 두 개 금지
    api.post('/items/leases', {'unit_id': u, 'tenant_id': t, 'status': 'active'}, status=409)

    # 갱신 협의는 누적되고, 확정하면 이전 계약은 보존된 채 새 계약 생성
    r = api.post('/renewals', {'lease_id': lease, 'intent': 'thinking', 'stage': 'open', 'contact_date': str(today), 'note': '검토 중'})['id']
    api.post('/renewals', {'lease_id': lease, 'intent': 'renew', 'stage': 'agreed', 'contact_date': str(today),
                           'proposed_rent': 520000, 'note': '갱신 희망'})
    new = api.post(f'/renewals/{r}/confirm', {
        'start_date': str(end + timedelta(days=1)), 'end_date': str(end + timedelta(days=366)),
        'deposit': 5000000, 'rent': 520000, 'fee': 50000, 'due_day': 10,
    })['id']
    data = api.get('/data')
    events = data['renewal_events']
    assert len(events) == 3
    assert any(e['proposed_rent'] == 520000 for e in events)  # 협의 당시 조건도 이력에 남음
    assert next(x for x in data['leases'] if x['id'] == new)['status'] == 'planned'
    assert next(x for x in data['leases'] if x['id'] == lease)['status'] == 'active'

    # 월 청구는 한 번만 생성
    month = today.strftime('%Y-%m')
    assert api.post('/charges/generate', {'month': month})['created'] == 1
    assert api.post('/charges/generate', {'month': month})['created'] == 0
    ch = api.get('/data')['charges'][0]['id']

    # 부분 납부 배분, 초과 배분 차단, 연결 취소
    tx = api.post('/items/transactions', {'date': str(today), 'direction': 'in', 'amount': 550000, 'payer': '테스트 세입자'})['id']
    api.post('/allocations', {'transaction_id': tx, 'charge_id': ch, 'amount': 200000})
    api.post('/allocations', {'transaction_id': tx, 'charge_id': ch, 'amount': 350000})
    api.post('/allocations', {'transaction_id': tx, 'charge_id': ch, 'amount': 1}, status=400)
    alloc = api.get('/data')['allocations'][0]
    assert alloc['amount'] == 550000
    api.put(f'/items/transactions/{tx}', {'amount': 1}, status=400)  # 배분된 거래는 수정 불가
    api.post(f'/allocations/{alloc["id"]}/reverse')
    assert api.get('/data')['allocations'] == []

    # 공과금·검침 (검침 종류 기본값 regular)
    util = api.post('/items/utilities', {'unit_id': u, 'kind': 'gas', 'customer_no': 'TEST'})['id']
    rd = api.post('/items/readings', {'utility_id': util, 'reading_date': str(today), 'value': '0123.4', 'unit_label': 'm³'})['id']
    reading = next(x for x in api.get('/data')['readings'] if x['id'] == rd)
    assert reading['value'] == '0123.4' and reading['kind'] == 'regular'
    api.put(f'/items/readings/{rd}', {'utility_id': util + 999}, status=400)  # 연결 변경 불가

    # 시설 업무, 정산 초안 → 확정 시 계약 종료와 갱신 종료
    api.post('/items/tasks', {'unit_id': u, 'title': '점검', 'kind': '점검', 'status': 'open'})
    st = api.post('/settlements', {'lease_id': new, 'move_date': str(today), 'deposit': 5000000,
                                   'items': [{'label': '전기', 'type': 'deduct', 'amount': 10000}]})
    assert st['refund'] == 4990000
    api.post(f'/settlements/{st["id"]}/finalize')
    api.post(f'/settlements/{st["id"]}/finalize', status=400)

    # 변경 이력은 별도 API로, 호실별 필터
    hist = api.get(f'/history?unit_id={u}')
    assert hist and all(h['unit_id'] == u for h in hist)
    assert api.c.get('/api/export').status_code == 200


def test_bank_csv_dedupe(api):
    csv = '날짜,구분,금액,입금자,분류,비고,거래번호\n2026-01-05,입금,"500,000",홍길동,월세,,A-1\n2026-01-06,출금,30000,관리,수리,,A-2\n'
    files = {'file': ('bank.csv', csv.encode('utf-8'), 'text/csv')}
    r = api.c.post('/api/bank-import', files=files)
    assert r.json() == {'created': 2, 'skipped': 0}
    r = api.c.post('/api/bank-import', files=files)
    assert r.json() == {'created': 0, 'skipped': 2}
    tx = api.get('/data')['transactions']
    assert {x['source'] for x in tx} == {'csv'}


def test_excel_parser_and_import(api):
    w = Workbook()
    s = w.active
    s.title = '2026월세'
    s.append(['호실', '세입자', '전화번호', '보증금', '월세', '관리비', '합계', '청소비', '입주일', '만기일'])
    s.append([101, '테스트', '010-0000-0000', 1000000, None, None, 500000, 0, '2026-01-01', '2027-02-30'])
    b = io.BytesIO()
    w.save(b)
    r = parse_workbook(b.getvalue(), 'rent')['rows'][0]
    assert r['room'] == '101' and r['end_date'] is None and r['agreed_total'] == 500000 and len(r['warnings']) == 2

    pid = api.post('/items/properties', {'name': '트라움'})['id']
    form = {'kind': 'rent', 'mode': 'commit', 'property_id': str(pid)}
    upload = {'file': ('t.xlsx', b.getvalue())}
    assert api.c.post('/api/import', data=form, files=upload).json() == {'created': 1, 'skipped': 0}
    assert api.c.post('/api/import', data=form, files=upload).json() == {'created': 0, 'skipped': 1}
    data = api.get('/data')
    assert data['units'][0]['number'] == '101' and data['leases'][0]['status'] == 'active'
    assert len(api.get('/legacy')) == 1
