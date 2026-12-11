"""업무 연결(다대다). 한 원본 파일을 여러 업무에 연결할 때 파일을 복제하지 않는다."""
from sqlalchemy import and_, or_, select

from ..core import add, fail, one
from ..db import (
    conversations,
    files,
    leases,
    links,
    readings,
    renewals,
    settlements,
    tasks,
    transactions,
    utility_bills,
)

TYPES = {
    'file': files,
    'conversation': conversations,
    'renewal': renewals,
    'task': tasks,
    'settlement': settlements,
    'reading': readings,
    'bill': utility_bills,
    'transaction': transactions,
    'lease': leases,
}


def link(s, user_id, a_type, a_id, b_type, b_id, role=''):
    """연결을 추가한다. 이미 있으면 그대로 둔다(반복 실행 안전). 양쪽 기록이 실제로 있어야 한다."""
    for t, i in ((a_type, a_id), (b_type, b_id)):
        if t not in TYPES:
            fail('연결할 수 없는 항목입니다.')
        one(s, TYPES[t], i)
    exists = s.execute(
        select(links.c.id).where(
            links.c.a_type == a_type, links.c.a_id == a_id, links.c.b_type == b_type, links.c.b_id == b_id
        )
    ).first()
    if exists:
        return exists[0]
    return add(s, links, dict(a_type=a_type, a_id=a_id, b_type=b_type, b_id=b_id, role=role, user_id=user_id))


def linked(s, type_, id):
    """한 기록에 연결된 상대 목록 [(type, id, role)]. 방향과 관계없이 찾는다."""
    q = select(links).where(
        or_(and_(links.c.a_type == type_, links.c.a_id == id), and_(links.c.b_type == type_, links.c.b_id == id))
    )
    out = []
    for r in s.execute(q).mappings():
        if r['a_type'] == type_ and r['a_id'] == id:
            out.append((r['b_type'], r['b_id'], r['role']))
        else:
            out.append((r['a_type'], r['a_id'], r['role']))
    return out
