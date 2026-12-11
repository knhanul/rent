"""UI 점검용 서버: 임시 SQLite DB + 예제 데이터 + 로그인 세션을 만들고 uvicorn을 띄운다.

사용: python tests/ui/serve.py <작업폴더> [포트]   (UI_DATABASE_URL 이 있으면 그 DB를 초기화해 사용)
  <작업폴더>/token 에 세션 쿠키 값을 쓴다. 운영 DB와 무관(SQLite 임시 파일).
"""
import os
import sys
from datetime import date, timedelta
from pathlib import Path

work = Path(sys.argv[1]).resolve()
port = int(sys.argv[2]) if len(sys.argv) > 2 else 8765
work.mkdir(parents=True, exist_ok=True)
SUB = '01a0dff1-0842-7fa3-a626-459e980ce819'
os.environ.update(
    # 복구 리허설(tools/restore_rehearsal.sh)은 UI_DATABASE_URL 로 PostgreSQL 연습용 DB를 쓴다
    DATABASE_URL=os.environ.get('UI_DATABASE_URL') or 'sqlite:///' + str(work / 'ui.db'),
    ALLOW_SQLITE_TEST='1',
    COOKIE_SECURE='false',
    PUBLIC_ORIGIN=f'http://127.0.0.1:{port}',
    UPLOAD_DIR=str(work / 'files'),
    RENT_ALLOWED_NUNI_SUBS=SUB,
)
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import io  # noqa: E402
import secrets  # noqa: E402

import uvicorn  # noqa: E402
from PIL import Image  # noqa: E402

from app import db  # noqa: E402
from app.core import add, digest  # noqa: E402
from app.services import storage  # noqa: E402

db.reset_db()
today = date.today()
with db.Session.begin() as s:
    uid = add(s, db.users, dict(username='nuni:' + SUB, display_name='관리자', password_hash='!'))
    token = secrets.token_urlsafe(32)
    add(s, db.sessions, dict(user_id=uid, token_hash=digest(token), expires_at=db.now() + timedelta(days=1)))
    p = add(s, db.properties, dict(name='트라움', address='', note=''))
    rooms = {}
    for n in ['201', '202', '203', '301', '302', '303']:
        rooms[n] = add(s, db.units, dict(property_id=p, number=n, floor=n[0], note=''))
    t = add(s, db.tenants, dict(name='김세입', phone='010-0000-0000', note=''))
    lease = add(s, db.leases, dict(unit_id=rooms['301'], tenant_id=t, start_date=today - timedelta(days=300),
                                   end_date=today + timedelta(days=60), deposit=5000000, rent=450000, fee=50000,
                                   due_day=10, status='active', note=''))
    util = add(s, db.utilities, dict(unit_id=rooms['301'], kind='electric', customer_no='1234', meter_no='M-1'))
    add(s, db.readings, dict(utility_id=util, reading_date=today, value='01234', unit_label='kWh'))
    buf = io.BytesIO()
    Image.new('RGB', (300, 200), (90, 140, 160)).save(buf, 'JPEG')
    storage.store(s, buf.getvalue(), user_id=uid, unit_id=rooms['301'], lease_id=lease, title='방 내부', category='방 내부', purpose='입주 시')
    buf = io.BytesIO()
    Image.new('RGB', (300, 200), (150, 120, 90)).save(buf, 'JPEG')
    storage.store(s, buf.getvalue(), user_id=uid, unit_id=rooms['301'], lease_id=lease, title='방 내부 퇴실', category='방 내부', purpose='퇴실 시')
    conv = add(s, db.conversations, dict(unit_id=rooms['301'], lease_id=lease, channel='kakao', topic='시설 수리',
                                         title='보일러 고장', user_id=uid, last_message_date=today))
    for i, (d, body) in enumerate([('in', '보일러가 안 켜져요'), ('out', '내일 오전에 기사님 방문합니다'), ('memo', '통화로 시간 확정')]):
        add(s, db.conversation_messages, dict(conversation_id=conv, seq=(i + 1) * 1000, direction=d, sent_date=today,
                                              sent_time=f'10:0{i}', body=body, user_id=uid))
    conv2 = add(s, db.conversations, dict(unit_id=rooms['301'], lease_id=lease, channel='kakao', topic='계약 갱신',
                                          title='재계약 문의', user_id=uid, last_message_date=today))
    for i, (d, body) in enumerate([('out', '계약 만기가 다가와서 연락드려요'), ('in', '네 재계약 할게요. 조건은 그대로면 좋겠어요')]):
        add(s, db.conversation_messages, dict(conversation_id=conv2, seq=(i + 1) * 1000, direction=d, sent_date=today,
                                              sent_time=f'11:0{i}', body=body, user_id=uid))
    add(s, db.tasks, dict(unit_id=rooms['301'], title='욕실 배수구 수리', kind='수리', status='open', due_date=today))
# 업로드 점검용 사진 3장 (서로 다른 색 → 서로 다른 파일)
for i, rgb in enumerate([(200, 80, 80), (80, 200, 80), (80, 80, 200), (200, 200, 80), (80, 200, 200)], 1):
    Image.new('RGB', (240, 320), rgb).save(work / f'upload{i}.jpg', 'JPEG')
(work / 'token').write_text(token)

# Gemini 대신 정해진 응답(실제 외부 호출 없음). 작업 처리기 스레드는 실제로 돈다.
import json  # noqa: E402

from app.services import gemini  # noqa: E402

os.environ['GEMINI_API_KEY'] = 'ui-fake-key'
os.environ['GEMINI_MODEL'] = 'gemini-ui-fake'
_n = {'img': 0}


def fake_post(url, body, headers, timeout):
    req = json.loads(body)
    parts = req['contents'][0]['parts']
    if '거래내역' in parts[0]['text']:  # 같은 거래가 두 번(캡처 조각 겹침) → 하나는 '앞 캡처와 겹침'
        t1 = {'date_text': '2026.12.05', 'time': '14:03', 'direction': 'in', 'amount': 500000, 'balance': 1500000,
              'counterpart': '김세입', 'truncated': False}
        out = {'bank': '국민은행', 'transactions': [t1, dict(t1), {'date_text': '2026.12.06', 'time': '09:10', 'direction': 'out',
                                                                    'amount': 33000, 'balance': 1467000, 'counterpart': '관리비 이체',
                                                                    'truncated': False}]}
    elif '임대차 계약서' in parts[0]['text']:
        out = {'tenant_name': '김세입', 'unit_no': '301호', 'deposit': 5000000, 'rent': 480000, 'fee': 50000,
               'start_date': None, 'end_date': None, 'due_day': 10, 'special_terms': '반려동물 금지'}
    elif '영수증' in parts[0]['text']:
        out = {'vendor': '동네설비', 'date': '2026-12-01', 'amount': 85000, 'items': '배수구 뚫음', 'payment_method': '이체'}
    elif '계약 갱신(재계약)' in parts[0]['text']:
        out = {'intent': 'renew', 'evidence': ['네 재계약 할게요.'], 'proposed_deposit': None, 'proposed_rent': None,
               'proposed_fee': None, 'move_out_date': None, 'note': '세입자가 재계약 의사를 밝힘'}
    elif '계량기' in parts[0]['text']:  # 직전(01234)보다 작은 값 → 저장 시 경고 확인
        out = {'value': '01200', 'unit_label': 'kWh', 'meter_no': 'M-1', 'note': ''}
    elif '고지서' in parts[0]['text']:
        out = {'provider': '한국전력공사', 'customer_no': '1234', 'period_start': '2026-11-01', 'period_end': '2026-11-30',
               'amount': 45230, 'due_date': '2026-12-20', 'usage': '120', 'usage_unit': 'kWh', 'billed_to': '', 'note': ''}
    elif any('inline_data' in x for x in parts):
        _n['img'] += 1
        # 1번: 앞부분 + 짧은 '네'(시각 없음) / 2번: '네'부터 시작 → 코드가 겹침을 확신하지 못해 '중복 의심'
        if _n['img'] % 2:
            msgs = [
                dict(side='left', text='302호인데요 보일러가 안 켜져요', sender_name='김세입', time_text='오후 3:01', date_text='2026년 12월 3일 수요일'),
                dict(side='right', text='내일 오전에 기사님 보낼게요', time_text='오후 3:05', date_text='2026년 12월 3일 수요일'),
                dict(side='left', text='네', date_text='2026년 12월 3일 수요일'),
            ]
        else:
            msgs = [dict(side='left', text='네', date_text='2026년 12월 3일 수요일'),
                    dict(side='left', text='감사합니다', time_text='오후 3:06', date_text='2026년 12월 3일 수요일')]
        out = {'chat_title': '김세입', 'room_mentions': ['302호'] if _n['img'] % 2 else [], 'messages': msgs}
    elif '연결 확인' in parts[0]['text']:
        out = 'OK'
    else:
        out = {'title': '보일러 수리 요청', 'summary': '세입자가 보일러 고장을 알렸고 관리자가 다음 날 오전 기사 방문을 안내함.'}
    text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
    return 200, json.dumps({'candidates': [{'content': {'parts': [{'text': text}]}}],
                            'usageMetadata': {'promptTokenCount': 1200, 'candidatesTokenCount': 300}})


gemini._post = fake_post
print('ready', flush=True)
uvicorn.run('app.main:app', host='127.0.0.1', port=port, log_level='warning')
