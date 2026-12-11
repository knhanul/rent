"""운영 명령. 로그인은 누니 ID(카카오)이며 접속 허용 목록은 .env 의 RENT_ALLOWED_NUNI_SUBS (DEPLOY.md 참고)."""
import argparse
import sys

from sqlalchemy import delete, select, update

from app.db import Session, init_db, reset_db, sessions, users

RESET_PHRASE = 'DELETE ALL RENT DATA'

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('command', choices=['init-db', 'reset-db', 'list-users', 'disable-user', 'sign-out-all'])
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
