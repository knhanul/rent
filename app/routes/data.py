"""화면 기본 데이터, 변경 이력, 엑셀 참고 이력, JSON 내보내기.

/api/data 는 화면 전반에 필요한 작은 장부만 준다. 사진·대화·이력처럼 계속 쌓이는 자료는
각 화면을 열 때 따로 불러온다(스마트폰 속도 유지).
"""
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from ..config import APP_VERSION
from ..core import auth, conn, rows, serial
from ..db import (
    ai_jobs,
    allocations,
    audit,
    charges,
    conversation_messages,
    conversations,
    files,
    intake_batches,
    intake_items,
    leases,
    legacy,
    links,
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
    users,
    utilities,
    utility_bills,
)

from ..services import gemini
router = APIRouter()

BOOTSTRAP = [
    properties, units, tenants, leases, renewals, renewal_events, charges, transactions, allocations,
    utilities, readings, utility_bills, tasks, settlements,
]
EXPORT = BOOTSTRAP + [conversations, conversation_messages, links, intake_batches, intake_items, ai_jobs, audit, legacy]


def active_users(s):
    return rows(s, select(users.c.id, users.c.display_name).where(users.c.active == True))  # noqa: E712


@router.get('/api/data')
def data(s=Depends(conn), u=Depends(auth)):
    d = {t.name: rows(s, select(t).order_by(t.c.id.desc())) for t in BOOTSTRAP}
    d['options'] = rows(s, select(options).order_by(options.c.kind, options.c.position, options.c.id))
    d['users'] = active_users(s)
    d['version'] = APP_VERSION
    d['ai'] = dict(configured=gemini.configured(), model=gemini.settings()['model'])
    d['intake_open'] = s.execute(
        select(func.count()).where(intake_batches.c.status != 'done')
    ).scalar_one()
    return d


@router.get('/api/history')
def history(unit_id: int | None = None, limit: int = 500, s=Depends(conn), u=Depends(auth)):
    q = select(audit).order_by(audit.c.id.desc()).limit(max(1, min(limit, 2000)))
    if unit_id:
        q = q.where(audit.c.unit_id == unit_id)
    return rows(s, q)


@router.get('/api/legacy')
def legacy_rows(unit_id: int | None = None, s=Depends(conn), u=Depends(auth)):
    q = select(legacy).order_by(legacy.c.id.desc())
    if unit_id:
        q = q.where(legacy.c.unit_id == unit_id)
    return rows(s, q)


@router.get('/api/export')
def export(s=Depends(conn), u=Depends(auth)):
    d = {t.name: rows(s, select(t).order_by(t.c.id)) for t in EXPORT}
    d['files'] = rows(s, select(*[c for c in files.c if c.name != 'storage_key']).order_by(files.c.id))
    d['options'] = rows(s, select(options).order_by(options.c.id))
    d['users'] = active_users(s)
    d['version'] = APP_VERSION
    return JSONResponse(serial(d), headers={'Content-Disposition': 'attachment; filename="nuni-rent-data.json"'})
