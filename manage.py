import argparse,getpass
from sqlalchemy import select,update
from app.db import metadata,engine,Session,users,sessions
from app.main import password_hash,add
p=argparse.ArgumentParser();p.add_argument('command',choices=['init-db','add-user','reset-password','disable-user']);p.add_argument('--username');p.add_argument('--display-name');a=p.parse_args()
if a.command=='init-db':metadata.create_all(engine);print('DB 초기화 완료')
else:
 if not a.username: p.error('--username required')
 with Session.begin() as s:
  u=s.execute(select(users).where(users.c.username==a.username)).mappings().first()
  if a.command=='disable-user':
   if not u:raise SystemExit('사용자 없음')
   s.execute(update(users).where(users.c.id==u['id']).values(active=False))
  else:
   pw=getpass.getpass('비밀번호 (12자 이상): ')
   if len(pw)<12 or pw!=getpass.getpass('재입력: '):raise SystemExit('비밀번호 불일치 또는 길이 부족')
   if a.command=='add-user':
    if u:raise SystemExit('이미 있는 사용자')
    add(s,users,dict(username=a.username,display_name=a.display_name or a.username,password_hash=password_hash(pw)))
   else:
    if not u:raise SystemExit('사용자 없음')
    s.execute(update(users).where(users.c.id==u['id']).values(password_hash=password_hash(pw)))
  if u:
   from sqlalchemy import delete
   s.execute(delete(sessions).where(sessions.c.user_id==u['id']))
 print('완료')
