"""공과금 계량기: 검침값 점검, 고객번호 변경(이력 보존)."""
from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import update

from ..core import add, auth, clean, conn, fail, one, record
from ..db import now, utilities
from ..services import meters

router = APIRouter()


@router.get('/api/utilities/{id}/check')
def check(id: int, value: str, reading_date: str = '', kind: str = 'regular', lease_id: int | None = None,
          s=Depends(conn), u=Depends(auth)):
    return meters.check(s, id, value, reading_date or None, kind, lease_id)


@router.post('/api/utilities/{id}/change')
def change(id: int, v: dict, s=Depends(conn), u=Depends(auth)):
    """고객번호·명의·계량기 변경: 기존 기록은 덮어쓰지 않고 종료일을 넣은 뒤 새 기록을 만든다."""
    old = one(s, utilities, id, True)
    if old['ended_on']:
        fail('이미 종료된 기록입니다. 현재 기록에서 변경하세요.')
    x = clean(utilities, 'customer_no meter_no provider payer_name started_on note', v)
    if not x.get('started_on'):
        fail('변경 적용일을 입력하세요.')
    if old['started_on'] and x['started_on'] <= old['started_on']:
        fail('변경 적용일은 기존 사용 시작일 이후여야 합니다.')
    for k in ('customer_no', 'meter_no', 'provider', 'payer_name'):
        x.setdefault(k, old[k])
    s.execute(update(utilities).where(utilities.c.id == id).values(ended_on=x['started_on'] - timedelta(days=1), updated_at=now()))
    new = add(s, utilities, dict(x, unit_id=old['unit_id'], kind=old['kind']))
    record(s, u, 'utilities', new, 'change', f"공과금 정보 변경: {old['customer_no'] or '미등록'} → {x['customer_no'] or '미등록'}",
           old['unit_id'], {'before_id': id, 'after': {k: str(x[k]) for k in x}})
    return {'id': new}
