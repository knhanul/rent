"""Run with pytest. Isolated SQLite is a fast contract test, not a PostgreSQL integration test."""
import os,tempfile,io
from pathlib import Path
from datetime import date,timedelta
SUB_A='01a0dff1-0842-7fa3-a626-459e980ce819';SUB_B='22222222-2222-4222-8222-222222222222';SUB_X='33333333-3333-4333-8333-333333333333'
_tmp=tempfile.TemporaryDirectory()
os.environ.update(DATABASE_URL='sqlite:///'+str(Path(_tmp.name)/'test.db'),ALLOW_SQLITE_TEST='1',COOKIE_SECURE='false',PUBLIC_ORIGIN='http://testserver',UPLOAD_DIR=str(Path(_tmp.name)/'files'),NUNI_ID_CLIENT_ID='nuni-rent-web',NUNI_ID_CLIENT_SECRET='s'*40,RENT_ALLOWED_NUNI_SUBS=SUB_A+','+SUB_B)
from fastapi.testclient import TestClient
from PIL import Image
from openpyxl import Workbook
from app import db
from app.main import app,password_hash,add,TODAY
from app import nuni_auth as nuni
from app.imports import parse_workbook


class FakeClient:
 def __init__(s,sub,nick=None):s.sub=sub;s.nick=nick;s.n=None
 def authorize_url(s,state,nonce,verifier,force_login=False):s.n=(state,nonce,verifier);return 'https://id.nuni.co.kr/oauth/authorize?state='+state
 def exchange(s,code,verifier,nonce):
  assert (verifier,nonce)==(s.n[2],s.n[1]);return dict(sub=s.sub,nickname=s.nick,id_token='idt')
 def end_session_url(s,hint):return 'https://id.nuni.co.kr/oauth/end_session?hint='+str(hint)
def kakao_login(sub,nick=None):
 cl=FakeClient(sub,nick);nuni._client=cl;c=TestClient(app,follow_redirects=False)
 r=c.get('/auth/nuni/login');assert r.status_code==303 and r.headers['location'].startswith('https://id.nuni.co.kr/');
 r=c.get('/auth/nuni/callback?code=abc&state='+cl.n[0]);return c,r

def test_workflow():
 db.metadata.create_all(db.engine)
 c,r=kakao_login(SUB_A,'관리자 A');assert r.status_code==303 and r.headers['location']=='/';c.follow_redirects=True
 assert c.get('/api/me').json()['display_name']=='관리자 A'
 assert c.post('/api/login',json={'username':'x','password':'y'}).status_code==410
 assert 'samesite=lax' in r.headers['set-cookie'].lower()
 c2c=TestClient(app);assert c2c.get('/api/data').status_code==401
 assert c.post('/api/items/properties',headers={'Origin':'https://foreign.invalid'},json={'name':'test'}).status_code==403
 def post(path,obj):
  r=c.post('/api'+path,json=obj);assert r.status_code==200,(path,r.text);return r.json()
 p=post('/items/properties',{'name':'테스트건물'})['id'];u=post('/items/units',{'property_id':p,'number':'101'})['id'];t=post('/items/tenants',{'name':'테스트 세입자'})['id'];today=TODAY();end=today+timedelta(days=100)
 l=post('/items/leases',{'unit_id':u,'tenant_id':t,'start_date':str(today-timedelta(days=500)),'end_date':str(end),'deposit':5000000,'rent':500000,'fee':50000,'due_day':10,'status':'active'})['id']
 assert c.post('/api/items/leases',json={'unit_id':u,'tenant_id':t,'status':'active'}).status_code==409
 r=post('/renewals',{'lease_id':l,'intent':'thinking','stage':'open','contact_date':str(today),'note':'검토 중'})['id'];post('/renewals',{'lease_id':l,'intent':'renew','stage':'agreed','contact_date':str(today),'note':'갱신 희망'})
 new=post('/renewals/'+str(r)+'/confirm',{'start_date':str(end+timedelta(days=1)),'end_date':str(end+timedelta(days=366)),'deposit':5000000,'rent':520000,'fee':50000,'due_day':10})['id']
 month=today.strftime('%Y-%m');assert post('/charges/generate',{'month':month})['created']==1;assert post('/charges/generate',{'month':month})['created']==0
 data=c.get('/api/data').json();ch=data['charges'][0]['id'];assert len(data['renewal_events'])==3;assert next(x for x in data['leases'] if x['id']==new)['status']=='planned'
 tx=post('/items/transactions',{'date':str(today),'direction':'in','amount':550000,'payer':'테스트 세입자'})['id'];post('/allocations',{'transaction_id':tx,'charge_id':ch,'amount':200000});post('/allocations',{'transaction_id':tx,'charge_id':ch,'amount':350000});assert c.post('/api/allocations',json={'transaction_id':tx,'charge_id':ch,'amount':1}).status_code==400
 util=post('/items/utilities',{'unit_id':u,'kind':'gas','customer_no':'TEST'})['id'];rd=post('/items/readings',{'utility_id':util,'reading_date':str(today),'value':'123.4'})['id']
 buf=io.BytesIO();im=Image.new('RGB',(40,30),'white');exif=im.getexif();exif[36867]='2025:01:02 03:04:05';im.save(buf,'JPEG',exif=exif);resp=c.post('/api/files',data={'unit_id':u,'title':'계량기','reading_id':rd},files={'file':('meter.jpg',buf.getvalue(),'image/jpeg')});assert resp.status_code==200,resp.text;fid=resp.json()['id'];assert c.get(f'/api/files/{fid}/content?thumb=true').status_code==200;assert TestClient(app).get(f'/api/files/{fid}/content').status_code==401
 d=c.get('/api/data').json();assert d['files'][0]['captured_at']=='2025-01-02T03:04:05';assert d['files'][0]['capture_source']=='exif';assert 'storage_key' not in d['files'][0]
 post('/items/messages',{'unit_id':u,'lease_id':l,'message_date':str(today),'channel':'sms','direction':'in','body':'수리 요청'});post('/items/tasks',{'unit_id':u,'title':'점검','kind':'점검','status':'open'})
 st=post('/settlements',{'lease_id':l,'move_date':str(today),'deposit':5000000,'items':[{'label':'전기','type':'deduct','amount':10000}]});assert st['refund']==4990000;post('/settlements/'+str(st['id'])+'/finalize',{})
 c2,_r=kakao_login(SUB_B);c2.follow_redirects=True;assert c2.get('/api/data').json()['units'][0]['number']=='101'
 assert c.get('/api/export').status_code==200;lo=c.post('/api/logout');assert lo.status_code==200 and lo.json()['redirect'].startswith('https://id.nuni.co.kr/oauth/end_session');assert c.get('/api/data').status_code==401

def test_excel_parser():
 w=Workbook();s=w.active;s.title='2026월세';s.append(['호실','세입자','전화번호','보증금','월세','관리비','합계','청소비','입주일','만기일']);s.append([101,'테스트','010-0000-0000',1000000,None,None,500000,0,'2026-01-01','2027-02-30']);b=io.BytesIO();w.save(b);r=parse_workbook(b.getvalue(),'rent')['rows'][0];assert r['room']=='101';assert r['end_date'] is None;assert r['agreed_total']==500000;assert len(r['warnings'])==2


def test_access_policy_and_errors():
 # 허용 목록에 없는 회원은 거절(+회원 ID 안내), 세션 없음
 c,r=kakao_login(SUB_X);assert r.status_code==303 and 'error=not_allowed' in r.headers['location'] and SUB_X in r.headers['location']
 assert c.get('/api/data').status_code==401
 # 취소/잘못된 state/흐름 쿠키 없음
 c=TestClient(app,follow_redirects=False)
 assert c.get('/auth/nuni/callback?error=access_denied').headers['location']=='/?error=access_denied'
 assert c.get('/auth/nuni/callback?code=a&state=b').headers['location']=='/?error=state'
 # 허용 목록에서 빼면 기존 세션도 즉시 무효
 c,_=kakao_login(SUB_B);c.follow_redirects=True;assert c.get('/api/me').status_code==200
 os.environ['RENT_ALLOWED_NUNI_SUBS']=SUB_A;assert c.get('/api/me').status_code==401;os.environ['RENT_ALLOWED_NUNI_SUBS']=SUB_A+','+SUB_B
 # 비상 로그인은 기본 꺼짐
 c=TestClient(app);assert c.post('/api/auth/emergency',json={'secret':'x'}).status_code==404
 os.environ['RENT_EMERGENCY_LOGIN_SECRET']='k'*30
 assert c.post('/api/auth/emergency',json={'secret':'bad'}).status_code==401
 assert c.post('/api/auth/emergency',json={'secret':'k'*30}).status_code==200 and c.get('/api/me').status_code==200
 del os.environ['RENT_EMERGENCY_LOGIN_SECRET']

def test_id_token_verification():
 import json,base64,time
 from cryptography.hazmat.primitives.asymmetric import rsa,padding
 from cryptography.hazmat.primitives import hashes
 key=rsa.generate_private_key(public_exponent=65537,key_size=2048);pub=key.public_key().public_numbers()
 u=lambda b:base64.urlsafe_b64encode(b).rstrip(b'=').decode();i2b=lambda n:n.to_bytes((n.bit_length()+7)//8,'big')
 cfg=nuni.config({'NUNI_ID_CLIENT_ID':'nuni-rent-web','NUNI_ID_CLIENT_SECRET':'x'});cl=nuni.Client(cfg,fetch=lambda url,data=None,headers=None:(200,{'issuer':cfg['issuer'],'authorization_endpoint':'a','jwks_uri':'j','keys':[{'kty':'RSA','kid':'k1','n':u(i2b(pub.n)),'e':u(i2b(pub.e))}]}))
 def tok(**o):
  p=dict(iss=cfg['issuer'],aud='nuni-rent-web',sub=SUB_A,exp=time.time()+600,iat=time.time(),nonce='n',brand_id='nuni');p.update(o)
  h=u(json.dumps({'alg':'RS256','kid':'k1'}).encode())+'.'+u(json.dumps(p).encode());return h+'.'+u(key.sign(h.encode(),padding.PKCS1v15(),hashes.SHA256()))
 assert cl.verify_id_token(tok(),'n')['sub']==SUB_A
 import pytest
 for bad in (tok(nonce='z'),tok(aud='other'),tok(brand_id='weather'),tok(exp=time.time()-900),tok(iss='https://evil'),tok(sub='nope')):
  with pytest.raises(nuni.NuniError):cl.verify_id_token(bad,'n')
 t=tok();parts=t.split('.');forged=parts[0]+'.'+u(json.dumps(dict(iss=cfg['issuer'],aud='nuni-rent-web',sub=SUB_X,exp=time.time()+600,nonce='n',brand_id='nuni')).encode())+'.'+parts[2]
 with pytest.raises(nuni.NuniError):cl.verify_id_token(forged,'n')
