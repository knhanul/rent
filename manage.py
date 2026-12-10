import argparse
from sqlalchemy import select,update,delete
from app.db import metadata,engine,Session,users,sessions
p=argparse.ArgumentParser(description='로그인은 누니 ID(카카오)입니다. 접속 허용 목록은 .env 의 RENT_ALLOWED_NUNI_SUBS (DEPLOY.md 참고).')
p.add_argument('command',choices=['init-db','list-users','disable-user','sign-out-all']);p.add_argument('--username',help='disable-user: list-users 에 나온 아이디(nuni:<회원ID>)');a=p.parse_args()
if a.command=='init-db':metadata.create_all(engine);print('DB 초기화 완료')
elif a.command=='list-users':
 with Session() as s:
  for u in s.execute(select(users.c.username,users.c.display_name,users.c.active)).all():print(u.username,u.display_name,'사용중' if u.active else '비활성')
elif a.command=='sign-out-all':
 with Session.begin() as s:print('로그인 세션',s.execute(delete(sessions)).rowcount,'개 삭제')
else:
 if not a.username:p.error('--username required')
 with Session.begin() as s:
  u=s.execute(select(users).where(users.c.username==a.username)).mappings().first()
  if not u:raise SystemExit('사용자 없음')
  s.execute(update(users).where(users.c.id==u['id']).values(active=False));s.execute(delete(sessions).where(sessions.c.user_id==u['id']))
 print('완료 (다시 들어오려면 허용 목록에서도 빼세요)' )
