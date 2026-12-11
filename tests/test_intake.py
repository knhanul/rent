"""1단계: 통합 수집함(공통 등록 모듈), 스마트폰 공유 대비 경로, PWA 파일."""
import io
import json

from PIL import Image
from fastapi.testclient import TestClient

from app.config import UPLOAD
from app.main import app


def img(color, shot=None):
    buf = io.BytesIO()
    im = Image.new('RGB', (30, 20), color)
    exif = im.getexif()
    if shot:
        exif[36867] = shot
    im.save(buf, 'JPEG', exif=exif)
    return buf.getvalue()


def setup(api):
    p = api.post('/items/properties', {'name': '트라움'})['id']
    u301 = api.post('/items/units', {'property_id': p, 'number': '301', 'floor': '3'})['id']
    u302 = api.post('/items/units', {'property_id': p, 'number': '302', 'floor': '3'})['id']
    t = api.post('/items/tenants', {'name': '김세입'})['id']
    lease = api.post('/items/leases', {'unit_id': u301, 'tenant_id': t, 'status': 'active'})['id']
    return p, u301, u302, lease


def upload(api, bid, raw, name='a.jpg', status=200):
    r = api.c.post(f'/api/intake/batches/{bid}/files', files={'file': (name, raw, 'image/jpeg')})
    assert r.status_code == status, r.text
    return r.json()


def test_inbox_flow_room_photos(api):
    p, u301, u302, lease = setup(api)
    # 공유로 들어온 묶음: 유형·호실 없음 → 정보 확인 필요
    bid = api.post('/intake/batches', {'source': 'share'})['id']
    assert api.get(f'/intake/batches/{bid}')['status'] == 'needs_info'
    a = upload(api, bid, img('red', '2025:03:04 05:06:07'), 'a.jpg')
    b = upload(api, bid, img('green'), 'b.jpg')
    c = upload(api, bid, img('blue'), 'c.jpg')
    assert upload(api, bid, img('red', '2025:03:04 05:06:07'))['same_batch'] is True  # 같은 묶음에 같은 사진 두 번 → 하나
    assert api.get('/data')['intake_open'] == 1
    # 수집만 된 파일은 첨부 목록에 나오지 않음
    assert api.get('/files') == []

    # 호실·계약 연결 검증
    api.put(f'/intake/batches/{bid}', {'unit_id': u302, 'lease_id': lease}, status=400)
    other = api.post('/items/properties', {'name': '다른건물'})['id']
    api.put(f'/intake/batches/{bid}', {'property_id': other, 'unit_id': u301}, status=400)
    v = api.put(f'/intake/batches/{bid}', {'doc_type': 'room_photo', 'unit_id': u301, 'lease_id': lease,
                                          'options': {'category': '화장실', 'purpose': '입주 시'}})
    assert v['status'] == 'held' and v['property_id'] == p
    # 호실을 바꾸면 계약 선택이 풀림
    v = api.put(f'/intake/batches/{bid}', {'unit_id': u302})
    assert v['lease_id'] is None
    api.put(f'/intake/batches/{bid}', {'unit_id': u301, 'lease_id': lease})

    # 순서 변경 (c, a, b)
    items = {i['file_id']: i['id'] for i in api.get(f'/intake/batches/{bid}')['items']}
    order = [items[c['file_id']], items[a['file_id']], items[b['file_id']]]
    api.put(f'/intake/batches/{bid}/order', {'item_ids': order[:2]}, status=400)
    api.put(f'/intake/batches/{bid}/order', {'item_ids': order})
    assert [i['id'] for i in api.get(f'/intake/batches/{bid}')['items']] == order

    res = api.post(f'/intake/batches/{bid}/register', {})
    assert res['files'] == [c['file_id'], a['file_id'], b['file_id']]
    photos = {f['id']: f for f in api.get(f'/files?unit_id={u301}')}
    assert set(photos) == set(res['files'])
    fa = photos[a['file_id']]
    assert (fa['category'], fa['purpose'], fa['doc_type'], fa['lease_id']) == ('화장실', '입주 시', 'room_photo', lease)
    assert fa['captured_at'] == '2025-03-04T05:06:07' and fa['capture_source'] == 'exif'  # 촬영일 미입력 → EXIF 유지
    assert photos[b['file_id']]['capture_source'] == 'unknown'
    assert api.get('/data')['intake_open'] == 0
    # 끝난 묶음은 고칠 수 없음
    api.put(f'/intake/batches/{bid}', {'unit_id': u302}, status=409)
    upload(api, bid, img('white'), status=409)
    assert [x['id'] for x in api.get('/intake/batches?state=done')] == [bid]


def test_reused_file_is_linked_not_overwritten(api):
    p, u301, u302, lease = setup(api)
    raw = img('purple')
    b1 = api.post('/intake/batches', {'doc_type': 'room_photo', 'unit_id': u301, 'source': 'room'})['id']
    fid = upload(api, b1, raw)['file_id']
    api.post(f'/intake/batches/{b1}/register', {'options': {'category': '주방'}})
    # 같은 사진을 302호 수리 자료로 다시 올림 → 기존 파일 재사용, 301호 사진 정보는 그대로, 수리 업무에 연결
    b2 = api.post('/intake/batches', {'doc_type': 'repair', 'unit_id': u302})['id']
    up = upload(api, b2, raw)
    assert up['reused'] is True and up['file_id'] == fid
    api.post(f'/intake/batches/{b2}/register', {}, status=400)  # 업무 제목 필요
    res = api.post(f'/intake/batches/{b2}/register', {'options': {'task_title': '싱크대 누수'}})
    f = api.get(f'/files?unit_id={u301}')[0]
    assert f['category'] == '주방' and f['unit_id'] == u301
    assert {'type': 'task', 'id': res['task_id'], 'role': 'repair_photo'} in f['links']
    assert next(t for t in api.get('/data')['tasks'] if t['id'] == res['task_id'])['unit_id'] == u302


def test_register_conversation_meter_contract_bank(api):
    p, u301, u302, lease = setup(api)
    # 대화: 새 대화 묶음 + 캡처 연결 + 공유 텍스트는 원문 메시지로
    b = api.post('/intake/batches', {'source': 'share', 'shared_text': '보일러 수리 언제 오나요?'})['id']
    f1 = upload(api, b, img('red'))['file_id']
    f2 = upload(api, b, img('blue'))['file_id']
    api.put(f'/intake/batches/{b}', {'doc_type': 'conversation', 'unit_id': u301, 'lease_id': lease,
                                     'options': {'channel': 'kakao', 'topic': '시설 수리', 'title': '보일러'}})
    res = api.post(f'/intake/batches/{b}/register', {})
    conv = api.get(f'/conversations/{res["conversation_id"]}')
    assert conv['captures'] == [f1, f2] and conv['lease_id'] == lease and conv['channel'] == 'kakao'
    assert [m['body'] for m in conv['messages']] == ['보일러 수리 언제 오나요?']
    # 기존 대화에 추가 (다른 호실 대화는 거부)
    b = api.post('/intake/batches', {'doc_type': 'conversation', 'unit_id': u302})['id']
    upload(api, b, img('yellow'))
    api.put(f'/intake/batches/{b}', {'conversation_id': conv['id']}, status=400)
    api.put(f'/intake/batches/{b}', {'unit_id': u301, 'conversation_id': conv['id']})
    api.post(f'/intake/batches/{b}/register', {})
    assert len(api.get(f'/conversations/{conv["id"]}')['captures']) == 3

    # 전기 계량기: 계량기 선택 + 검침값 직접 입력 → 검침 기록 + 사진 연결
    gas = api.post('/items/utilities', {'unit_id': u301, 'kind': 'gas'})['id']
    elec = api.post('/items/utilities', {'unit_id': u301, 'kind': 'electric'})['id']
    b = api.post('/intake/batches', {'doc_type': 'meter_electric', 'unit_id': u301})['id']
    mf = upload(api, b, img('gray'))['file_id']
    api.post(f'/intake/batches/{b}/register', {'options': {'reading_value': '1234'}}, status=400)  # 계량기 필요
    api.post(f'/intake/batches/{b}/register', {'options': {'utility_id': gas, 'reading_value': '1234'}}, status=400)  # 종류 불일치
    res = api.post(f'/intake/batches/{b}/register', {'options': {'utility_id': elec, 'reading_value': '01234', 'unit_label': 'kWh'}})
    reading = next(r for r in api.get('/data')['readings'] if r['id'] == res['reading_id'])
    assert reading['value'] == '01234' and reading['utility_id'] == elec
    assert {'type': 'reading', 'id': res['reading_id'], 'role': 'meter_photo'} in next(f for f in api.get(f'/files?unit_id={u301}') if f['id'] == mf)['links']

    # 계약서: 계약에 연결
    b = api.post('/intake/batches', {'doc_type': 'contract', 'unit_id': u301, 'lease_id': lease})['id']
    pdf = api.c.post(f'/api/intake/batches/{b}/files', files={'file': ('계약서.pdf', b'%PDF-1.4 test\n%%EOF', 'application/pdf')}).json()
    api.post(f'/intake/batches/{b}/register', {})
    f = next(f for f in api.get('/files?doc_type=contract'))
    assert f['id'] == pdf['file_id'] and f['kind'] == 'document' and {'type': 'lease', 'id': lease, 'role': 'contract'} in f['links']

    # 은행 입출금: 호실 없이 등록 가능
    b = api.post('/intake/batches', {'doc_type': 'bank'})['id']
    assert api.get(f'/intake/batches/{b}')['status'] == 'needs_info'  # 파일 없음
    bf = upload(api, b, img('orange'))['file_id']
    assert api.get(f'/intake/batches/{b}')['status'] == 'held'
    api.post(f'/intake/batches/{b}/register', {})
    assert [f['id'] for f in api.get('/files?doc_type=bank')] == [bf]

    # 호실 필수 유형은 호실 없이 등록 불가
    b = api.post('/intake/batches', {'doc_type': 'room_photo'})['id']
    upload(api, b, img('pink'))
    api.post(f'/intake/batches/{b}/register', {}, status=400)


def test_split_remove_discard(api):
    p, u301, u302, lease = setup(api)
    b = api.post('/intake/batches', {'doc_type': 'room_photo', 'unit_id': u301, 'options': {'purpose': '퇴실'}})['id']
    ups = [upload(api, b, img(c)) for c in ('red', 'green', 'blue', 'black')]
    items = [i['id'] for i in api.get(f'/intake/batches/{b}')['items']]
    api.post(f'/intake/batches/{b}/split', {'item_ids': items}, status=400)  # 전부는 안 됨
    new = api.post(f'/intake/batches/{b}/split', {'item_ids': items[2:]})['id']
    nb = api.get(f'/intake/batches/{new}')
    assert len(nb['items']) == 2 and nb['unit_id'] == u301 and nb['options'] == {'purpose': '퇴실'} and nb['status'] == 'held'
    assert len(api.get(f'/intake/batches/{b}')['items']) == 2

    # 항목 빼기: 다른 곳에 안 쓰인 파일은 원본까지 삭제
    first = api.get(f'/intake/batches/{b}')['items'][0]
    r = api.c.delete(f'/api/intake/items/{first["id"]}')
    assert r.status_code == 200
    assert len(api.get(f'/intake/batches/{b}')['items']) == 1
    stored = sorted(x.name for x in UPLOAD.iterdir())
    # 버리기: 남은 파일도 정리
    assert api.c.delete(f'/api/intake/batches/{new}').status_code == 200
    api.get(f'/intake/batches/{new}', status=404)
    assert len(sorted(x.name for x in UPLOAD.iterdir())) == len(stored) - 4  # 원본+미리보기 2장분
    # 이미 등록된 파일을 다시 수집했다가 버려도 원본은 보존
    keep = api.get(f'/intake/batches/{b}')['items'][0]['file_id']
    api.post(f'/intake/batches/{b}/register', {})
    b2 = api.post('/intake/batches', {})['id']
    raw_count = len(list(UPLOAD.iterdir()))
    assert upload(api, b2, img('green'))['file_id'] == keep  # ups[1] 과 같은 사진
    api.c.delete(f'/api/intake/batches/{b2}')
    assert len(list(UPLOAD.iterdir())) == raw_count
    assert ups[1]['file_id'] == keep


def test_share_fallback_and_pwa_files(api):
    # 로그인 없이 공유 → 로그인 안내로
    anon = TestClient(app, follow_redirects=False)
    r = anon.post('/share-target', data={'text': 'x'}, files={'files': ('a.jpg', img('red'), 'image/jpeg')})
    assert r.status_code == 303 and r.headers['location'] == '/?error=share_login'
    # 로그인 상태(서비스워커 없음) → 묶음 생성 후 화면으로. 공유 시트는 Origin 이 달라도 허용
    api.c.follow_redirects = False
    r = api.c.post('/share-target', headers={'Origin': 'null'}, data={'title': '카톡', 'text': '내일 퇴실합니다'},
                   files=[('files', ('a.jpg', img('red'), 'image/jpeg')), ('files', ('b.jpg', img('blue'), 'image/jpeg'))])
    api.c.follow_redirects = True
    assert r.status_code == 303 and r.headers['location'].startswith('/?batch=')
    bid = int(r.headers['location'].split('=')[1])
    b = api.get(f'/intake/batches/{bid}')
    assert b['source'] == 'share' and len(b['items']) == 2 and b['shared_text'] == '카톡\n내일 퇴실합니다'
    # 다른 쓰기 요청은 여전히 Origin 검사
    assert api.c.post('/api/intake/batches', headers={'Origin': 'null'}, json={}).status_code == 403

    c = TestClient(app)
    m = c.get('/manifest.webmanifest')
    assert m.status_code == 200 and m.headers['content-type'].startswith('application/manifest+json')
    man = json.loads(m.text)
    assert man['share_target']['action'] == '/share-target' and man['display'] == 'standalone'
    sw = c.get('/sw.js')
    assert sw.status_code == 200 and '__BUILD__' not in sw.text and '/static/js/main.js' in sw.text
    for icon in man['icons']:
        assert c.get(icon['src']).status_code == 200
