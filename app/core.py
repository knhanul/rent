"""모든 라우터가 함께 쓰는 DB 세션·인증·입력 검증·이력 기록 도우미."""
import hashlib
import json
import re
from datetime import date

from fastapi import Depends, HTTPException, Request
from sqlalchemy import Boolean, Date, Integer, String, Text, insert, select

from . import db
from . import nuni_auth as nuni
from .db import audit, now, sessions, users


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def fail(msg, status=400):
    raise HTTPException(status, msg)


def conn():
    """요청 하나 = 트랜잭션 하나. 오류가 나면 전체를 되돌린다."""
    with db.Session() as s:
        try:
            yield s
            s.commit()
        except BaseException:
            s.rollback()
            raise


def one(s, t, id, lock=False):
    q = select(t).where(t.c.id == id)
    if lock:
        q = q.with_for_update()
    r = s.execute(q).mappings().first()
    if r is None:
        fail('해당 기록을 찾을 수 없습니다.', 404)
    return dict(r)


def rows(s, q):
    return [dict(r) for r in s.execute(q).mappings()]


def add(s, t, values):
    return s.execute(insert(t).values(**values).returning(t.c.id)).scalar_one()


def serial(v):
    return json.loads(json.dumps(v, default=str, ensure_ascii=False))


def record(s, u, entity, id, action, summary, unit=None, changes=None):
    """시스템 변경 이력(audit). 업무 이력(호실 타임라인)과는 별개다."""
    add(
        s,
        audit,
        dict(
            user_id=u['id'],
            entity=entity,
            entity_id=id,
            unit_id=unit,
            action=action,
            summary=summary,
            changes=serial(changes or {}),
        ),
    )


def auth(req: Request, s=Depends(conn)):
    token = req.cookies.get('rent_session', '')
    if not token:
        fail('로그인이 필요합니다.', 401)
    q = (
        select(users.c.id, users.c.username, users.c.display_name)
        .join(sessions, sessions.c.user_id == users.c.id)
        .where(sessions.c.token_hash == digest(token), sessions.c.expires_at > now(), users.c.active == True)  # noqa: E712
    )
    r = s.execute(q).mappings().first()
    if not r or nuni.sub_from_username(r['username']) not in nuni.allowed_subs():
        fail('로그인이 필요합니다.', 401)
    return dict(r)


def clean(t, allowed, v):
    """허용된 필드만 받아 컬럼 형식에 맞게 변환한다."""
    out = {}
    for k in allowed.split():
        if k not in v:
            continue
        c = t.c[k]
        x = v[k]
        if x is None or x == '':
            if c.nullable:
                out[k] = None
                continue
            if isinstance(c.type, (String, Text)):
                out[k] = ''
                continue
            fail(k + ' 값이 필요합니다.')
        try:
            if isinstance(c.type, Boolean):
                if x not in (True, False, 'true', 'false', '1', '0', 'on', 1, 0):
                    raise ValueError()
                x = x in (True, 'true', '1', 'on', 1)
            elif isinstance(c.type, Date):
                x = date.fromisoformat(str(x))
            elif isinstance(c.type, Integer):
                if isinstance(x, bool) or not re.fullmatch(r'-?\d+', str(x)):
                    raise ValueError()
                x = int(x)
                if x < 0 or x > 10**12:
                    raise ValueError()
            elif isinstance(c.type, (String, Text)):
                x = str(x).strip()
                if len(x) > (getattr(c.type, 'length', None) or 20000):
                    raise ValueError()
        except (ValueError, TypeError):
            fail(k + ' 입력 형식이 올바르지 않습니다.')
        out[k] = x
    return out
