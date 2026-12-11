"""통합 수집함 = 공통 자료 등록 모듈.

모든 등록 경로(스마트폰 공유, 수집함 업로드, 호실 상세 화면)가 같은 흐름을 쓴다.
  묶음 생성 → 파일 업로드(한 장씩, 원본 보존) → 자료 유형·호실·계약 지정 → 등록(해당 장부에 연결)
자료 유형과 호실은 사용자가 정한다. 파일 저장(수집)과 장부 등록은 별개 상태다.
"""
import json

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, func, select, update

from ..config import TODAY
from ..core import add, auth, clean, conn, fail, one, record, rows
from ..db import (
    conversation_messages,
    conversations,
    files,
    intake_batches,
    intake_items,
    leases,
    links,
    now,
    properties,
    readings,
    tasks,
    transactions,
    units,
    utilities,
    utility_bills,
)
from ..services import ai, banktx, meters, storage
from ..services.links import link
from .conversations import add_message
from .ledger import validate

router = APIRouter()

# 자료 유형: (이름, 호실 필수 여부)
DOC_TYPES = {
    'conversation': ('문자·카카오톡 대화', True),
    'room_photo': ('호실 사진', True),
    'meter_electric': ('전기 계량기', True),
    'meter_gas': ('가스 계량기', True),
    'bank': ('은행 입출금', False),
    'bill': ('공과금 고지서', False),
    'contract': ('임대차 계약서', True),
    'repair': ('시설 및 수리', True),
    'receipt': ('영수증', False),
    'other': ('기타 자료', False),
}
SOURCES = ('share', 'inbox', 'room')
OPEN = ('held', 'needs_info', 'queued', 'analyzing', 'review', 'failed')
BATCH_FIELDS = 'doc_type property_id unit_id lease_id conversation_id note'
MAX_ITEMS = 60


# ── 조회 ───────────────────────────────────────────────────
def item_rows(s, batch_ids):
    if not batch_ids:
        return {}
    q = (
        select(
            intake_items.c.id,
            intake_items.c.batch_id,
            intake_items.c.file_id,
            intake_items.c.position,
            intake_items.c.reused,
            files.c.mime,
            files.c.original_name,
            files.c.captured_at,
            files.c.capture_source,
            files.c.unit_id.label('file_unit_id'),
            files.c.doc_type.label('file_doc_type'),
        )
        .join(files, files.c.id == intake_items.c.file_id)
        .where(intake_items.c.batch_id.in_(batch_ids))
        .order_by(intake_items.c.position, intake_items.c.id)
    )
    out = {}
    for r in rows(s, q):
        out.setdefault(r['batch_id'], []).append(r)
    return out


def batch_view(s, b):
    b = dict(b)
    b['items'] = item_rows(s, [b['id']]).get(b['id'], [])
    return b


def load_batch(s, id, lock=False, editable=True):
    b = one(s, intake_batches, id, lock)
    if editable and b['status'] == 'done':
        fail('이미 등록이 끝난 묶음입니다.', 409)
    return b


def item_count(s, batch_id):
    return s.execute(select(func.count()).where(intake_items.c.batch_id == batch_id)).scalar_one()


def status_for(b, count):
    """정보가 모자라면 '등록 정보 확인 필요', 다 있으면 '임시 보관'(등록 대기)."""
    if b.get('status') == 'done':
        return 'done'
    if b.get('status') in ai.AI_BATCH_STATES and b.get('doc_type') in ai.DOC_KIND:
        return b['status']  # AI 분석 단계는 작업 상태가 정한다(ai.refresh_batch)
    needs_unit = DOC_TYPES.get(b.get('doc_type') or '', ('', True))[1]
    if not b.get('doc_type') or (needs_unit and not b.get('unit_id')) or (count == 0 and not b.get('shared_text')):
        return 'needs_info'
    return 'held'


def check_options(v):
    if v is None:
        return {}
    if not isinstance(v, dict) or len(json.dumps(v, ensure_ascii=False)) > 5000:
        fail('등록 설정 형식이 올바르지 않습니다.')
    for k, x in v.items():
        if not isinstance(k, str) or not (x is None or isinstance(x, (str, int, float, bool))):
            fail('등록 설정 형식이 올바르지 않습니다.')
    return v


def check_context(s, x):
    """건물·호실·계약·대화의 연결이 서로 맞는지 확인하고, 호실에서 건물을 채운다."""
    if x.get('doc_type') and x['doc_type'] not in DOC_TYPES:
        fail('자료 유형을 확인하세요.')
    if x.get('unit_id'):
        u = one(s, units, x['unit_id'])
        if x.get('property_id') and x['property_id'] != u['property_id']:
            fail('호실이 선택한 건물에 속하지 않습니다.')
        x['property_id'] = u['property_id']
    elif x.get('property_id'):
        one(s, properties, x['property_id'])
    if x.get('lease_id'):
        lease = one(s, leases, x['lease_id'])
        if lease['unit_id'] != x.get('unit_id'):
            fail('계약과 호실이 일치하지 않습니다.')
    if x.get('conversation_id'):
        c = one(s, conversations, x['conversation_id'])
        if c['unit_id'] and c['unit_id'] != x.get('unit_id'):
            fail('선택한 대화는 다른 호실의 대화입니다.')


@router.get('/api/intake/batches')
def list_batches(state: str = 'open', limit: int = 100, s=Depends(conn), u=Depends(auth)):
    q = select(intake_batches).order_by(intake_batches.c.id.desc()).limit(max(1, min(limit, 300)))
    q = q.where(intake_batches.c.status == 'done') if state == 'done' else q.where(intake_batches.c.status.in_(OPEN))
    bs = rows(s, q)
    items = item_rows(s, [b['id'] for b in bs])
    for b in bs:
        b['items'] = items.get(b['id'], [])
    return bs


@router.get('/api/intake/batches/{id}')
def get_batch(id: int, s=Depends(conn), u=Depends(auth)):
    return batch_view(s, one(s, intake_batches, id))


# ── 묶음 만들기·고치기 ───────────────────────────────────────
@router.post('/api/intake/batches')
def create_batch(v: dict, s=Depends(conn), u=Depends(auth)):
    x = clean(intake_batches, BATCH_FIELDS + ' shared_text', v)
    source = v.get('source', 'inbox')
    if source not in SOURCES:
        fail('등록 경로를 확인하세요.')
    check_context(s, x)
    x.update(source=source, options=check_options(v.get('options')), user_id=u['id'])
    x['status'] = status_for(x, 0)
    id = add(s, intake_batches, x)
    record(s, u, 'intake_batches', id, 'create', '자료 수집: ' + DOC_TYPES.get(x.get('doc_type') or '', ('미지정',))[0], x.get('unit_id'))
    return {'id': id}


@router.put('/api/intake/batches/{id}')
def edit_batch(id: int, v: dict, s=Depends(conn), u=Depends(auth)):
    b = load_batch(s, id, lock=True)
    x = clean(intake_batches, BATCH_FIELDS, v)
    if 'options' in v:
        x['options'] = check_options(v['options'])
    merged = {**b, **x}
    if x.get('doc_type') and x['doc_type'] != b['doc_type']:
        merged['status'] = None  # 유형이 바뀌면 이전 유형의 AI 상태는 무효(아래에서 새 유형의 작업으로 다시 계산)
    # 호실을 바꾸면 이전 호실의 계약·대화 선택은 무효
    if 'unit_id' in x and x['unit_id'] != b['unit_id']:
        for k in ('lease_id', 'conversation_id'):
            if k not in x:
                merged[k] = x[k] = None
    check_context(s, merged)
    x['property_id'] = merged.get('property_id')
    x['status'] = status_for(merged, item_count(s, id))
    s.execute(update(intake_batches).where(intake_batches.c.id == id).values(**x, updated_at=now()))
    ai.refresh_batch(s, id)
    return batch_view(s, one(s, intake_batches, id))


@router.post('/api/intake/batches/{id}/files')
async def add_file(id: int, file: UploadFile = File(...), s=Depends(conn), u=Depends(auth)):
    b = load_batch(s, id, lock=True)
    if item_count(s, id) >= MAX_ITEMS:
        fail(f'한 묶음에는 최대 {MAX_ITEMS}개까지 넣을 수 있습니다. 묶음을 나눠 주세요.')
    raw = await storage.read_upload(file)
    saved = storage.store(s, raw, user_id=u['id'], kind='auto', original_name=file.filename or '')
    try:
        existing = s.execute(
            select(intake_items.c.id).where(intake_items.c.batch_id == id, intake_items.c.file_id == saved['id'])
        ).first()
        if existing:
            item_id = existing[0]
        else:
            last = s.execute(select(func.max(intake_items.c.position)).where(intake_items.c.batch_id == id)).scalar() or 0
            item_id = add(s, intake_items, dict(batch_id=id, file_id=saved['id'], position=last + 10, reused=saved['duplicate']))
        s.execute(
            update(intake_batches)
            .where(intake_batches.c.id == id)
            .values(status=status_for(b, item_count(s, id)), updated_at=now())
        )
        s.commit()
    except Exception:
        if not saved['duplicate']:
            storage.remove_stored(saved['key'])
        raise
    return {'item_id': item_id, 'file_id': saved['id'], 'reused': saved['duplicate'], 'same_batch': bool(existing)}


@router.put('/api/intake/batches/{id}/order')
def reorder(id: int, v: dict, s=Depends(conn), u=Depends(auth)):
    load_batch(s, id, lock=True)
    ids = v.get('item_ids')
    current = {r['id'] for r in rows(s, select(intake_items.c.id).where(intake_items.c.batch_id == id))}
    if not isinstance(ids, list) or set(ids) != current or len(ids) != len(current):
        fail('순서를 바꿀 항목이 묶음과 맞지 않습니다. 새로고침 후 다시 시도하세요.')
    for i, item_id in enumerate(ids):
        s.execute(update(intake_items).where(intake_items.c.id == item_id).values(position=(i + 1) * 10))
    return {'ok': True}


@router.post('/api/intake/batches/{id}/split')
def split(id: int, v: dict, s=Depends(conn), u=Depends(auth)):
    """선택한 항목을 같은 설정의 새 묶음으로 옮긴다(유형·호실이 다른 자료를 나눌 때)."""
    b = load_batch(s, id, lock=True)
    ids = v.get('item_ids')
    current = {r['id'] for r in rows(s, select(intake_items.c.id).where(intake_items.c.batch_id == id))}
    if not isinstance(ids, list) or not ids or not set(ids) <= current:
        fail('나눌 항목을 선택하세요.')
    if set(ids) == current:
        fail('전부 옮길 수는 없습니다. 일부만 선택하세요.')
    new = add(
        s,
        intake_batches,
        dict(
            source=b['source'],
            doc_type=b['doc_type'],
            property_id=b['property_id'],
            unit_id=b['unit_id'],
            lease_id=b['lease_id'],
            options=b['options'] or {},
            note='',
            user_id=u['id'],
            status='needs_info',
        ),
    )
    s.execute(update(intake_items).where(intake_items.c.id.in_(ids)).values(batch_id=new))
    for bid in (id, new):
        nb = one(s, intake_batches, bid)
        s.execute(update(intake_batches).where(intake_batches.c.id == bid).values(status=status_for(nb, item_count(s, bid))))
    return {'id': new}


def file_is_orphan(s, file_id):
    """수집함 말고는 어디에도 쓰이지 않는 파일인지 (버릴 때 원본까지 지워도 되는지)."""
    f = one(s, files, file_id)
    if f['unit_id'] or f['doc_type']:
        return False
    if s.execute(select(func.count()).where(intake_items.c.file_id == file_id)).scalar_one():
        return False
    if s.execute(select(links.c.id).where(links.c.a_type == 'file', links.c.a_id == file_id)).first():
        return False
    if s.execute(select(links.c.id).where(links.c.b_type == 'file', links.c.b_id == file_id)).first():
        return False
    return not s.execute(select(conversation_messages.c.id).where(conversation_messages.c.file_id == file_id)).first()


def drop_items(s, item_list):
    """항목을 묶음에서 빼고, 다른 곳에 쓰이지 않는 파일은 원본까지 지운다. 지울 저장 키 목록을 돌려준다."""
    keys = []
    for it in item_list:
        s.execute(delete(intake_items).where(intake_items.c.id == it['id']))
        if file_is_orphan(s, it['file_id']):
            keys.append(one(s, files, it['file_id'])['storage_key'])
            s.execute(delete(files).where(files.c.id == it['file_id']))
    return keys


@router.delete('/api/intake/items/{id}')
def remove_item(id: int, s=Depends(conn), u=Depends(auth)):
    it = one(s, intake_items, id)
    b = load_batch(s, it['batch_id'], lock=True)
    keys = drop_items(s, [it])
    s.execute(
        update(intake_batches).where(intake_batches.c.id == b['id']).values(status=status_for(b, item_count(s, b['id'])))
    )
    s.commit()
    for k in keys:
        storage.remove_stored(k)
    return {'ok': True}


@router.delete('/api/intake/batches/{id}')
def discard(id: int, s=Depends(conn), u=Depends(auth)):
    b = load_batch(s, id, lock=True)
    its = rows(s, select(intake_items).where(intake_items.c.batch_id == id))
    keys = drop_items(s, its)
    s.execute(delete(intake_batches).where(intake_batches.c.id == id))
    record(s, u, 'intake_batches', id, 'discard', f'수집 자료 버림 ({len(its)}개)', b['unit_id'])
    s.commit()
    for k in keys:
        storage.remove_stored(k)
    return {'ok': True}


# ── AI 글자 추출 (대화 캡처) ─────────────────────────────────────
@router.post('/api/intake/batches/{id}/analyze')
def analyze(id: int, s=Depends(conn), u=Depends(auth)):
    b = load_batch(s, id, lock=True)
    if not ai.batch_kind(b):
        fail('AI 읽기는 대화·계량기·고지서 자료에서만 쓸 수 있습니다.')
    ai.ensure_available(s, fail)
    r = ai.enqueue(s, b, u['id'])
    if not r['created'] and not r['reused'] and not ai.latest_jobs(s, id, ai.batch_kind(b)):
        fail('분석할 파일이 없습니다(사진' + (' 또는 PDF' if ai.batch_kind(b) == 'bill' else '') + ').')
    record(s, u, 'intake_batches', id, 'analyze', f"AI 글자 추출 요청 ({r['created']}장, 재사용 {r['reused']}장)", b['unit_id'])
    s.commit()
    ai.WORKER.wake()
    return r


@router.get('/api/intake/batches/{id}/review')
def review(id: int, s=Depends(conn), u=Depends(auth)):
    return ai.review(s, one(s, intake_batches, id))


def checked_messages(v, file_ids):
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > 2000:
        fail('메시지 목록 형식이 올바르지 않습니다.')
    out = []
    for m in v:
        if not isinstance(m, dict) or not isinstance(m.get('body'), str) or not m['body'].strip():
            fail('비어 있는 메시지가 있습니다. 빼거나 내용을 입력하세요.')
        fid = m.get('file_id')
        if fid is not None and fid not in file_ids:
            fail('메시지의 근거 이미지가 이 묶음에 없습니다.')
        dup = m.get('dup_state') or 'ok'
        if dup not in ('ok', 'suspect'):
            fail('중복 표시 값을 확인하세요.')
        out.append(dict(direction=m.get('direction'), body=m['body'][:20000], sent_date=m.get('sent_date') or None,
                        sent_time=m.get('sent_time') or None, time_text=(m.get('time_text') or '')[:60],
                        sender_name=(m.get('sender_name') or '')[:120], file_id=fid, dup_state=dup))
    return out


# ── 등록 ───────────────────────────────────────────────────
def opt(o, key, default=''):
    v = o.get(key)
    return default if v is None else (v.strip() if isinstance(v, str) else v)


def int_opt(o, key):
    v = o.get(key)
    if v in (None, ''):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        fail(key + ' 값이 올바르지 않습니다.')


TX_FIELDS = 'date time direction amount payer category account balance note'


def save_transactions(s, u, v, its):
    """확인 화면에서 사용자가 넣기로 한 거래만 저장. 확실한 중복은 저장하지 않고(차단), 중복 의심은 확인(428) 후 저장.
    자동 수납 배분은 하지 않는다(수납 화면에서 사용자가 연결)."""
    rows_in = v.get('transactions')
    if not isinstance(rows_in, list) or len(rows_in) > 500:
        fail('거래 목록 형식이 올바르지 않습니다.')
    files_in = {it['file_id'] for it in its}
    parsed, warns = [], []
    for n, t in enumerate(rows_in, 1):
        if not isinstance(t, dict):
            fail('거래 목록 형식이 올바르지 않습니다.')
        x = clean(transactions, TX_FIELDS, t)
        for k in ('date', 'direction', 'amount'):
            if x.get(k) in (None, ''):
                fail(f'{n}번째 거래의 날짜·입출금·금액을 확인하세요.')
        validate(s, 'transactions', x)
        if x['amount'] <= 0:
            fail(f'{n}번째 거래 금액을 확인하세요.')
        fid = t.get('file_id')
        parsed.append((x, fid if fid in files_in else None))
    made, skipped, seen, todo = [], 0, [], []
    for x, fid in parsed:
        key = banktx.source_key(x)
        state, old = banktx.existing_match(s, x)
        if (key and s.execute(select(transactions.c.id).where(transactions.c.source_key == key)).first()) or state == 'duplicate':
            skipped += 1  # 이미 장부에 있는 거래 → 다시 저장하지 않음
            continue
        if any(banktx.compare(x, p) == 'duplicate' for p in seen):
            skipped += 1
            continue
        if state == 'suspect':
            warns.append('비슷한 거래가 이미 있음: ' + banktx.describe(old))
        if any(banktx.compare(x, p) == 'suspect' for p in seen):
            warns.append('같은 날 같은 금액 거래가 두 번 들어 있음: ' + banktx.describe(x))
        if key and any(banktx.source_key(p) == key for p in seen):
            skipped += 1
            continue
        seen.append(x)
        todo.append((x, fid))
    if warns and not v.get('confirm_warnings'):
        fail(' / '.join(warns[:5]) + (f' 외 {len(warns) - 5}건' if len(warns) > 5 else ''), 428)
    for x, fid in todo:
        tx_id = add(s, transactions, dict(x, source='capture', source_key=banktx.source_key(x)))
        record(s, u, 'transactions', tx_id, 'create', ('입금' if x['direction'] == 'in' else '출금') + ' 거래 등록 (캡처 확인)', None,
               {k: str(val) for k, val in x.items()})
        made.append((tx_id, fid))
    v['_skipped'] = skipped
    return made


@router.post('/api/intake/batches/{id}/register')
def register(id: int, v: dict, s=Depends(conn), u=Depends(auth)):
    b = load_batch(s, id, lock=True)
    o = {**(b['options'] or {}), **check_options(v.get('options'))}
    doc_type, unit_id, lease_id = b['doc_type'], b['unit_id'], b['lease_id']
    if not doc_type:
        fail('자료 유형을 선택하세요.')
    label, needs_unit = DOC_TYPES[doc_type]
    if needs_unit and not unit_id:
        fail('호실을 선택하세요.')
    its = rows(s, select(intake_items).where(intake_items.c.batch_id == id).order_by(intake_items.c.position, intake_items.c.id))
    if not its and not (doc_type == 'conversation' and b['shared_text']):
        fail('등록할 파일이 없습니다.')
    result = {'files': [it['file_id'] for it in its]}
    target = None  # (type, id, role) — 파일을 연결할 업무 기록

    if doc_type == 'conversation':
        conv_id = b['conversation_id']
        if not conv_id:
            channel = opt(o, 'channel') or 'kakao'
            if channel not in ('sms', 'kakao', 'call', 'other'):
                fail('채널을 확인하세요.')
            conv_id = add(
                s,
                conversations,
                dict(unit_id=unit_id, lease_id=lease_id, channel=channel, topic=opt(o, 'topic')[:80],
                     title=opt(o, 'title')[:200], counterpart=opt(o, 'counterpart')[:120], user_id=u['id']),
            )
        conv = one(s, conversations, conv_id, True)
        # 확인 화면에서 사용자가 확정한 메시지(AI 추출 결과를 고친 것 포함)만 기록한다.
        confirmed = checked_messages(v.get('messages'), {it['file_id'] for it in its})
        for m in confirmed:
            add_message(s, u, conv, m, origin='ocr' if m.get('file_id') else 'manual', file_id=m.get('file_id'),
                        dup_state=m['dup_state'])
        if b['shared_text']:
            direction = opt(o, 'text_direction') or 'in'
            if direction not in ('in', 'out', 'memo'):
                fail('공유 텍스트의 구분을 확인하세요.')
            add_message(s, u, conv, dict(direction=direction, sent_date=str(TODAY()), body=b['shared_text']))
        result['conversation_id'] = conv_id
        result['messages'] = len(confirmed)
        target = ('conversation', conv_id, 'capture')

    elif doc_type in ('meter_electric', 'meter_gas'):
        utility_id = int_opt(o, 'utility_id')
        value = str(opt(o, 'reading_value'))
        if utility_id:
            util = one(s, utilities, utility_id)
            if util['unit_id'] != unit_id or util['kind'] != doc_type.split('_')[1]:
                fail('선택한 계량기가 호실·종류와 맞지 않습니다.')
        if value:
            if not utility_id:
                fail('검침값을 기록하려면 계량기를 선택하세요.')
            r = clean(readings, 'reading_date value unit_label kind note',
                      dict(reading_date=opt(o, 'reading_date') or str(TODAY()), value=value, unit_label=opt(o, 'unit_label'),
                           kind=opt(o, 'reading_kind') or 'regular', note=opt(o, 'note')))
            if r['kind'] not in ('regular', 'move_in', 'move_out', 'replaced', 'reset'):
                fail('검침 구분을 확인하세요.')
            meters.require_confirmed(meters.check(s, utility_id, r['value'], r['reading_date'], r['kind'], lease_id), v)
            # AI가 읽은 값을 사용자가 그대로 확인했으면 source='ai' (AI 추출 후 사용자 확인), 아니면 직접 입력
            read = {j['result'].get('value') for j in ai.latest_jobs(s, id, 'meter').values() if j['status'] == 'done' and j['result']}
            reading_id = add(s, readings, dict(r, utility_id=utility_id, lease_id=lease_id, source='ai' if r['value'] in read else 'manual'))
            record(s, u, 'readings', reading_id, 'create', '검침 등록 (사진)', unit_id, r)
            result['reading_id'] = reading_id
            target = ('reading', reading_id, 'meter_photo')

    elif doc_type == 'repair':
        task_id = int_opt(o, 'task_id')
        if task_id:
            if one(s, tasks, task_id)['unit_id'] != unit_id:
                fail('선택한 업무는 다른 호실의 업무입니다.')
        else:
            title = opt(o, 'task_title')
            if not title:
                fail('수리 업무 제목을 입력하거나 기존 업무를 선택하세요.')
            task_id = add(s, tasks, dict(unit_id=unit_id, title=title[:200], kind='수리', status='open', note=opt(o, 'note')))
            record(s, u, 'tasks', task_id, 'create', '시설 업무 등록 (사진)', unit_id)
        result['task_id'] = task_id
        target = ('task', task_id, 'repair_photo')

    elif doc_type == 'contract' and lease_id:
        target = ('lease', lease_id, 'contract')

    elif doc_type == 'bill' and (int_opt(o, 'utility_id') or o.get('amount') not in (None, '')):
        # 고지서: 공과금 기록을 고르면 청구 내역을 만든다(값은 사용자가 확인한 입력란 값). 안 고르면 원본만 보관.
        utility_id = int_opt(o, 'utility_id')
        if not utility_id:
            fail('고지서 내역을 기록하려면 공과금(고객번호)을 선택하세요.')
        util = one(s, utilities, utility_id)
        if unit_id and util['unit_id'] != unit_id:
            fail('선택한 공과금은 다른 호실의 기록입니다.')
        unit_id = util['unit_id']
        lease_id = lease_id if lease_id and one(s, leases, lease_id)['unit_id'] == unit_id else None
        bill = clean(utility_bills, 'period_start period_end amount due_date paid_on note',
                     {k: opt(o, k) or None for k in ('period_start', 'period_end', 'amount', 'due_date', 'paid_on')} | {'note': opt(o, 'note')})
        if bill.get('period_start') and bill.get('period_end') and bill['period_start'] > bill['period_end']:
            fail('청구 기간을 확인하세요.')
        if bill.get('amount') is not None and bill['amount'] < 0:
            fail('금액을 확인하세요.')
        bill_id = add(s, utility_bills, dict(bill, utility_id=utility_id))
        record(s, u, 'utility_bills', bill_id, 'create', '공과금 고지서 등록', unit_id, {k: str(x) for k, x in bill.items()})
        result['bill_id'] = bill_id
        target = ('bill', bill_id, 'bill')

    elif doc_type == 'bank' and v.get('transactions') is not None:
        made = save_transactions(s, u, v, its)
        result.update(transactions=[t for t, _ in made], skipped=v.get('_skipped', 0))
        for tx_id, file_id in made:
            if file_id:
                link(s, u['id'], 'file', file_id, 'transaction', tx_id, 'bank_capture')

    elif doc_type == 'receipt':
        # 영수증: 원본 보관 + (고르면) 수리 업무에 연결·비용 반영, 출금 거래 기록. 값은 사용자가 확인한 입력란 값만.
        task_id = int_opt(o, 'task_id')
        receipt_targets = []
        if task_id:
            task = one(s, tasks, task_id, True)
            if unit_id and task['unit_id'] != unit_id:
                fail('선택한 업무는 다른 호실의 기록입니다.')
            unit_id = task['unit_id']
            receipt_targets.append(('task', task_id, 'receipt'))
            if opt(o, 'apply_cost') in ('1', 'true', True) and int_opt(o, 'amount') is not None:
                s.execute(update(tasks).where(tasks.c.id == task_id).values(cost=int_opt(o, 'amount'), updated_at=now()))
                record(s, u, 'tasks', task_id, 'update', '영수증 금액을 업무 비용에 반영', unit_id,
                       {'before': {'cost': task['cost']}, 'after': {'cost': int_opt(o, 'amount')}})
            result['task_id'] = task_id
        if opt(o, 'record_tx') in ('1', 'true', True):
            tx = dict(date=opt(o, 'date') or None, time=None, direction='out', amount=opt(o, 'amount') or None,
                      payer=opt(o, 'vendor'), category=opt(o, 'category') or '영수증', account='', balance=None, note=opt(o, 'note'))
            made = save_transactions(s, u, dict(v, transactions=[tx]), [])
            if made:
                result['transactions'] = [made[0][0]]
                receipt_targets.append(('transaction', made[0][0], 'receipt'))
        target = receipt_targets[0] if receipt_targets else None
        for t in receipt_targets[1:]:
            for it in its:
                link(s, u['id'], 'file', it['file_id'], *t)

    is_photo = doc_type == 'room_photo'
    captured = storage.parse_captured_at(opt(o, 'captured_at')) if is_photo else None
    title = opt(o, 'title')[:200]
    for n, it in enumerate(its, 1):
        f = one(s, files, it['file_id'], True)
        # 이미 다른 곳에 등록돼 있던 파일은 정보를 바꾸지 않고 연결만 추가한다.
        if not it['reused'] or (not f['unit_id'] and not f['doc_type']):
            values = dict(
                unit_id=unit_id,
                lease_id=lease_id,
                doc_type=doc_type,
                title=(title or label) + (f' ({n})' if len(its) > 1 else ''),
                category=(opt(o, 'category') if is_photo else '') or label,
                purpose=opt(o, 'purpose') if is_photo else '',
                note=opt(o, 'note')[:20000],
                updated_at=now(),
            )
            if captured:
                values.update(captured_at=captured, capture_source='manual')
            s.execute(update(files).where(files.c.id == f['id']).values(**values))
        if target:
            link(s, u['id'], 'file', f['id'], target[0], target[1], target[2])

    s.execute(
        update(intake_batches)
        .where(intake_batches.c.id == id)
        .values(status='done', completed_at=now(), result=result, options=o,
                conversation_id=result.get('conversation_id', b['conversation_id']), updated_at=now())
    )
    record(s, u, 'intake_batches', id, 'register', f'자료 등록: {label} {len(its)}개', unit_id, result)
    return result


# ── 스마트폰 공유 (서비스워커가 없을 때의 대비 경로) ──────────────────
@router.post('/share-target')
async def share_fallback(req: Request, s=Depends(conn)):
    """보통은 서비스워커가 공유를 받아 화면에서 올린다. 서비스워커가 아직 없을 때만 여기로 온다."""
    try:
        u = auth(req, s)
    except Exception:
        return RedirectResponse('/?error=share_login', 303)
    form = await req.form()
    text = '\n'.join(str(form.get(k) or '') for k in ('title', 'text', 'url') if form.get(k)).strip()[:20000]
    bid = add(s, intake_batches, dict(source='share', status='needs_info', options={}, shared_text=text, note='', user_id=u['id']))
    position = 0
    for up in form.getlist('files')[:MAX_ITEMS]:
        if not hasattr(up, 'read'):
            continue
        raw = await storage.read_upload(up)
        saved = storage.store(s, raw, user_id=u['id'], kind='auto', original_name=up.filename or '')
        if not s.execute(select(intake_items.c.id).where(intake_items.c.batch_id == bid, intake_items.c.file_id == saved['id'])).first():
            position += 10
            add(s, intake_items, dict(batch_id=bid, file_id=saved['id'], position=position, reused=saved['duplicate']))
    record(s, u, 'intake_batches', bid, 'create', '자료 수집: 스마트폰 공유')
    return RedirectResponse(f'/?batch={bid}', 303)
