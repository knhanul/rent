"""Run with pytest. Isolated SQLite is a fast contract test, not a PostgreSQL integration test."""
import os,tempfile,io
from pathlib import Path
from datetime import date,timedelta
_tmp=tempfile.TemporaryDirectory()
os.environ.update(DATABASE_URL='sqlite:///'+str(Path(_tmp.name)/'test.db'),ALLOW_SQLITE_TEST='1',COOKIE_SECURE='false',PUBLIC_ORIGIN='http://testserver',UPLOAD_DIR=str(Path(_tmp.name)/'files'))
from fastapi.testclient import TestClient
from PIL import Image
from openpyxl import Workbook
from app import db
from app.main import app,password_hash,add,TODAY
from app.imports import parse_workbook

def test_workflow():
 db.metadata.create_all(db.engine)
 with db.Session.begin() as s:
  add(s,db.users,dict(username='test-owner',display_name='관리자 A',password_hash=password_hash('test-password-123')))
  add(s,db.users,dict(username='test-partner',display_name='관리자 B',password_hash=password_hash('test-password-456')))
 c=TestClient(app)
 assert c.get('/api/data').status_code==401
 assert c.post('/api/login',json={'username':'test-owner','password':'bad'}).status_code==401
 assert c.post('/api/login',json={'username':'test-owner','password':'test-password-123'}).status_code==200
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
 c2=TestClient(app);assert c2.post('/api/login',json={'username':'test-partner','password':'test-password-456'}).status_code==200;assert c2.get('/api/data').json()['units'][0]['number']=='101'
 assert c.get('/api/export').status_code==200;assert c.post('/api/logout').status_code==200;assert c.get('/api/data').status_code==401

def test_excel_parser():
 w=Workbook();s=w.active;s.title='2026월세';s.append(['호실','세입자','전화번호','보증금','월세','관리비','합계','청소비','입주일','만기일']);s.append([101,'테스트','010-0000-0000',1000000,None,None,500000,0,'2026-01-01','2027-02-30']);b=io.BytesIO();w.save(b);r=parse_workbook(b.getvalue(),'rent')['rows'][0];assert r['room']=='101';assert r['end_date'] is None;assert r['agreed_total']==500000;assert len(r['warnings'])==2
