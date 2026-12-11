"""운영 명령. 로그인은 누니 ID(카카오)이며 접속 허용 목록은 .env 의 RENT_ALLOWED_NUNI_SUBS (DEPLOY.md 참고)."""
import argparse
import hashlib
import sys

from sqlalchemy import delete, func, select, update

from app.config import UPLOAD
from app.db import Session, files, init_db, metadata, reset_db, sessions, transactions, users

RESET_PHRASE = 'DELETE ALL RENT DATA'

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('command', choices=['init-db', 'reset-db', 'list-users', 'disable-user', 'sign-out-all', 'stats', 'verify-files'])
p.add_argument('--username', help='disable-user: list-users 에 나온 아이디(nuni:<회원ID>)')
p.add_argument('--confirm', help=f'reset-db: 정확히 "{RESET_PHRASE}" 를 입력해야 실행됩니다')
a = p.parse_args()

if a.command == 'init-db':
    init_db()
    print('DB 준비 완료 (없는 테이블만 생성, 기본 선택지 보충)')
elif a.command == 'reset-db':
    if a.confirm != RESET_PHRASE:
        sys.exit(f'모든 장부·대화·로그인 기록이 지워집니다. 먼저 pg_dump 로 백업하세요.\n'
                 f'실행하려면: python manage.py reset-db --confirm "{RESET_PHRASE}"')
    reset_db()
    print('DB 초기화 완료. 첨부 파일 폴더(UPLOAD_DIR)는 지우지 않았습니다(DEPLOY.md 참고).')
elif a.command == 'list-users':
    with Session() as s:
        for u in s.execute(select(users.c.username, users.c.display_name, users.c.active)).all():
            print(u.username, u.display_name, '사용중' if u.active else '비활성')
elif a.command == 'stats':
    # 백업·복구 확인용: 표마다 건수와 금액 합계. 복구 전후 출력이 같아야 한다.
    with Session() as s:
        for t in metadata.sorted_tables:
            print(f'{t.name}\t{s.execute(select(func.count()).select_from(t)).scalar_one()}')
        for d in ('in', 'out'):
            total = s.execute(select(func.coalesce(func.sum(transactions.c.amount), 0)).where(transactions.c.direction == d)).scalar_one()
            print(f'transactions_{d}_sum\t{total}')
elif a.command == 'verify-files':
    # 첨부 원본 확인: DB의 모든 파일이 UPLOAD_DIR에 있고 SHA-256이 같은지, 미리보기가 있는지, DB에 없는 파일은 없는지
    problems, known = 0, set()
    with Session() as s:
        rows = s.execute(select(files.c.id, files.c.sha256, files.c.storage_key, files.c.mime)).all()
    for f in rows:
        known.update({f.storage_key, f.storage_key + '.jpg'})
        path = UPLOAD / f.storage_key
        if not path.is_file():
            print(f'없음\tfile {f.id}\t{path}')
            problems += 1
            continue
        h = hashlib.sha256()
        with path.open('rb') as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b''):
                h.update(chunk)
        if h.hexdigest() != f.sha256:
            print(f'내용 다름\tfile {f.id}\t{path}')
            problems += 1
        if f.mime.startswith('image/') and not (UPLOAD / (f.storage_key + '.jpg')).is_file():
            print(f'미리보기 없음\tfile {f.id}')  # 원본은 있으므로 문제로 세지 않음
    extra = [p.name for p in UPLOAD.iterdir() if p.is_file() and p.name not in known]
    for name in extra[:50]:
        print(f'DB에 없는 파일\t{name}')
    print(f'파일 {len(rows)}개 확인 · 문제 {problems}개 · DB에 없는 파일 {len(extra)}개 ({UPLOAD})')
    sys.exit(1 if problems else 0)
elif a.command == 'sign-out-all':
    with Session.begin() as s:
        print('로그인 세션', s.execute(delete(sessions)).rowcount, '개 삭제')
else:
    if not a.username:
        p.error('--username required')
    with Session.begin() as s:
        u = s.execute(select(users).where(users.c.username == a.username)).mappings().first()
        if not u:
            raise SystemExit('사용자 없음')
        s.execute(update(users).where(users.c.id == u['id']).values(active=False))
        s.execute(delete(sessions).where(sessions.c.user_id == u['id']))
    print('완료 (다시 들어오려면 허용 목록에서도 빼세요)')
