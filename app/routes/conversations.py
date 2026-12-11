"""세입자 대화 묶음과 개별 메시지.

직접 입력(문자·카톡·통화 메모)과 캡처 글자 추출(origin='ocr', 근거 이미지 file_id) 결과를 같은 구조로 저장한다.
메시지 원문은 수정하지 않고, 요약은 별도 필드에 보관한다.
"""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select, update

from ..core import add, auth, clean, conn, fail, one, record, rows
from ..db import conversation_messages as msgs
from ..db import conversations, leases, links, now, units
from ..services import ai
from ..services.gemini import AIError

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


def add_message(s, u, conv, v, origin='manual', file_id=None, dup_state='ok'):
    """메시지 1개 추가(본문은 받은 그대로). conv 는 같은 요청 안에서 여러 번 쓸 수 있게 최근 날짜를 갱신해 둔다."""
    m = clean(msgs, 'direction sent_date sent_time time_text sender_name body', v)
    if m.get('direction') not in DIRECTIONS:
        fail('구분(수신·발신·메모)을 확인하세요.')
    if not m.get('body'):
        fail('대화 내용을 입력하세요.')
    last = s.execute(select(func.max(msgs.c.seq)).where(msgs.c.conversation_id == conv['id'])).scalar() or 0
    id = add(s, msgs, dict(m, conversation_id=conv['id'], seq=last + SEQ_GAP, origin=origin, file_id=file_id,
                           dup_state=dup_state, user_id=u['id']))
    if m.get('sent_date') and (not conv['last_message_date'] or m['sent_date'] > conv['last_message_date']):
        s.execute(update(conversations).where(conversations.c.id == conv['id']).values(last_message_date=m['sent_date']))
        conv['last_message_date'] = m['sent_date']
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


@router.post('/api/conversations/{id}/summarize')
def summarize(id: int, s=Depends(conn), u=Depends(auth)):
    """AI 요약(텍스트만 전송). 결과는 'AI 요약'으로 따로 표시되고, 제목이 비어 있을 때만 제목도 채운다."""
    conv = one(s, conversations, id, True)
    ai.ensure_available(s, fail)
    try:
        r = ai.summarize(s, id, u['id'])
    except AIError as e:
        s.commit()  # 실패 기록(사용량)은 남긴다
        fail(str(e), 502)
    record(s, u, 'conversations', id, 'summary', 'AI 요약 생성', conv['unit_id'])
    return r


@router.get('/api/conversations/{id}/renewal-suggest')
def renewal_suggestion(id: int, s=Depends(conn), u=Depends(auth)):
    one(s, conversations, id)
    return {'suggestion': ai.latest_renewal(s, id)}


@router.post('/api/conversations/{id}/renewal-suggest')
def suggest_renewal(id: int, s=Depends(conn), u=Depends(auth)):
    """대화에서 갱신 의사를 AI가 '제안'만 한다. 갱신 기록은 사용자가 확인 후 /api/renewals 로 저장한다."""
    conv = one(s, conversations, id)
    ai.ensure_available(s, fail)
    try:
        r = ai.suggest_renewal(s, id, u['id'])
    except AIError as e:
        s.commit()
        fail(str(e), 502)
    if not r.get('reused'):
        record(s, u, 'conversations', id, 'renewal_suggest', 'AI 갱신 의사 제안(미확정)', conv['unit_id'])
    return {'suggestion': r}


@router.post('/api/conversations/{id}/messages')
def create_message(id: int, v: dict, s=Depends(conn), u=Depends(auth)):
    conv = one(s, conversations, id, True)
    mid = add_message(s, u, conv, v)
    record(s, u, 'conversations', id, 'message', '대화 메시지 추가', conv['unit_id'])
    return {'id': mid}
