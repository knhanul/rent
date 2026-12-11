"""기존 엑셀 장부 가져오기와 은행 CSV 가져오기."""
import csv
import io
import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select

from ..config import MAX_FILE
from ..core import add, auth, clean, conn, digest, fail, one, record, serial
from ..db import leases, legacy, properties, tenants, transactions, units
from ..imports import parse_workbook
from .ledger import validate

router = APIRouter()


@router.post('/api/import')
async def import_xlsx(
    kind: str = Form(...),
    mode: str = Form('preview'),
    property_id: str = Form(''),
    sheet: str = Form(''),
    file: UploadFile = File(...),
    s=Depends(conn),
    u=Depends(auth),
):
    raw = await file.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        fail('파일 크기 초과')
    try:
        d = parse_workbook(raw, kind, sheet or None)
    except Exception:
        fail('엑셀 형식 또는 시트 이름을 확인하세요.')
    if mode == 'preview':
        return d
    if mode != 'commit':
        fail('가져오기 유형 오류')
    try:
        pid = int(property_id)
    except ValueError:
        fail('건물을 선택하세요.')
    one(s, properties, pid, True)
    created = skipped = 0
    for r in d['rows']:
        key = digest(str(pid) + r['key'])
        if s.execute(select(legacy.c.id).where(legacy.c.source_key == key)).first():
            skipped += 1
            continue
        unit = s.execute(select(units).where(units.c.property_id == pid, units.c.number == r['room'])).mappings().first()
        if not unit and kind == 'rent' and not r.get('reference_only'):
            floor = '지하' if r['room'].startswith('B') else r['room'][:-2]
            uid = add(s, units, dict(property_id=pid, number=r['room'], floor=floor, note=''))
        else:
            uid = unit['id'] if unit else None
        has_active = s.execute(select(leases.c.id).where(leases.c.unit_id == uid, leases.c.status == 'active')).first()
        if kind == 'rent' and not r.get('reference_only') and not has_active:
            tid = add(s, tenants, dict(name=r['tenant'], phone=r['phone'], note=''))
            x = {k: r[k] for k in ('deposit', 'rent', 'fee', 'agreed_total', 'start_date', 'end_date')}
            x = clean(leases, 'deposit rent fee agreed_total start_date end_date', x)
            lid = add(
                s,
                leases,
                dict(
                    unit_id=uid,
                    tenant_id=tid,
                    status='active',
                    note='엑셀 최신 장부 후보: 실제 계약 상태·날짜·납부일 확인 필요',
                    **x,
                ),
            )
            record(s, u, 'leases', lid, 'import', '장부 계약 가져오기 (검토 필요)', uid)
        id = add(s, legacy, dict(unit_id=uid, source=kind, sheet=d['sheet'], row_number=r['row'], payload=r, source_key=key))
        record(s, u, 'legacy', id, 'import', '엑셀 원본 참고 기록', uid)
        created += 1
    return {'created': created, 'skipped': skipped}


@router.post('/api/bank-import')
async def bank_import(file: UploadFile = File(...), s=Depends(conn), u=Depends(auth)):
    raw = await file.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        fail('파일 크기 초과')
    try:
        try:
            txt = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            txt = raw.decode('cp949')
        reader = csv.DictReader(io.StringIO(txt))
        required = {'날짜', '구분', '금액', '입금자', '분류', '비고'}
        if not required.issubset(set(reader.fieldnames or [])):
            fail('CSV 헤더를 확인하세요.')
        parsed = []
        for i, r in enumerate(reader, 2):
            if i > 10002:
                fail('최대 10000건입니다.')
            direction = {'입금': 'in', '출금': 'out'}.get(r['구분'].strip())
            x = clean(
                transactions,
                'date direction amount payer category note',
                dict(
                    date=r['날짜'].strip(),
                    direction=direction,
                    amount=r['금액'].replace(',', '').strip(),
                    payer=r['입금자'],
                    category=r['분류'],
                    note=r['비고'],
                ),
            )
            validate(s, 'transactions', x)
            key = digest('bank:' + (r.get('거래번호') or json.dumps(serial(x), ensure_ascii=False, sort_keys=True)))
            parsed.append((x, key))
    except HTTPException:
        raise
    except Exception:
        fail('CSV 형식 오류')
    made = skipped = 0
    for x, key in parsed:
        if s.execute(select(transactions.c.id).where(transactions.c.source_key == key)).first():
            skipped += 1
            continue
        id = add(s, transactions, {**x, 'source_key': key, 'source': 'csv'})
        record(s, u, 'transactions', id, 'import', '은행 CSV 거래 등록')
        made += 1
    return {'created': made, 'skipped': skipped}
