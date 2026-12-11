"""호실 사진·문서: 등록, 목록, 원본·미리보기 내려받기, 정보 수정."""
from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import or_, select, update

from ..config import UPLOAD
from ..core import auth, clean, conn, fail, one, record, rows
from ..db import files, leases, links, now, readings, tasks, units, utilities
from ..services import storage
from ..services.links import link

router = APIRouter()

# 목록에 내보내는 컬럼 (저장 경로는 숨긴다)
PUBLIC_COLUMNS = [c for c in files.c if c.name not in ('storage_key', 'sha256')]


def file_list(s, unit_id=None, doc_type=None, limit=None):
    # 수집함에 들어만 있고 아직 등록하지 않은 파일(호실·유형 모두 없음)은 제외
    q = select(*PUBLIC_COLUMNS).where(or_(files.c.unit_id.is_not(None), files.c.doc_type.is_not(None))).order_by(files.c.id.desc())
    if unit_id:
        q = q.where(files.c.unit_id == unit_id)
    if doc_type:
        q = q.where(files.c.doc_type == doc_type)
    if limit:
        q = q.limit(max(1, min(limit, 1000)))
    out = rows(s, q)
    if out:
        ids = [f['id'] for f in out]
        link_rows = rows(s, select(links).where(links.c.a_type == 'file', links.c.a_id.in_(ids)))
        by_file = {}
        for r in link_rows:
            by_file.setdefault(r['a_id'], []).append({'type': r['b_type'], 'id': r['b_id'], 'role': r['role']})
        for f in out:
            f['links'] = by_file.get(f['id'], [])
    return out


@router.get('/api/files')
def list_files(
    unit_id: int | None = None, doc_type: str | None = None, limit: int | None = None, s=Depends(conn), u=Depends(auth)
):
    return file_list(s, unit_id, doc_type, limit)


@router.post('/api/files')
async def upload(
    unit_id: int = Form(...),
    kind: str = Form('photo'),
    title: str = Form(...),
    category: str = Form(''),
    purpose: str = Form(''),
    captured_at: str = Form(''),
    lease_id: str = Form(''),
    reading_id: str = Form(''),
    task_id: str = Form(''),
    note: str = Form(''),
    file: UploadFile = File(...),
    s=Depends(conn),
    u=Depends(auth),
):
    one(s, units, unit_id)
    if not title.strip():
        fail('제목 및 설명 길이를 확인하세요.')
    ids = {}
    for key, raw_id, t in (('lease_id', lease_id, leases), ('reading_id', reading_id, readings), ('task_id', task_id, tasks)):
        if not raw_id:
            continue
        try:
            id = int(raw_id)
        except ValueError:
            fail('연결 기록 오류')
        linked = one(s, t, id)
        linked_unit = one(s, utilities, linked['utility_id'])['unit_id'] if key == 'reading_id' else linked['unit_id']
        if linked_unit != unit_id:
            fail('호실과 연결 기록이 일치하지 않습니다.')
        ids[key] = id
    raw = await storage.read_upload(file)
    saved = storage.store(
        s,
        raw,
        user_id=u['id'],
        kind=kind,
        unit_id=unit_id,
        lease_id=ids.get('lease_id'),
        title=title,
        category=category,
        purpose=purpose,
        captured_at=captured_at,
        note=note,
        original_name=file.filename or '',
    )
    try:
        if 'reading_id' in ids:
            link(s, u['id'], 'file', saved['id'], 'reading', ids['reading_id'], 'meter_photo')
        if 'task_id' in ids:
            link(s, u['id'], 'file', saved['id'], 'task', ids['task_id'])
        if saved['duplicate']:
            record(s, u, 'files', saved['id'], 'relink', '이미 등록된 파일 재사용: ' + title, unit_id)
        else:
            record(s, u, 'files', saved['id'], 'create', '사진/문서 등록: ' + title, unit_id)
        s.commit()
    except Exception:
        if not saved['duplicate']:
            storage.remove_stored(saved['key'])
        raise
    return {'id': saved['id'], 'duplicate': saved['duplicate']}


@router.get('/api/files/{id}/content')
def download(id: int, thumb: bool = False, s=Depends(conn), u=Depends(auth)):
    r = one(s, files, id)
    path = UPLOAD / (r['storage_key'] + ('.jpg' if thumb else ''))
    if not path.is_file():
        fail('파일을 찾을 수 없습니다.', 404)
    return FileResponse(
        path,
        media_type='image/jpeg' if thumb else r['mime'],
        filename=None if thumb else (r['title'] or 'file') + storage.EXT.get(r['mime'], ''),
        headers={'Cache-Control': 'private, no-store'},
    )


@router.put('/api/files/{id}/metadata')
def file_edit(id: int, v: dict, s=Depends(conn), u=Depends(auth)):
    r = one(s, files, id, True)
    x = clean(files, 'title category purpose captured_at note', v)
    if 'captured_at' in x:
        if x['captured_at']:
            x['captured_at'] = storage.parse_captured_at(x['captured_at'])
            x['capture_source'] = 'manual'
        else:
            x['capture_source'] = 'unknown'
    s.execute(update(files).where(files.c.id == id).values(**x, updated_at=now()))
    record(s, u, 'files', id, 'update', '사진 정보 수정', r['unit_id'], {'before': {k: r.get(k) for k in x}, 'after': x})
    return {'ok': True}
