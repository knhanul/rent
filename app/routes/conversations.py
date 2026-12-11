"""세입자 대화 묶음과 개별 메시지.

0단계: 직접 입력(문자·카톡·통화 메모). 2단계에서 캡처 OCR 결과도 같은 구조로 저장한다.
메시지 원문은 수정하지 않고, 요약은 별도 필드에 보관한다.
"""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select, update

from ..core import add, auth, clean, conn, fail, one, record, rows
from ..db import conversation_messages as msgs
from ..db import conversations, leases, links, now, units

router = APIRouter()

CHANNELS = ['sms', 'kakao', 'call', 'other']
DIRECTIONS = ['in', 'out', 'memo']
CONV_FIELDS = 'unit_id lease_id channel topic title counterpart summary'
SEQ_GAP = 1000  # 나중에 사이에 끼워 넣을 수 있도록 간격을 둔다


def check_conversation(s, x):
    if x.get('channel') not in CHANNELS:
        fail('채널을 확인하세요.')
    if x.get('unit_id'):
        one(s, units, x['unit_id'])
    if x.get('lease_id'):
        lease = one(s, leases, x['lease_id'])
        if x.get('unit_id') and lease['unit_id'] != x['unit_id']:
            fail('계약과 호실이 일치하지 않습니다.')
        if not x.get('unit_id'):
            x['unit_id'] = lease['unit_id']


def add_message(s, u, conv, v):
    m = clean(msgs, 'direction sent_date sent_time time_text sender_name body', v)
    if m.get('direction') not in DIRECTIONS:
        fail('구분(수신·발신·메모)을 확인하세요.')
    if not m.get('body'):
        fail('대화 내용을 입력하세요.')
    last = s.execute(select(func.max(msgs.c.seq)).where(msgs.c.conversation_id == conv['id'])).scalar() or 0
    id = add(s, msgs, dict(m, conversation_id=conv['id'], seq=last + SEQ_GAP, origin='manual', user_id=u['id']))
    if m.get('sent_date') and (not conv['last_message_date'] or m['sent_date'] > conv['last_message_date']):
        s.execute(update(conversations).where(conversations.c.id == conv['id']).values(last_message_date=m['sent_date']))
    return id


def summary_rows(s, unit_id=None):
    count = (
        select(msgs.c.conversation_id, func.count().label('message_count'))
        .group_by(msgs.c.conversation_id)
        .subquery()
    )
    q = (
        select(conversations, func.coalesce(count.c.message_count, 0).label('message_count'))
        .outerjoin(count, count.c.conversation_id == conversations.c.id)
        .order_by(conversations.c.last_message_date.desc().nulls_last(), conversations.c.id.desc())
    )
    if unit_id:
        q = q.where(conversations.c.unit_id == unit_id)
    return rows(s, q)


@router.get('/api/conversations')
def list_conversations(unit_id: int | None = None, s=Depends(conn), u=Depends(auth)):
    return summary_rows(s, unit_id)


@router.get('/api/conversations/{id}')
def get_conversation(id: int, s=Depends(conn), u=Depends(auth)):
    conv = one(s, conversations, id)
    conv['messages'] = rows(
        s, select(msgs).where(msgs.c.conversation_id == id).order_by(msgs.c.seq, msgs.c.id)
    )
    # 대화에 연결된 원본 캡처 이미지 (등록 순서)
    conv['captures'] = [
        r['a_id']
        for r in rows(
            s,
            select(links.c.a_id)
            .where(links.c.a_type == 'file', links.c.b_type == 'conversation', links.c.b_id == id)
            .order_by(links.c.id),
        )
    ]
    return conv


@router.post('/api/conversations')
def create_conversation(v: dict, s=Depends(conn), u=Depends(auth)):
    x = clean(conversations, CONV_FIELDS, v)
    x.setdefault('channel', 'sms')
    check_conversation(s, x)
    if x.get('summary'):
        x['summary_source'] = 'manual'
    id = add(s, conversations, dict(x, user_id=u['id']))
    conv = one(s, conversations, id)
    if v.get('body'):
        add_message(s, u, conv, v)
    record(s, u, 'conversations', id, 'create', '대화 등록: ' + (x.get('title') or x.get('topic') or ''), conv['unit_id'])
    return {'id': id}


@router.put('/api/conversations/{id}')
def edit_conversation(id: int, v: dict, s=Depends(conn), u=Depends(auth)):
    old = one(s, conversations, id, True)
    x = clean(conversations, CONV_FIELDS, v)
    merged = {**old, **x}
    check_conversation(s, merged)
    if 'unit_id' in x and x['unit_id'] != old['unit_id'] and s.execute(
        select(msgs.c.id).where(msgs.c.conversation_id == id, msgs.c.origin == 'ocr')
    ).first():
        fail('캡처로 등록된 대화의 호실은 바꿀 수 없습니다.')
    if 'summary' in x and x['summary'] != old['summary']:
        x['summary_source'] = 'manual' if x['summary'] else ''
    s.execute(update(conversations).where(conversations.c.id == id).values(**x, updated_at=now()))
    record(s, u, 'conversations', id, 'update', '대화 정보 수정', merged['unit_id'],
           {'before': {k: old.get(k) for k in x}, 'after': x})
    return {'ok': True}


@router.post('/api/conversations/{id}/messages')
def create_message(id: int, v: dict, s=Depends(conn), u=Depends(auth)):
    conv = one(s, conversations, id, True)
    mid = add_message(s, u, conv, v)
    record(s, u, 'conversations', id, 'message', '대화 메시지 추가', conv['unit_id'])
    return {'id': mid}
