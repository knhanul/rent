"""기본 장부: 건물·호실·세입자·계약·청구·입출금·공과금·검침·시설 업무, 갱신, 수납 배분, 퇴실 정산."""
import calendar
from datetime import date

from fastapi import APIRouter, Depends
from sqlalchemy import delete, func, select, update

from ..config import TODAY
from ..core import add, auth, clean, conn, fail, one, record, rows
from ..db import (
    allocations,
    charges,
    conversations,
    leases,
    now,
    options,
    properties,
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
from ..services import banktx, meters
from ..services.links import link

router = APIRouter()

# 화면에서 수정 가능한 필드만 받는다. 이력성 테이블은 추가만 한다.
FIELDS = {
    'properties': (properties, 'name address note'),
    'units': (units, 'property_id number floor note'),
    'tenants': (tenants, 'name phone note'),
    'leases': (leases, 'unit_id tenant_id start_date end_date deposit rent fee agreed_total due_day status note'),
    'charges': (charges, 'lease_id month due_date amount note'),
    'transactions': (transactions, 'date time direction amount payer category account balance note'),
    'utilities': (utilities, 'unit_id kind customer_no meter_no provider payer_name started_on ended_on note'),
    'readings': (readings, 'utility_id lease_id reading_date value unit_label kind note'),
    'utility_bills': (utility_bills, 'utility_id period_start period_end amount due_date paid_on transaction_id note'),
    'tasks': (tasks, 'unit_id title kind status due_date cost assigned_to note'),
    'options': (options, 'kind value position active'),
}
ENUM = {
    'leases': {'status': ['active', 'ended', 'planned']},
    'transactions': {'direction': ['in', 'out']},
    'utilities': {'kind': ['electric', 'gas', 'water', 'other']},
    'readings': {'kind': ['regular', 'move_in', 'move_out', 'replaced', 'reset']},
    'tasks': {'status': ['open', 'doing', 'done']},
    'options': {'kind': ['photo_category', 'photo_purpose', 'topic']},
}
REQUIRED = {
    'properties': ['name'],
    'units': ['property_id', 'number'],
    'tenants': ['name'],
    'leases': ['unit_id', 'tenant_id', 'status'],
    'charges': ['lease_id', 'month', 'amount'],
    'transactions': ['date', 'direction', 'amount'],
    'utilities': ['unit_id', 'kind'],
    'readings': ['utility_id', 'reading_date', 'value'],
    'utility_bills': ['utility_id'],
    'tasks': ['unit_id', 'title', 'kind', 'status'],
    'options': ['kind', 'value'],
}
# 이미 만들어진 기록의 연결 정보는 바꿀 수 없다.
LOCKED_LINKS = ('property_id', 'unit_id', 'tenant_id', 'lease_id', 'utility_id', 'month')
LOCKED_TABLES = ('units', 'leases', 'charges', 'readings', 'utility_bills')
# readings.kind 의 기본값을 화면에서 비워 보내도 되도록
DEFAULTS = {'readings': {'kind': 'regular'}}


def unit_for(s, name, v):
    if name == 'units':
        return v.get('id')
    if 'unit_id' in v:
        return v['unit_id']
    if v.get('lease_id'):
        return one(s, leases, v['lease_id'])['unit_id']
    if v.get('utility_id'):
        return one(s, utilities, v['utility_id'])['unit_id']
    return None


def validate(s, name, v, id=None):
    for k in REQUIRED.get(name, []):
        if v.get(k) is None or v.get(k) == '':
            fail(k + ' 값이 필요합니다.')
    for k, opts in ENUM.get(name, {}).items():
        if v.get(k) not in opts:
            fail(k + ' 값이 올바르지 않습니다.')
    if name == 'leases':
        if v.get('start_date') and v.get('end_date') and v['start_date'] > v['end_date']:
            fail('만기일은 시작일 이후여야 합니다.')
        if v.get('due_day') is not None and not 1 <= v['due_day'] <= 31:
            fail('납부일은 1~31일입니다.')
        if v.get('status') == 'active':
            one(s, units, v['unit_id'], True)
            q = select(leases.c.id).where(leases.c.unit_id == v['unit_id'], leases.c.status == 'active')
            if id:
                q = q.where(leases.c.id != id)
            if s.execute(q).first():
                fail('호실에 이미 활성 계약이 있습니다.', 409)
    if name == 'charges':
        try:
            date.fromisoformat(v['month'] + '-01')
        except (ValueError, TypeError):
            fail('청구월은 YYYY-MM 형식입니다.')
        paid = (
            s.execute(select(func.coalesce(func.sum(allocations.c.amount), 0)).where(allocations.c.charge_id == id)).scalar_one()
            if id
            else 0
        )
        if v['amount'] < paid:
            fail('이미 수납된 금액보다 작게 수정할 수 없습니다.')
    if name == 'transactions':
        if v['amount'] <= 0:
            fail('거래금액은 양수로 입력하세요.')
        if id and s.execute(select(allocations.c.id).where(allocations.c.transaction_id == id)).first():
            fail('배분된 거래는 수정할 수 없습니다.')
    if name == 'readings' and v.get('lease_id'):
        if one(s, leases, v['lease_id'])['unit_id'] != one(s, utilities, v['utility_id'])['unit_id']:
            fail('계약과 계량기의 호실이 일치하지 않습니다.')
    if name == 'utilities' and v.get('started_on') and v.get('ended_on') and v['started_on'] > v['ended_on']:
        fail('사용 종료일은 시작일 이후여야 합니다.')
    if name == 'utility_bills' and v.get('period_start') and v.get('period_end') and v['period_start'] > v['period_end']:
        fail('청구 기간을 확인하세요.')


def save_entity(s, u, name, v, id=None):
    if name not in FIELDS:
        fail('지원하지 않는 항목입니다.', 404)
    t, allowed = FIELDS[name]
    patch = clean(t, allowed, v)
    if not id:
        for key, default in DEFAULTS.get(name, {}).items():
            if not patch.get(key):
                patch[key] = default
    old = one(s, t, id, True) if id else {}
    merged = {**old, **patch}
    if id and name in LOCKED_TABLES:
        for key in LOCKED_LINKS:
            if key in patch and patch[key] != old.get(key):
                fail('기존 기록의 연결 정보는 변경할 수 없습니다.')
    validate(s, name, merged, id)
    if name == 'readings':  # 직전 검침보다 작음 등 → 사용자 확인 후 저장
        meters.require_confirmed(meters.check(s, merged['utility_id'], merged['value'], merged['reading_date'], merged.get('kind'),
                                              merged.get('lease_id'), exclude_id=id), v)
    if name == 'transactions' and not id:  # 같은 거래가 이미 있으면 확인 후에만 저장
        state, old_tx = banktx.existing_match(s, merged)
        if state and not v.get('confirm_warnings'):
            fail(('이미 등록된 거래와 같습니다: ' if state == 'duplicate' else '비슷한 거래가 이미 있습니다: ') + banktx.describe(old_tx), 428)
    if id:
        s.execute(update(t).where(t.c.id == id).values(**patch, updated_at=now()))
    else:
        id = add(s, t, patch)
    merged['id'] = id
    record(
        s,
        u,
        name,
        id,
        'update' if old else 'create',
        ('수정' if old else '등록') + ' · ' + name,
        unit_for(s, name, merged),
        {'before': {k: old.get(k) for k in patch} if old else {}, 'after': patch},
    )
    return {'id': id}


@router.post('/api/items/{name}')
def create(name: str, v: dict, s=Depends(conn), u=Depends(auth)):
    return save_entity(s, u, name, v)


@router.put('/api/items/{name}/{id}')
def edit(name: str, id: int, v: dict, s=Depends(conn), u=Depends(auth)):
    return save_entity(s, u, name, v, id)


# ── 계약 갱신 ─────────────────────────────────────────────────
# 6개 상태: 미확인·고민 중·갱신 희망·조건 협의 중·퇴실 희망·갱신 완료(갱신 완료는 갱신 계약 확정 때 기록)
INTENTS = ['unknown', 'thinking', 'renew', 'negotiating', 'leave', 'renewed']
STAGES = ['open', 'negotiating', 'agreed', 'leave_planned', 'closed']
RENEWAL_FIELDS = 'lease_id intent stage contact_date next_date proposed_deposit proposed_rent proposed_fee contract_written note assigned_to'


@router.post('/api/renewals')
def renewal(v: dict, s=Depends(conn), u=Depends(auth)):
    x = clean(renewals, RENEWAL_FIELDS, v)
    if not x.get('lease_id') or x.get('intent') not in INTENTS or x.get('stage') not in STAGES:
        fail('계약 및 갱신 상태를 확인하세요.')
    lease = one(s, leases, x['lease_id'], True)
    old = s.execute(select(renewals).where(renewals.c.lease_id == lease['id'])).mappings().first()
    if old and old['stage'] == 'closed':
        fail('이미 종료된 갱신입니다.')
    if x['stage'] == 'closed' or x['intent'] == 'renewed':
        fail('갱신 완료·종료는 갱신 계약 확정 또는 퇴실 정산 확정으로 기록됩니다.')
    if old:
        id = old['id']
        s.execute(update(renewals).where(renewals.c.id == id).values(**x, updated_at=now()))
    else:
        id = add(s, renewals, x)
    # 덮어쓰지 않고 협의 이력을 추가한다(당시 조건 포함).
    add(
        s,
        renewal_events,
        dict(
            renewal_id=id,
            event_date=x.get('contact_date') or TODAY(),
            intent=x['intent'],
            stage=x['stage'],
            proposed_deposit=x.get('proposed_deposit'),
            proposed_rent=x.get('proposed_rent'),
            proposed_fee=x.get('proposed_fee'),
            note=x.get('note', ''),
            user_id=u['id'],
        ),
    )
    # 근거 대화를 함께 고른 경우 연결(사용자가 고른 것만)
    if v.get('conversation_id'):
        conv = one(s, conversations, int(v['conversation_id']))
        if conv['unit_id'] and conv['unit_id'] != lease['unit_id']:
            fail('다른 호실의 대화는 연결할 수 없습니다.')
        link(s, u['id'], 'conversation', conv['id'], 'renewal', id, 'manual')
    record(s, u, 'renewals', id, 'record', '갱신 의사 기록', lease['unit_id'], x)
    return {'id': id}


@router.post('/api/renewals/{id}/confirm')
def confirm(id: int, v: dict, s=Depends(conn), u=Depends(auth)):
    r = one(s, renewals, id, True)
    lease = one(s, leases, r['lease_id'], True)
    if r['stage'] == 'closed' or lease['status'] != 'active' or r['intent'] not in ('renew', 'negotiating'):
        fail('갱신 희망 상태의 활성 계약만 확정할 수 있습니다.')
    x = clean(leases, 'start_date end_date deposit rent fee agreed_total due_day note', v)
    if not x.get('start_date') or not x.get('end_date') or lease.get('end_date') and x['start_date'] <= lease['end_date']:
        fail('새 계약 기간을 확인하세요. 기존 계약 종료일 이후부터 시작해야 합니다.')
    if x['start_date'] <= TODAY() and v.get('activate_now') is not True:
        fail('이미 시작된 계약은 즉시 활성화 여부를 확인하세요.')
    status = 'active' if x['start_date'] <= TODAY() else 'planned'
    x.update(unit_id=lease['unit_id'], tenant_id=lease['tenant_id'], previous_lease_id=lease['id'], status=status)
    if status == 'active':
        s.execute(update(leases).where(leases.c.id == lease['id']).values(status='ended', updated_at=now()))
    validate(s, 'leases', x)
    new = add(s, leases, x)
    written = v.get('contract_written') in (True, 'true', '1', 'on')
    s.execute(update(renewals).where(renewals.c.id == id).values(intent='renewed', stage='closed', contract_written=written or r['contract_written'],
                                                                 updated_at=now()))
    add(
        s,
        renewal_events,
        dict(renewal_id=id, event_date=TODAY(), intent='renewed', stage='closed', note='갱신 계약 생성', user_id=u['id']),
    )
    record(s, u, 'leases', new, 'renew', '갱신 계약 생성', lease['unit_id'], x)
    return {'id': new}


@router.post('/api/leases/{id}/activate')
def activate(id: int, s=Depends(conn), u=Depends(auth)):
    lease = one(s, leases, id, True)
    one(s, units, lease['unit_id'], True)
    if lease['status'] != 'planned' or not lease['start_date'] or lease['start_date'] > TODAY():
        fail('시작일이 도래한 예정 계약만 활성화할 수 있습니다.')
    if lease['previous_lease_id']:
        old = one(s, leases, lease['previous_lease_id'], True)
        if old['status'] == 'active':
            s.execute(update(leases).where(leases.c.id == old['id']).values(status='ended', updated_at=now()))
    validate(s, 'leases', {**lease, 'status': 'active'}, id)
    s.execute(update(leases).where(leases.c.id == id).values(status='active', updated_at=now()))
    record(s, u, 'leases', id, 'activate', '예정 계약 활성화', lease['unit_id'])
    return {'ok': True}


# ── 월세 청구·수납 배분 ─────────────────────────────────────────
@router.post('/api/charges/generate')
def generate(v: dict, s=Depends(conn), u=Depends(auth)):
    try:
        month = str(v['month'])
        first = date.fromisoformat(month + '-01')
        last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    except (KeyError, ValueError, TypeError):
        fail('청구월을 확인하세요.')
    made = 0
    skipped = []
    for lease in rows(s, select(leases).where(leases.c.status == 'active')):
        one(s, leases, lease['id'], True)
        if (
            not lease['start_date']
            or not lease['end_date']
            or not lease['due_day']
            or lease['start_date'] > first
            or lease['end_date'] < last
        ):
            skipped.append(lease['id'])
            continue
        if lease['agreed_total'] is not None:
            amount = lease['agreed_total']
        elif lease['rent'] is not None and lease['fee'] is not None:
            amount = lease['rent'] + lease['fee']
        else:
            skipped.append(lease['id'])
            continue
        if s.execute(select(charges.c.id).where(charges.c.lease_id == lease['id'], charges.c.month == month)).first():
            continue
        id = add(
            s,
            charges,
            dict(
                lease_id=lease['id'],
                month=month,
                due_date=first.replace(day=min(lease['due_day'], last.day)),
                amount=amount,
                note='월 청구 생성',
            ),
        )
        record(s, u, 'charges', id, 'create', '월 청구 생성', lease['unit_id'])
        made += 1
    return {'created': made, 'review': skipped}


@router.post('/api/allocations')
def allocate(v: dict, s=Depends(conn), u=Depends(auth)):
    x = clean(allocations, 'transaction_id charge_id amount', v)
    if not all(x.get(k) for k in ('transaction_id', 'charge_id', 'amount')):
        fail('입금과 청구 및 배분액을 입력하세요.')
    tx = one(s, transactions, x['transaction_id'], True)
    ch = one(s, charges, x['charge_id'], True)

    def total(key, id):
        return s.execute(select(func.coalesce(func.sum(allocations.c.amount), 0)).where(allocations.c[key] == id)).scalar_one()

    if (
        tx['direction'] != 'in'
        or total('transaction_id', tx['id']) + x['amount'] > tx['amount']
        or total('charge_id', ch['id']) + x['amount'] > ch['amount']
    ):
        fail('입금 잔액 또는 청구 잔액을 초과합니다.')
    old = (
        s.execute(select(allocations).where(allocations.c.transaction_id == tx['id'], allocations.c.charge_id == ch['id']))
        .mappings()
        .first()
    )
    if old:
        id = old['id']
        s.execute(update(allocations).where(allocations.c.id == id).values(amount=old['amount'] + x['amount'], updated_at=now()))
    else:
        id = add(s, allocations, x)
    record(s, u, 'allocations', id, 'allocate', '입금 수납 배분', one(s, leases, ch['lease_id'])['unit_id'], x)
    return {'id': id}


@router.post('/api/allocations/{id}/reverse')
def reverse_allocation(id: int, s=Depends(conn), u=Depends(auth)):
    a = one(s, allocations, id)
    one(s, transactions, a['transaction_id'], True)
    ch = one(s, charges, a['charge_id'], True)
    a = one(s, allocations, id, True)
    s.execute(delete(allocations).where(allocations.c.id == id))
    record(s, u, 'allocations', id, 'reverse', '수납 연결 취소', one(s, leases, ch['lease_id'])['unit_id'], a)
    return {'ok': True}


# ── 퇴실 정산 ─────────────────────────────────────────────────
@router.post('/api/settlements')
def settle(v: dict, s=Depends(conn), u=Depends(auth)):
    x = clean(settlements, 'lease_id move_date deposit status note', v)
    if not x.get('lease_id') or not x.get('move_date') or x.get('deposit') is None:
        fail('계약, 퇴실일, 보증금을 입력하세요.')
    lease = one(s, leases, x['lease_id'], True)
    items = v.get('items', [])
    if not isinstance(items, list) or len(items) > 50:
        fail('정산 항목 오류')
    result = []
    for i in items:
        if not isinstance(i, dict) or i.get('type') not in ('deduct', 'add') or not str(i.get('label', '')).strip():
            fail('정산 항목을 확인하세요.')
        try:
            amount = int(str(i['amount']))
            if not 0 <= amount <= 10**12:
                raise ValueError()
        except (KeyError, ValueError):
            fail('정산 금액은 0 이상의 정수입니다.')
        result.append(dict(label=str(i['label'])[:120], amount=amount, type=i['type']))
    x['items'] = result
    x['refund'] = x['deposit'] + sum(i['amount'] * (1 if i['type'] == 'add' else -1) for i in result)
    x['status'] = 'draft'
    id = add(s, settlements, x)
    record(s, u, 'settlements', id, 'create', '퇴실 정산 초안', lease['unit_id'], x)
    return {'id': id, 'refund': x['refund']}


@router.post('/api/settlements/{id}/finalize')
def finalize(id: int, s=Depends(conn), u=Depends(auth)):
    r = one(s, settlements, id, True)
    lease = one(s, leases, r['lease_id'], True)
    if r['status'] != 'draft':
        fail('이미 확정된 정산입니다.')
    if s.execute(select(settlements.c.id).where(settlements.c.lease_id == lease['id'], settlements.c.status == 'final')).first():
        fail('이미 확정된 정산이 있는 계약입니다.')
    if r['move_date'] > TODAY():
        fail('퇴실일이 도래한 후 확정하세요.')
    s.execute(update(settlements).where(settlements.c.id == id).values(status='final', updated_at=now()))
    s.execute(update(leases).where(leases.c.id == lease['id']).values(status='ended', updated_at=now()))
    open_renewal = (
        s.execute(select(renewals).where(renewals.c.lease_id == lease['id'], renewals.c.stage != 'closed')).mappings().first()
    )
    if open_renewal:
        s.execute(update(renewals).where(renewals.c.id == open_renewal['id']).values(stage='closed', updated_at=now()))
        add(
            s,
            renewal_events,
            dict(
                renewal_id=open_renewal['id'],
                event_date=TODAY(),
                intent=open_renewal['intent'],
                stage='closed',
                note='퇴실 정산으로 종료',
                user_id=u['id'],
            ),
        )
    record(s, u, 'settlements', id, 'finalize', '정산 확정 및 계약 종료 (송금 별도 확인)', lease['unit_id'])
    return {'ok': True}
