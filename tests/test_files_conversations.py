"""v0.6 구조: 첨부파일(해시 중복 재사용·연결), 대화 묶음, 선택지, 스키마 보호."""
import io

import pytest
from PIL import Image
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app import db
from app.config import TODAY
from app.main import app


def jpeg(color='white', shot='2025:01:02 03:04:05'):
    buf = io.BytesIO()
    im = Image.new('RGB', (40, 30), color)
    exif = im.getexif()
    if shot:
        exif[36867] = shot
    im.save(buf, 'JPEG', exif=exif)
    return buf.getvalue()


def room(api):
    p = api.post('/items/properties', {'name': '트라움'})['id']
    u = api.post('/items/units', {'property_id': p, 'number': '301', 'floor': '3'})['id']
    u2 = api.post('/items/units', {'property_id': p, 'number': '302', 'floor': '3'})['id']
    t = api.post('/items/tenants', {'name': '김세입'})['id']
    lease = api.post('/items/leases', {'unit_id': u, 'tenant_id': t, 'status': 'active'})['id']
    return u, u2, lease


def test_files_hash_dedupe_links_and_privacy(api):
    u, u2, lease = room(api)
    util = api.post('/items/utilities', {'unit_id': u, 'kind': 'electric'})['id']
    rd = api.post('/items/readings', {'utility_id': util, 'reading_date': str(TODAY()), 'value': '1000'})['id']
    raw = jpeg()
    r = api.c.post('/api/files', data={'unit_id': u, 'title': '계량기', 'reading_id': rd},
                   files={'file': ('meter.jpg', raw, 'image/jpeg')})
    assert r.status_code == 200, r.text
    fid = r.json()['id']
    assert r.json()['duplicate'] is False

    # 같은 파일을 다시 올리면 새로 저장하지 않고 기존 파일을 재사용
    r = api.c.post('/api/files', data={'unit_id': u, 'title': '다시'}, files={'file': ('m2.jpg', raw, 'image/jpeg')})
    assert r.json() == {'id': fid, 'duplicate': True}

    listed = api.get(f'/files?unit_id={u}')
    assert len(listed) == 1
    f = listed[0]
    assert f['captured_at'] == '2025-01-02T03:04:05' and f['capture_source'] == 'exif'
    assert 'storage_key' not in f and 'sha256' not in f
    assert f['links'] == [{'type': 'reading', 'id': rd, 'role': 'meter_photo'}]
    assert f['width'] == 40 and f['original_name'] == 'meter.jpg'
    assert api.get(f'/files?unit_id={u2}') == []

    assert api.c.get(f'/api/files/{fid}/content?thumb=true').status_code == 200
    assert TestClient(app).get(f'/api/files/{fid}/content').status_code == 401  # 로그인 없이 차단

    # 다른 호실의 검침에는 연결 불가, 사진 칸에 PDF 불가
    r = api.c.post('/api/files', data={'unit_id': u2, 'title': 'x', 'reading_id': rd},
                   files={'file': ('a.jpg', jpeg('red'), 'image/jpeg')})
    assert r.status_code == 400
    r = api.c.post('/api/files', data={'unit_id': u, 'title': 'pdf'}, files={'file': ('a.pdf', b'%PDF-1.4 x\n%%EOF', 'application/pdf')})
    assert r.status_code == 400
    r = api.c.post('/api/files', data={'unit_id': u, 'title': 'pdf', 'kind': 'document'},
                   files={'file': ('a.pdf', b'%PDF-1.4 x\n%%EOF', 'application/pdf')})
    assert r.status_code == 200

    # 정보 수정: 촬영일 직접 입력 / 비우기
    api.put(f'/files/{fid}/metadata', {'captured_at': '2024-05-06T07:08', 'category': '계량기'})
    f = next(x for x in api.get(f'/files?unit_id={u}') if x['id'] == fid)
    assert f['captured_at'].startswith('2024-05-06T07:08') and f['capture_source'] == 'manual'


def test_conversations_manual(api):
    u, u2, lease = room(api)
    today = str(TODAY())
    cid = api.post('/conversations', {
        'lease_id': lease, 'channel': 'kakao', 'topic': '시설 수리', 'title': '보일러 고장',
        'sent_date': today, 'direction': 'in', 'body': '보일러가 안 돼요',
    })['id']
    api.post(f'/conversations/{cid}/messages', {'sent_date': today, 'sent_time': '10:05', 'direction': 'out', 'body': '내일 기사님 보낼게요'})
    api.post(f'/conversations/{cid}/messages', {'direction': 'in', 'body': ''}, status=400)
    api.post(f'/conversations/{cid}/messages', {'direction': 'nope', 'body': 'x'}, status=400)

    conv = api.get(f'/conversations/{cid}')
    assert conv['unit_id'] == u  # 계약에서 호실을 채움
    assert [m['body'] for m in conv['messages']] == ['보일러가 안 돼요', '내일 기사님 보낼게요']
    assert conv['messages'][0]['seq'] < conv['messages'][1]['seq']
    assert str(conv['last_message_date']) == today

    listed = api.get(f'/conversations?unit_id={u}')
    assert listed[0]['message_count'] == 2
    assert api.get(f'/conversations?unit_id={u2}') == []

    # 계약과 호실 불일치 금지, 요약은 직접 입력 표시
    api.put(f'/conversations/{cid}', {'unit_id': u2}, status=400)
    api.put(f'/conversations/{cid}', {'summary': '보일러 수리 일정 조율'})
    assert api.get(f'/conversations/{cid}')['summary_source'] == 'manual'


def test_options_seeded_and_editable(api):
    opts = api.get('/data')['options']
    cats = [o['value'] for o in opts if o['kind'] == 'photo_category']
    assert cats[:3] == ['방 내부', '주방', '화장실']
    assert {'photo_purpose', 'topic'} <= {o['kind'] for o in opts}
    oid = api.post('/items/options', {'kind': 'photo_category', 'value': '베란다', 'position': 5})['id']
    api.put(f'/items/options/{oid}', {'active': False})
    assert next(o for o in api.get('/data')['options'] if o['id'] == oid)['active'] is False
    api.post('/items/options', {'kind': 'photo_category', 'value': '베란다'}, status=409)


def test_init_db_refuses_old_schema_and_reset_clears_it():
    db.init_db()  # 같은 버전이면 반복 실행해도 안전
    db.init_db()
    # v0.5 구조 흉내: files 테이블에 새 컬럼이 없고, 지금은 없는 messages 테이블이 있음
    with db.engine.begin() as c:
        c.execute(text('DROP TABLE intake_items'))
        c.execute(text('DROP TABLE ai_jobs'))
        c.execute(text('DROP TABLE conversation_messages'))
        c.execute(text('DROP TABLE files'))
        c.execute(text('CREATE TABLE files (id INTEGER PRIMARY KEY, storage_key VARCHAR(80))'))
        c.execute(text('CREATE TABLE messages (id INTEGER PRIMARY KEY, unit_id INTEGER REFERENCES units(id))'))
    with pytest.raises(db.SchemaMismatch) as e:
        db.init_db()
    assert 'files' in str(e.value)
    db.reset_db()
    assert db.schema_problems() == []
    assert 'messages' not in inspect(db.engine).get_table_names()
