"""업무 연결(대화·사진·첨부 ↔ 갱신·수리·정산)과 호실 통합 업무 이력.

- 연결은 파일·대화를 복제하지 않고 links 에 추가만 한다. 사용자가 직접 만든 연결(role='manual')만 해제할 수 있고,
  등록할 때 생긴 근거 연결(캡처·계량기 사진 등)은 해제하지 않는다.
- 통합 업무 이력은 여러 장부에서 날짜가 있는 업무 기록을 모아 보여 줄 뿐, 새로 저장하지 않는다.
  시스템 변경 이력(audit)은 따로 본다.
"""
from datetime import date, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import and_, delete, func, or_, select

from ..core import auth, conn, fail, one, record, rows
from ..db import (
    allocations,
    charges,
    conversation_messages,
    conversations,
    files,
    leases,
    links,
    readings,
    renewal_events,
    renewals,
    settlements,
    tasks,
    tenants,
    transactions,
    units,
    utilities,
    utility_bills,
)
from ..services import links as linksvc

router = APIRouter()

EVIDENCE = ('file', 'conversation')  # 직접 연결은 한쪽이 사진·문서 또는 대화여야 한다(근거 자료 ↔ 업무 기록)
KIND_LABEL = {'electric': '전기', 'gas': '가스', 'water': '수도', 'other': '기타'}
INTENT_LABEL = {'unknown': '미확인', 'thinking': '고민 중', 'renew': '갱신 희망', 'negotiating': '조건 협의 중',
                'leave': '퇴실 희망', 'renewed': '갱신 완료'}
STAGE_LABEL = {'open': '미처리', 'negotiating': '협의 중', 'agreed': '조건 합의', 'leave_planned': '퇴실 예정', 'closed': '완료'}
TASK_STATUS = {'open': '미처리', 'doing': '진행 중', 'done': '완료'}
READING_KIND = {'regular': '', 'move_in': '입주 검침', 'move_out': '퇴실 검침', 'replaced': '계량기 교체', 'reset': '계량기 초기화'}


def unit_of(s, type_, rec):
    """기록이 속한 호실(없으면 None)."""
    if type_ in ('file', 'conversation', 'task', 'lease'):
        return rec.get('unit_id')
    if type_ in ('renewal', 'settlement'):
        return one(s, leases, rec['lease_id'])['unit_id']
    if type_ in ('reading', 'bill'):
        return one(s, utilities, rec['utility_id'])['unit_id']
    return None


def describe(s, type_, rec):
    """연결 목록에 보일 제목·날짜."""
    if type_ == 'file':
        return rec['title'] or rec['original_name'] or '파일', (rec['captured_at'] or '')[:10] or str(rec['created_at'])[:10]
    if type_ == 'conversation':
        return rec['title'] or rec['topic'] or '대화', str(rec['last_message_date'] or '')
    if type_ == 'renewal':
        return '계약 갱신 · ' + INTENT_LABEL.get(rec['intent'], rec['intent']), str(rec['contact_date'] or '')
    if type_ == 'task':
        return rec['title'], str(rec['due_date'] or '')
    if type_ == 'settlement':
        return '퇴실 정산', str(rec['move_date'])
    if type_ == 'reading':
        return f"검침 {rec['value']}", str(rec['reading_date'])
    if type_ == 'bill':
        return '공과금 고지서', str(rec['period_end'] or rec['due_date'] or '')
    if type_ == 'transaction':
        return f"{'입금' if rec['direction'] == 'in' else '출금'} {rec['amount']:,}원", str(rec['date'])
    if type_ == 'lease':
        return '계약서', str(rec['start_date'] or '')
    return type_, ''


@router.get('/api/links')
def list_links(type: str, id: int, s=Depends(conn), u=Depends(auth)):
    if type not in linksvc.TYPES:
        fail('알 수 없는 종류입니다.')
    one(s, linksvc.TYPES[type], id)
    q = select(links).where(or_(and_(links.c.a_type == type, links.c.a_id == id), and_(links.c.b_type == type, links.c.b_id == id)))
    out = []
    for r in s.execute(q.order_by(links.c.id)).mappings():
        t, i = (r['b_type'], r['b_id']) if (r['a_type'], r['a_id']) == (type, id) else (r['a_type'], r['a_id'])
        rec = s.execute(select(linksvc.TYPES[t]).where(linksvc.TYPES[t].c.id == i)).mappings().first()
        if not rec:
            continue
        title, when = describe(s, t, rec)
        out.append(dict(link_id=r['id'], type=t, id=i, role=r['role'], title=title, date=when,
                        mime=rec.get('mime') if t == 'file' else None, removable=r['role'] == 'manual'))
    return out


@router.post('/api/links')
def create_link(v: dict, s=Depends(conn), u=Depends(auth)):
    """사용자가 고른 기록끼리 연결한다(같은 호실끼리만). 이미 있으면 그대로."""
    a_type, b_type = v.get('a_type'), v.get('b_type')
    if a_type not in linksvc.TYPES or b_type not in linksvc.TYPES or a_type == b_type \
            or not (a_type in EVIDENCE or b_type in EVIDENCE):
        fail('연결할 수 없는 항목입니다.')
    try:
        a_id, b_id = int(v.get('a_id')), int(v.get('b_id'))
    except (TypeError, ValueError):
        fail('연결할 기록을 고르세요.')
    a = one(s, linksvc.TYPES[a_type], a_id)
    b = one(s, linksvc.TYPES[b_type], b_id)
    ua, ub = unit_of(s, a_type, a), unit_of(s, b_type, b)
    if ua and ub and ua != ub:
        fail('다른 호실의 기록은 연결할 수 없습니다.')
    # 방향과 관계없이 같은 연결이 이미 있으면 새로 만들지 않는다
    rev = s.execute(select(links.c.id).where(links.c.a_type == b_type, links.c.a_id == b_id,
                                              links.c.b_type == a_type, links.c.b_id == a_id)).first()
    if rev:
        return {'id': rev[0]}
    id = linksvc.link(s, u['id'], a_type, a_id, b_type, b_id, 'manual')
    record(s, u, 'links', id, 'create', '업무 연결 추가', ua or ub, dict(a_type=a_type, a_id=a_id, b_type=b_type, b_id=b_id))
    return {'id': id}


@router.delete('/api/links/{id}')
def remove_link(id: int, s=Depends(conn), u=Depends(auth)):
    r = one(s, links, id, True)
    if r['role'] != 'manual':
        fail('등록할 때 생긴 근거 연결은 해제할 수 없습니다.')
    unit = None
    for t, i in ((r['a_type'], r['a_id']), (r['b_type'], r['b_id'])):
        rec = s.execute(select(linksvc.TYPES[t]).where(linksvc.TYPES[t].c.id == i)).mappings().first()
        unit = unit or (rec and unit_of(s, t, rec))
    s.execute(delete(links).where(links.c.id == id))
    record(s, u, 'links', id, 'delete', '업무 연결 해제', unit, {k: r[k] for k in ('a_type', 'a_id', 'b_type', 'b_id')})
    return {'ok': True}


# ── 호실 통합 업무 이력 ─────────────────────────────────────────
def _d(v):
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return str(v)[:10] or None


def timeline(s, unit_id):
    ls = rows(s, select(leases).where(leases.c.unit_id == unit_id).order_by(leases.c.start_date))
    names = {t['id']: t['name'] for t in rows(s, select(tenants).where(tenants.c.id.in_([x['tenant_id'] for x in ls] or [0])))}
    lease_ids = [x['id'] for x in ls]

    def lease_at(day):
        """계약이 지정되지 않은 기록은 날짜가 계약 기간 안에 드는 계약으로 본다(필터용)."""
        if not day:
            return None
        for x in reversed(ls):
            if (not x['start_date'] or str(x['start_date']) <= day) and (not x['end_date'] or day <= str(x['end_date'])):
                return x['id']
        return None

    out = []

    def item(kind, day, title, sub='', lease_id=None, ref=None):
        out.append(dict(kind=kind, date=day, title=title, sub=sub, lease_id=lease_id or lease_at(day), ref=ref))

    for x in ls:
        who = names.get(x['tenant_id'], '')
        if x['start_date']:
            item('lease', _d(x['start_date']), f'계약 시작 · {who}', f"보증금 {x['deposit'] or 0:,}원", x['id'], ['leases', x['id']])
        if x['end_date'] and x['status'] == 'ended':
            item('lease', _d(x['end_date']), f'계약 종료 · {who}', '', x['id'], ['leases', x['id']])
    if lease_ids:
        rn = {r['id']: r for r in rows(s, select(renewals).where(renewals.c.lease_id.in_(lease_ids)))}
        for e in rows(s, select(renewal_events).where(renewal_events.c.renewal_id.in_(list(rn) or [0]))):
            lid = rn[e['renewal_id']]['lease_id']
            item('renewal', _d(e['event_date']), '갱신 · ' + INTENT_LABEL.get(e['intent'], e['intent']),
                 ' · '.join(x for x in [STAGE_LABEL.get(e['stage'], e['stage']), e['note']] if x), lid, ['renewal', e['renewal_id']])
        for x in rows(s, select(settlements).where(settlements.c.lease_id.in_(lease_ids))):
            item('settlement', _d(x['move_date']), '퇴실 정산' + (' (확정)' if x['status'] == 'final' else ' (초안)'),
                 f"반환 {x['refund']:,}원", x['lease_id'], ['settlement', x['id']])
        q = (select(transactions.c.id, transactions.c.date, transactions.c.payer, allocations.c.amount, charges.c.month, charges.c.lease_id)
             .join(allocations, allocations.c.transaction_id == transactions.c.id).join(charges, charges.c.id == allocations.c.charge_id)
             .where(charges.c.lease_id.in_(lease_ids)))
        for x in rows(s, q):
            item('payment', _d(x['date']), f"월세 입금 {x['amount']:,}원", f"{x['month']}분 · {x['payer']}", x['lease_id'], ['transaction', x['id']])
    convs = rows(s, select(conversations).where(conversations.c.unit_id == unit_id))
    counts = dict(s.execute(select(conversation_messages.c.conversation_id, func.count()).where(
        conversation_messages.c.conversation_id.in_([c['id'] for c in convs] or [0])).group_by(conversation_messages.c.conversation_id)).all())
    for c in convs:
        item('conversation', _d(c['last_message_date']) or _d(c['created_at']), c['title'] or c['topic'] or '대화',
             ' · '.join(x for x in [c['topic'], f"메시지 {counts.get(c['id'], 0)}개", c['summary'][:80] if c['summary'] else ''] if x),
             c['lease_id'], ['conversation', c['id']])
    for t in rows(s, select(tasks).where(tasks.c.unit_id == unit_id)):
        item('task', _d(t['due_date']) or _d(t['created_at']), t['title'],
             ' · '.join(x for x in [t['kind'], TASK_STATUS.get(t['status'], t['status']), f"비용 {t['cost']:,}원" if t['cost'] else ''] if x),
             None, ['task', t['id']])
    us = {x['id']: x for x in rows(s, select(utilities).where(utilities.c.unit_id == unit_id))}
    if us:
        for r in rows(s, select(readings).where(readings.c.utility_id.in_(list(us)))):
            kind = KIND_LABEL.get(us[r['utility_id']]['kind'], '')
            item('utility', _d(r['reading_date']), f"{kind} 검침 {r['value']}{(' ' + r['unit_label']) if r['unit_label'] else ''}",
                 READING_KIND.get(r['kind'], ''), r['lease_id'], ['reading', r['id']])
        for b in rows(s, select(utility_bills).where(utility_bills.c.utility_id.in_(list(us)))):
            kind = KIND_LABEL.get(us[b['utility_id']]['kind'], '')
            item('utility', _d(b['period_end']) or _d(b['due_date']) or _d(b['created_at']),
                 f"{kind} 고지서 {(b['amount'] or 0):,}원", '납부 ' + _d(b['paid_on']) if b['paid_on'] else '미납', None, ['bill', b['id']])
    # 사진·문서는 날짜·목적별로 묶는다(한 번에 수십 장이 이력을 덮지 않도록)
    groups = {}
    for f in rows(s, select(files).where(files.c.unit_id == unit_id, or_(files.c.doc_type.is_(None), files.c.doc_type != 'conversation'))):
        day = (f['captured_at'] or '')[:10] or _d(f['created_at'])
        key = (day, f['purpose'] or f['category'] or ('사진' if f['kind'] == 'photo' else '문서'), f['lease_id'])
        groups.setdefault(key, []).append(f['id'])
    for (day, what, lid), ids in groups.items():
        item('file', day, f'{what} {len(ids)}개', '', lid, ['files', ids[0]])
    out.sort(key=lambda x: (x['date'] or '', x['kind']), reverse=True)
    return out


@router.get('/api/units/{id}/timeline')
def unit_timeline(id: int, s=Depends(conn), u=Depends(auth)):
    one(s, units, id)
    return timeline(s, id)
