import time, urllib.parse
import os, re, secrets, hashlib, hmac, json, io, calendar, uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException, Request, Response, UploadFile, File, Form
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, insert, update, func, and_
from sqlalchemy.exc import IntegrityError
from PIL import Image, ImageOps
from . import db
from . import nuni_auth as nuni
from .db import *
from .imports import parse_workbook
ROOT=Path(__file__).parent
UPLOAD=Path(os.getenv('UPLOAD_DIR','private_uploads')).resolve(); UPLOAD.mkdir(parents=True,exist_ok=True)
SECURE=os.getenv('COOKIE_SECURE','true').lower()=='true'
ORIGIN=os.getenv('PUBLIC_ORIGIN','').rstrip('/')
MAX_FILE=20*1024*1024
TODAY=lambda: datetime.now(ZoneInfo('Asia/Seoul')).date()

def password_hash(p,salt=None):
 salt=salt or secrets.token_hex(16); return salt+':'+hashlib.scrypt(p.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex()
def digest(s): return hashlib.sha256(s.encode()).hexdigest()
def fail(msg,status=400): raise HTTPException(status,msg)
def conn():
 with db.Session() as s:
  try: yield s; s.commit()
  except: s.rollback(); raise

def one(s,t,id,lock=False):
 q=select(t).where(t.c.id==id)
 if lock:q=q.with_for_update()
 r=s.execute(q).mappings().first()
 if r is None: fail('해당 기록을 찾을 수 없습니다.',404)
 return dict(r)
def rows(s,q): return [dict(r) for r in s.execute(q).mappings()]
def add(s,t,v): return s.execute(insert(t).values(**v).returning(t.c.id)).scalar_one()
def serial(v): return json.loads(json.dumps(v,default=str,ensure_ascii=False))
def record(s,u,t,id,action,summary,unit=None,changes=None):
 add(s,audit,dict(user_id=u['id'],entity=t,entity_id=id,unit_id=unit,action=action,summary=summary,changes=serial(changes or {})))
def auth(req:Request,s=Depends(conn)):
 token=req.cookies.get('rent_session','')
 if not token: fail('로그인이 필요합니다.',401)
 q=select(users.c.id,users.c.username,users.c.display_name).join(sessions,sessions.c.user_id==users.c.id).where(sessions.c.token_hash==digest(token),sessions.c.expires_at>now(),users.c.active==True)
 r=s.execute(q).mappings().first()
 if not r or nuni.sub_from_username(r['username']) not in nuni.allowed_subs(): fail('로그인이 필요합니다.',401)
 return dict(r)
@asynccontextmanager
async def lifespan(app):
 yield
app=FastAPI(title='NUNI RENT',lifespan=lifespan,docs_url=None,redoc_url=None)
@app.middleware('http')
async def security(req,call_next):
 if req.method not in ('GET','HEAD','OPTIONS'):
  origin=req.headers.get('origin'); expected=ORIGIN or str(req.base_url).rstrip('/')
  if (origin and origin!=expected) or req.headers.get('sec-fetch-site')=='cross-site': return JSONResponse({'detail':'허용되지 않은 요청 출처입니다.'},403)
 r=await call_next(req);r.headers['X-Content-Type-Options']='nosniff';r.headers['X-Frame-Options']='DENY';r.headers['Referrer-Policy']='no-referrer';r.headers['Content-Security-Policy']="default-src 'self'; img-src 'self' blob:; style-src 'self'; script-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'"
 if req.url.path.startswith('/api'):r.headers['Cache-Control']='no-store'
 return r
@app.exception_handler(IntegrityError)
async def conflict(req,exc):return JSONResponse({'detail':'중복된 기록 또는 연결된 데이터가 있습니다.'},409)
@app.get('/healthz')
def healthz(s=Depends(conn)):
 s.execute(select(1));return {'ok':True}
def start_session(s,user_id,response,days=7):
 token=secrets.token_urlsafe(48);add(s,sessions,dict(user_id=user_id,token_hash=digest(token),expires_at=now()+timedelta(days=days)))
 response.set_cookie('rent_session',token,httponly=True,secure=SECURE,samesite='lax',max_age=days*86400,path='/')
def ensure_member(s,sub,nickname=None):
 r=s.execute(select(users).where(users.c.username==nuni.username_for(sub))).mappings().first()
 if r:
  if nickname and nickname!=r['display_name']:s.execute(update(users).where(users.c.id==r['id']).values(display_name=nickname,active=True))
  elif not r['active']:s.execute(update(users).where(users.c.id==r['id']).values(active=True))
  return r['id']
 return add(s,users,dict(username=nuni.username_for(sub),display_name=nickname or '누니 회원',password_hash=nuni.NO_PASSWORD))
def flow_cookie(response,value,age):
 response.set_cookie('rent_oidc',value,httponly=True,secure=SECURE,samesite='lax',max_age=age,path='/auth/nuni')
def home(error=None,member=None):
 q=urllib.parse.urlencode({k:v for k,v in (('error',error),('member',member)) if v});return RedirectResponse('/'+('?'+q if q else ''),303)
@app.get('/api/auth/info')
def auth_info(): return {'login':'nuni-id','configured':nuni.configured(),'emergency':bool(nuni.emergency_secret())}
@app.post('/api/login')
def login_removed(): fail('비밀번호 로그인은 사용하지 않습니다. 카카오(누니 ID)로 로그인하세요.',410)
@app.get('/auth/nuni/login')
def nuni_login(req:Request):
 if not nuni.configured():return home('not_configured')
 cfg=nuni.config();state,nonce,verifier=(secrets.token_urlsafe(24),secrets.token_urlsafe(24),secrets.token_urlsafe(48))
 try:url=nuni.get_client().authorize_url(state,nonce,verifier,force_login=req.cookies.get('rent_relogin')=='1')
 except nuni.NuniError:return home('nuni_unavailable')
 r=RedirectResponse(url,303);flow_cookie(r,nuni.sign_blob(dict(state=state,nonce=nonce,verifier=verifier,exp=time.time()+600),cfg),600)
 r.delete_cookie('rent_relogin',path='/');return r
@app.get('/auth/nuni/callback')
def nuni_callback(req:Request,s=Depends(conn)):
 if not nuni.configured():return home('not_configured')
 cfg=nuni.config();flow=nuni.read_blob(req.cookies.get('rent_oidc'),cfg)
 def done(r):flow_cookie(r,'',0);return r
 err=req.query_params.get('error')
 if err:return done(home('access_denied' if err=='access_denied' else 'nuni_error'))
 code=req.query_params.get('code','');state=req.query_params.get('state','')
 if not flow or not code or not hmac.compare_digest(state,flow['state']):return done(home('state'))
 try:claims=nuni.get_client().exchange(code,flow['verifier'],flow['nonce'])
 except nuni.NuniError as e:
  print('nuni-id login failed:',e.code,e.detail,flush=True);return done(home(e.code))
 if claims['sub'] not in nuni.allowed_subs():
  print('nuni-id login refused: member not on allowlist',flush=True);return done(home('not_allowed',claims['sub']))
 uid=ensure_member(s,claims['sub'],claims['nickname']);r=RedirectResponse('/',303);start_session(s,uid,r)
 r.set_cookie('rent_idt',claims['id_token'],httponly=True,secure=SECURE,samesite='lax',max_age=7*86400,path='/');return done(r)
@app.post('/api/auth/emergency')
def emergency(v:dict,req:Request,response:Response,s=Depends(conn)):
 sec=nuni.emergency_secret()
 if not sec:fail('찾을 수 없습니다.',404)
 if not hmac.compare_digest(str(v.get('secret',''))[:512].encode(),sec.encode()):fail('비상 로그인 실패',401)
 subs=sorted(nuni.allowed_subs())
 if not subs:fail('허용된 회원이 없습니다.',409)
 print('rent emergency login used',flush=True);start_session(s,ensure_member(s,subs[0]),response,days=1);return {'ok':True}
@app.post('/api/logout')
def logout(req:Request,response:Response,s=Depends(conn)):
 from sqlalchemy import delete
 s.execute(delete(sessions).where(sessions.c.token_hash==digest(req.cookies.get('rent_session',''))))
 to='/'
 if nuni.configured() and nuni.config()['logout_sso']:
  try:to=nuni.get_client().end_session_url(req.cookies.get('rent_idt')) or '/'
  except nuni.NuniError:pass
 response.delete_cookie('rent_session',path='/',secure=SECURE,samesite='lax');response.delete_cookie('rent_idt',path='/',secure=SECURE,samesite='lax')
 response.set_cookie('rent_relogin','1',httponly=True,secure=SECURE,samesite='lax',max_age=30*86400,path='/');return {'ok':True,'redirect':to}
@app.get('/api/me')
def me(u=Depends(auth)): return u
@app.get('/api/data')
def data(s=Depends(conn),u=Depends(auth)):
 tables=[properties,units,tenants,leases,renewals,renewal_events,charges,transactions,allocations,utilities,readings,messages,tasks,settlements,legacy]
 d={t.name:rows(s,select(t).order_by(t.c.id.desc())) for t in tables}
 d['files']=rows(s,select(*[c for c in files.c if c.name!='storage_key']).order_by(files.c.id.desc()))
 d['users']=rows(s,select(users.c.id,users.c.display_name).where(users.c.active==True));d['audit']=rows(s,select(audit).order_by(audit.c.id.desc()).limit(1500));return d
# Client input is restricted to explicitly editable fields. Historical tables are append-only.
FIELDS={
 'properties':(properties,'name address note'), 'units':(units,'property_id number floor note'), 'tenants':(tenants,'name phone note'),
 'leases':(leases,'unit_id tenant_id start_date end_date deposit rent fee agreed_total due_day status note'),
 'charges':(charges,'lease_id month due_date amount note'), 'transactions':(transactions,'date direction amount payer category note'),
 'utilities':(utilities,'unit_id kind customer_no meter_no provider note'), 'readings':(readings,'utility_id reading_date value note'),
 'messages':(messages,'unit_id lease_id message_date channel direction body note'), 'tasks':(tasks,'unit_id title kind status due_date cost assigned_to note')}
ENUM={'leases':{'status':['active','ended','planned']},'transactions':{'direction':['in','out']},'utilities':{'kind':['electric','gas','water','other']},'messages':{'channel':['sms','kakao','call','other'],'direction':['in','out','memo']},'tasks':{'status':['open','doing','done']}}
REQUIRED={'properties':['name'],'units':['property_id','number'],'tenants':['name'],'leases':['unit_id','tenant_id','status'],'charges':['lease_id','month','amount'],'transactions':['date','direction','amount'],'utilities':['unit_id','kind'],'readings':['utility_id','reading_date','value'],'messages':['unit_id','message_date','channel','direction','body'],'tasks':['unit_id','title','kind','status']}
def clean(t,allowed,v):
 out={}
 for k in allowed.split():
  if k not in v: continue
  c=t.c[k];x=v[k]
  if x is None or x=='':
   if c.nullable:out[k]=None;continue
   if isinstance(c.type,(String,Text)):out[k]='';continue
   fail(k+' 값이 필요합니다.')
  try:
   if isinstance(c.type,Date):x=date.fromisoformat(str(x))
   elif isinstance(c.type,Integer):
    if isinstance(x,bool) or not re.fullmatch(r'-?\d+',str(x)):raise ValueError()
    x=int(x)
    if x<0 or x>10**12:raise ValueError()
   elif isinstance(c.type,(String,Text)):
    x=str(x).strip()
    if len(x)>(getattr(c.type,'length',None) or 20000):raise ValueError()
  except (ValueError,TypeError):fail(k+' 입력 형식이 올바르지 않습니다.')
  out[k]=x
 return out

def unit_for(s,name,v):
 if name=='units':return v.get('id')
 if 'unit_id' in v:return v['unit_id']
 if v.get('lease_id'):return one(s,leases,v['lease_id'])['unit_id']
 if v.get('utility_id'):return one(s,utilities,v['utility_id'])['unit_id']
 return None

def validate(s,name,v,id=None):
 for k in REQUIRED.get(name,[]):
  if v.get(k) is None or v.get(k)=='':fail(k+' 값이 필요합니다.')
 for k,opts in ENUM.get(name,{}).items():
  if v.get(k) not in opts:fail(k+' 값이 올바르지 않습니다.')
 if name=='leases':
  if v.get('start_date') and v.get('end_date') and v['start_date']>v['end_date']:fail('만기일은 시작일 이후여야 합니다.')
  if v.get('due_day') is not None and not 1<=v['due_day']<=31:fail('납부일은 1~31일입니다.')
  if v.get('status')=='active':
   one(s,units,v['unit_id'],True)
   q=select(leases.c.id).where(leases.c.unit_id==v['unit_id'],leases.c.status=='active')
   if id:q=q.where(leases.c.id!=id)
   if s.execute(q).first():fail('호실에 이미 활성 계약이 있습니다.',409)
 if name=='charges':
  try:date.fromisoformat(v['month']+'-01')
  except:fail('청구월은 YYYY-MM 형식입니다.')
  paid=s.execute(select(func.coalesce(func.sum(allocations.c.amount),0)).where(allocations.c.charge_id==id)).scalar_one() if id else 0
  if v['amount']<paid:fail('이미 수납된 금액보다 작게 수정할 수 없습니다.')
 if name=='transactions':
  if v['amount']<=0:fail('거래금액은 양수로 입력하세요.')
  if id and s.execute(select(allocations.c.id).where(allocations.c.transaction_id==id)).first():fail('배분된 거래는 수정할 수 없습니다.')
 if name=='messages' and v.get('lease_id') and one(s,leases,v['lease_id'])['unit_id']!=v['unit_id']:fail('계약과 호실이 일치하지 않습니다.')

def save_entity(s,u,name,v,id=None):
 if name not in FIELDS:fail('지원하지 않는 항목입니다.',404)
 t,allowed=FIELDS[name];patch=clean(t,allowed,v);old=one(s,t,id,True) if id else {};merged={**old,**patch}
 if id and name in ('units','leases','charges','readings'):
  for key in ('property_id','unit_id','tenant_id','lease_id','utility_id','month'):
   if key in patch and patch[key]!=old.get(key):fail('기존 기록의 연결 정보는 변경할 수 없습니다.')
 validate(s,name,merged,id)
 if id:s.execute(update(t).where(t.c.id==id).values(**patch,updated_at=now()))
 else:
  if name=='messages':patch['user_id']=u['id']
  id=add(s,t,patch)
 merged['id']=id;record(s,u,name,id,'update' if old else 'create',('수정' if old else '등록')+' · '+name,unit_for(s,name,merged),{'before':{k:old.get(k) for k in patch} if old else {},'after':patch});return {'id':id}
@app.post('/api/items/{name}')
def create(name:str,v:dict,s=Depends(conn),u=Depends(auth)):return save_entity(s,u,name,v)
@app.put('/api/items/{name}/{id}')
def edit(name:str,id:int,v:dict,s=Depends(conn),u=Depends(auth)):return save_entity(s,u,name,v,id)
INTENTS=['unknown','thinking','renew','leave'];STAGES=['open','negotiating','agreed','leave_planned','closed']
@app.post('/api/renewals')
def renewal(v:dict,s=Depends(conn),u=Depends(auth)):
 x=clean(renewals,'lease_id intent stage contact_date next_date proposed_deposit proposed_rent proposed_fee note assigned_to',v)
 if not x.get('lease_id') or x.get('intent') not in INTENTS or x.get('stage') not in STAGES:fail('계약 및 갱신 상태를 확인하세요.')
 l=one(s,leases,x['lease_id'],True); old=s.execute(select(renewals).where(renewals.c.lease_id==l['id'])).mappings().first()
 if old and old['stage']=='closed':fail('이미 종료된 갱신입니다.')
 if x['stage']=='closed':fail('종료는 갱신 확정 또는 퇴실 처리 기능을 이용하세요.')
 if old:
  id=old['id'];s.execute(update(renewals).where(renewals.c.id==id).values(**x,updated_at=now()))
 else:id=add(s,renewals,x)
 add(s,renewal_events,dict(renewal_id=id,event_date=x.get('contact_date') or TODAY(),intent=x['intent'],stage=x['stage'],note=x.get('note',''),user_id=u['id']))
 record(s,u,'renewals',id,'record','갱신 의사 기록',l['unit_id'],x);return {'id':id}
@app.post('/api/renewals/{id}/confirm')
def confirm(id:int,v:dict,s=Depends(conn),u=Depends(auth)):
 r=one(s,renewals,id,True);l=one(s,leases,r['lease_id'],True)
 if r['stage']=='closed' or l['status']!='active' or r['intent']!='renew':fail('갱신 희망 상태의 활성 계약만 확정할 수 있습니다.')
 x=clean(leases,'start_date end_date deposit rent fee agreed_total due_day note',v)
 if not x.get('start_date') or not x.get('end_date') or l.get('end_date') and x['start_date']<=l['end_date']:fail('새 계약 기간을 확인하세요. 기존 계약 종료일 이후부터 시작해야 합니다.')
 if x['start_date']<=TODAY() and v.get('activate_now') is not True:fail('이미 시작된 계약은 즉시 활성화 여부를 확인하세요.')
 status='active' if x['start_date']<=TODAY() else 'planned'
 x.update(unit_id=l['unit_id'],tenant_id=l['tenant_id'],previous_lease_id=l['id'],status=status)
 if status=='active':s.execute(update(leases).where(leases.c.id==l['id']).values(status='ended',updated_at=now()))
 validate(s,'leases',x);new=add(s,leases,x)
 s.execute(update(renewals).where(renewals.c.id==id).values(stage='closed',updated_at=now()))
 add(s,renewal_events,dict(renewal_id=id,event_date=TODAY(),intent='renew',stage='closed',note='갱신 계약 생성',user_id=u['id']))
 record(s,u,'leases',new,'renew','갱신 계약 생성',l['unit_id'],x);return {'id':new}
@app.post('/api/leases/{id}/activate')
def activate(id:int,s=Depends(conn),u=Depends(auth)):
 l=one(s,leases,id,True);one(s,units,l['unit_id'],True)
 if l['status']!='planned' or not l['start_date'] or l['start_date']>TODAY():fail('시작일이 도래한 예정 계약만 활성화할 수 있습니다.')
 if l['previous_lease_id']:
  old=one(s,leases,l['previous_lease_id'],True)
  if old['status']=='active':s.execute(update(leases).where(leases.c.id==old['id']).values(status='ended',updated_at=now()))
 validate(s,'leases',{**l,'status':'active'},id);s.execute(update(leases).where(leases.c.id==id).values(status='active',updated_at=now()));record(s,u,'leases',id,'activate','예정 계약 활성화',l['unit_id']);return {'ok':True}
@app.post('/api/charges/generate')
def generate(v:dict,s=Depends(conn),u=Depends(auth)):
 try:month=str(v['month']);first=date.fromisoformat(month+'-01');last=first.replace(day=calendar.monthrange(first.year,first.month)[1])
 except:fail('청구월을 확인하세요.')
 made=0;skipped=[]
 for l in rows(s,select(leases).where(leases.c.status=='active')):
  one(s,leases,l['id'],True)
  if not l['start_date'] or not l['end_date'] or not l['due_day'] or l['start_date']>first or l['end_date']<last:skipped.append(l['id']);continue
  amount=l['agreed_total'] if l['agreed_total'] is not None else (l['rent']+l['fee'] if l['rent'] is not None and l['fee'] is not None else None)
  if amount is None:skipped.append(l['id']);continue
  if s.execute(select(charges.c.id).where(charges.c.lease_id==l['id'],charges.c.month==month)).first():continue
  id=add(s,charges,dict(lease_id=l['id'],month=month,due_date=first.replace(day=min(l['due_day'],last.day)),amount=amount,note='월 청구 생성'));record(s,u,'charges',id,'create','월 청구 생성',l['unit_id']);made+=1
 return {'created':made,'review':skipped}
@app.post('/api/allocations')
def allocate(v:dict,s=Depends(conn),u=Depends(auth)):
 x=clean(allocations,'transaction_id charge_id amount',v)
 if not all(x.get(k) for k in ('transaction_id','charge_id','amount')):fail('입금과 청구 및 배분액을 입력하세요.')
 tx=one(s,transactions,x['transaction_id'],True);ch=one(s,charges,x['charge_id'],True)
 def total(k,id):return s.execute(select(func.coalesce(func.sum(allocations.c.amount),0)).where(allocations.c[k]==id)).scalar_one()
 if tx['direction']!='in' or total('transaction_id',tx['id'])+x['amount']>tx['amount'] or total('charge_id',ch['id'])+x['amount']>ch['amount']:fail('입금 잔액 또는 청구 잔액을 초과합니다.')
 old=s.execute(select(allocations).where(allocations.c.transaction_id==tx['id'],allocations.c.charge_id==ch['id'])).mappings().first()
 if old:id=old['id'];s.execute(update(allocations).where(allocations.c.id==id).values(amount=old['amount']+x['amount'],updated_at=now()))
 else:id=add(s,allocations,x)
 record(s,u,'allocations',id,'allocate','입금 수납 배분',one(s,leases,ch['lease_id'])['unit_id'],x);return {'id':id}
@app.post('/api/allocations/{id}/reverse')
def reverse_allocation(id:int,s=Depends(conn),u=Depends(auth)):
 from sqlalchemy import delete
 a=one(s,allocations,id);one(s,transactions,a['transaction_id'],True);ch=one(s,charges,a['charge_id'],True);a=one(s,allocations,id,True)
 s.execute(delete(allocations).where(allocations.c.id==id));record(s,u,'allocations',id,'reverse','수납 연결 취소',one(s,leases,ch['lease_id'])['unit_id'],a);return {'ok':True}
@app.post('/api/settlements')
def settle(v:dict,s=Depends(conn),u=Depends(auth)):
 x=clean(settlements,'lease_id move_date deposit status note',v)
 if not x.get('lease_id') or not x.get('move_date') or x.get('deposit') is None:fail('계약, 퇴실일, 보증금을 입력하세요.')
 l=one(s,leases,x['lease_id'],True);items=v.get('items',[])
 if not isinstance(items,list) or len(items)>50:fail('정산 항목 오류')
 result=[]
 for i in items:
  if not isinstance(i,dict) or i.get('type') not in ('deduct','add') or not str(i.get('label','')).strip():fail('정산 항목을 확인하세요.')
  try: amount=int(str(i['amount']));assert 0<=amount<=10**12
  except:fail('정산 금액은 0 이상의 정수입니다.')
  result.append(dict(label=str(i['label'])[:120],amount=amount,type=i['type']))
 x['items']=result;x['refund']=x['deposit']+sum(i['amount']*(1 if i['type']=='add' else -1) for i in result);x['status']='draft'
 id=add(s,settlements,x);record(s,u,'settlements',id,'create','퇴실 정산 초안',l['unit_id'],x);return {'id':id,'refund':x['refund']}
@app.post('/api/settlements/{id}/finalize')
def finalize(id:int,s=Depends(conn),u=Depends(auth)):
 r=one(s,settlements,id,True);l=one(s,leases,r['lease_id'],True)
 if r['status']!='draft':fail('이미 확정된 정산입니다.')
 if s.execute(select(settlements.c.id).where(settlements.c.lease_id==l['id'],settlements.c.status=='final')).first():fail('이미 확정된 정산이 있는 계약입니다.')
 if r['move_date']>TODAY():fail('퇴실일이 도래한 후 확정하세요.')
 s.execute(update(settlements).where(settlements.c.id==id).values(status='final',updated_at=now()));s.execute(update(leases).where(leases.c.id==l['id']).values(status='ended',updated_at=now()))
 r0=s.execute(select(renewals).where(renewals.c.lease_id==l['id'],renewals.c.stage!='closed')).mappings().first()
 if r0:
  s.execute(update(renewals).where(renewals.c.id==r0['id']).values(stage='closed',updated_at=now()));add(s,renewal_events,dict(renewal_id=r0['id'],event_date=TODAY(),intent=r0['intent'],stage='closed',note='퇴실 정산으로 종료',user_id=u['id']))
 record(s,u,'settlements',id,'finalize','정산 확정 및 계약 종료 (송금 별도 확인)',l['unit_id']);return {'ok':True}

@app.post('/api/files')
async def upload(unit_id:int=Form(...),kind:str=Form('photo'),title:str=Form(...),category:str=Form(''),purpose:str=Form(''),captured_at:str=Form(''),lease_id:str=Form(''),reading_id:str=Form(''),task_id:str=Form(''),note:str=Form(''),file:UploadFile=File(...),s=Depends(conn),u=Depends(auth)):
 one(s,units,unit_id)
 if kind not in ('photo','document'):fail('파일 유형을 확인하세요.')
 ids={}
 for k,raw,t in [('lease_id',lease_id,leases),('reading_id',reading_id,readings),('task_id',task_id,tasks)]:
  if not raw:continue
  try:id=int(raw)
  except:fail('연결 기록 오류')
  linked=one(s,t,id);linked_unit=one(s,utilities,linked['utility_id'])['unit_id'] if k=='reading_id' else linked['unit_id']
  if linked_unit!=unit_id:fail('호실과 연결 기록이 일치하지 않습니다.')
  ids[k]=id
 raw=await file.read(MAX_FILE+1)
 if not raw or len(raw)>MAX_FILE:fail('파일은 20MB 이하만 등록할 수 있습니다.')
 key=uuid.uuid4().hex;mime=None;source='unknown';thumb=None
 if captured_at:
  try: captured_at=datetime.fromisoformat(captured_at).isoformat();source='manual'
  except:fail('촬영일 형식 오류')
 if raw[:5]==b'%PDF-' and kind=='document':mime='application/pdf'
 else:
  try:
   with Image.open(io.BytesIO(raw)) as im:
    if im.format not in ('JPEG','PNG','WEBP'):raise ValueError()
    if im.width*im.height>50_000_000:raise ValueError()
    mime=Image.MIME[im.format];exif=im.getexif();val=exif.get(36867) or exif.get_ifd(34665).get(36867)
    if not captured_at and val:
     try:captured_at=datetime.strptime(str(val),'%Y:%m:%d %H:%M:%S').isoformat();source='exif'
     except ValueError:pass
    pic=ImageOps.exif_transpose(im);pic.thumbnail((640,640));buf=io.BytesIO();pic.convert('RGB').save(buf,'JPEG',quality=82);thumb=buf.getvalue()
  except Exception:fail('지원하는 이미지(JPG, PNG, WebP) 또는 PDF만 업로드하세요.')
 if kind=='photo' and not mime.startswith('image/'):fail('사진은 이미지 파일만 가능합니다.')
 if not title.strip() or len(title)>200 or len(note)>20000 or len(category)>80 or len(purpose)>80:fail('제목 및 설명 길이를 확인하세요.')
 try:
  (UPLOAD/key).write_bytes(raw)
  if thumb:(UPLOAD/(key+'.jpg')).write_bytes(thumb)
  id=add(s,files,dict(unit_id=unit_id,kind=kind,title=title,category=category,purpose=purpose,captured_at=captured_at or None,capture_source=source,note=note,storage_key=key,mime=mime,size=len(raw),user_id=u['id'],**ids));record(s,u,'files',id,'create','사진/문서 등록: '+title,unit_id);s.commit()
 except Exception:
  (UPLOAD/key).unlink(missing_ok=True);(UPLOAD/(key+'.jpg')).unlink(missing_ok=True);raise
 return {'id':id}
@app.get('/api/files/{id}/content')
def download(id:int,thumb:bool=False,s=Depends(conn),u=Depends(auth)):
 r=one(s,files,id);path=UPLOAD/(r['storage_key']+('.jpg' if thumb else ''))
 if not path.is_file():fail('파일을 찾을 수 없습니다.',404)
 return FileResponse(path,media_type='image/jpeg' if thumb else r['mime'],filename=None if thumb else r['title']+({'image/jpeg':'.jpg','image/png':'.png','image/webp':'.webp','application/pdf':'.pdf'}.get(r['mime'],'')),headers={'Cache-Control':'no-store'})
@app.put('/api/files/{id}/metadata')
def file_edit(id:int,v:dict,s=Depends(conn),u=Depends(auth)):
 r=one(s,files,id,True);x=clean(files,'title category purpose captured_at note',v)
 if 'captured_at' in x:
  if x['captured_at']:
   try:x['captured_at']=datetime.fromisoformat(x['captured_at']).isoformat();x['capture_source']='manual'
   except:fail('촬영일 오류')
  else:x['capture_source']='unknown'
 s.execute(update(files).where(files.c.id==id).values(**x,updated_at=now()));record(s,u,'files',id,'update','사진 정보 수정',r['unit_id'],{'before':{k:r.get(k) for k in x},'after':x});return {'ok':True}
@app.post('/api/import')
async def import_xlsx(kind:str=Form(...),mode:str=Form('preview'),property_id:str=Form(''),sheet:str=Form(''),file:UploadFile=File(...),s=Depends(conn),u=Depends(auth)):
 raw=await file.read(MAX_FILE+1)
 if len(raw)>MAX_FILE:fail('파일 크기 초과')
 try:d=parse_workbook(raw,kind,sheet or None)
 except Exception:fail('엑셀 형식 또는 시트 이름을 확인하세요.')
 if mode=='preview':return d
 if mode!='commit':fail('가져오기 유형 오류')
 try:pid=int(property_id)
 except:fail('건물을 선택하세요.')
 one(s,properties,pid,True);created=0;skipped=0
 for r in d['rows']:
  key=digest(str(pid)+r['key'])
  if s.execute(select(legacy.c.id).where(legacy.c.source_key==key)).first():skipped+=1;continue
  unit=s.execute(select(units).where(units.c.property_id==pid,units.c.number==r['room'])).mappings().first()
  if not unit and kind=='rent' and not r.get('reference_only'):
   uid=add(s,units,dict(property_id=pid,number=r['room'],floor='지하' if r['room'].startswith('B') else r['room'][:-2],note=''))
  else:uid=unit['id'] if unit else None
  if kind=='rent' and not r.get('reference_only') and not s.execute(select(leases.c.id).where(leases.c.unit_id==uid,leases.c.status=='active')).first():
   tid=add(s,tenants,dict(name=r['tenant'],phone=r['phone'],note=''))
   x={k:r[k] for k in ('deposit','rent','fee','agreed_total','start_date','end_date')};x=clean(leases,'deposit rent fee agreed_total start_date end_date',x)
   lid=add(s,leases,dict(unit_id=uid,tenant_id=tid,status='active',note='엑셀 최신 장부 후보: 실제 계약 상태·날짜·납부일 확인 필요',**x));record(s,u,'leases',lid,'import','장부 계약 가져오기 (검토 필요)',uid)
  id=add(s,legacy,dict(unit_id=uid,source=kind,sheet=d['sheet'],row_number=r['row'],payload=r,source_key=key));record(s,u,'legacy',id,'import','엑셀 원본 참고 기록',uid);created+=1
 return {'created':created,'skipped':skipped}
@app.post('/api/bank-import')
async def bank_import(file:UploadFile=File(...),s=Depends(conn),u=Depends(auth)):
 import csv
 raw=await file.read(MAX_FILE+1)
 if len(raw)>MAX_FILE:fail('파일 크기 초과')
 try:
  try:txt=raw.decode('utf-8-sig')
  except UnicodeDecodeError:txt=raw.decode('cp949')
  reader=csv.DictReader(io.StringIO(txt)); required={'날짜','구분','금액','입금자','분류','비고'}
  if not required.issubset(set(reader.fieldnames or [])):fail('CSV 헤더를 확인하세요.')
  parsed=[]
  for i,r in enumerate(reader,2):
   if i>10002:fail('최대 10000건입니다.')
   direction={'입금':'in','출금':'out'}.get(r['구분'].strip())
   x=clean(transactions,'date direction amount payer category note',dict(date=r['날짜'].strip(),direction=direction,amount=r['금액'].replace(',','').strip(),payer=r['입금자'],category=r['분류'],note=r['비고']))
   validate(s,'transactions',x)
   key=digest('bank:'+ (r.get('거래번호') or json.dumps(serial(x),ensure_ascii=False,sort_keys=True)))
   parsed.append((x,key))
 except HTTPException:raise
 except Exception:fail('CSV 형식 오류')
 made=skipped=0
 for x,key in parsed:
  if s.execute(select(transactions.c.id).where(transactions.c.source_key==key)).first():skipped+=1;continue
  id=add(s,transactions,{**x,'source_key':key});record(s,u,'transactions',id,'import','은행 CSV 거래 등록');made+=1
 return {'created':made,'skipped':skipped}
@app.get('/api/export')
def export(s=Depends(conn),u=Depends(auth)):
 d=data(s,u);return JSONResponse(serial(d),headers={'Content-Disposition':'attachment; filename="nuni-rent-data.json"'})
@app.get('/')
def index():return FileResponse(ROOT/'static/index.html',headers={'Cache-Control':'no-cache'})
app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
