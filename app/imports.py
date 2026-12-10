import io,re,hashlib,json,zipfile
from datetime import date,datetime
from openpyxl import load_workbook

def text(v):return '' if v is None else str(v)
def safe(v):
 if isinstance(v,(datetime,date)):return v.isoformat()
 if isinstance(v,str):return re.sub(r'(?<!\d)\d{6}\s*[- ]?\s*[1-8]\d{6}(?!\d)','[민감번호 제외]',v)[:2000]
 return v

def money(v):
 if isinstance(v,(int,float)) and v>=0 and v==int(v):return int(v)
 try:
  n=int(str(v).replace(',',''));return n if n>=0 else None
 except:return None

def dt(v):
 if isinstance(v,datetime):return v.date().isoformat()
 if isinstance(v,date):return v.isoformat()
 try:return date.fromisoformat(str(v)).isoformat()
 except:return None

def room(v):
 if isinstance(v,(int,float)) and int(v)==v:v=str(int(v))
 s=str(v).strip().upper();return s if re.fullmatch(r'(?:B\d{2}|\d{3,4})',s) else None

def parse_workbook(raw,kind,sheet=None):
 with zipfile.ZipFile(io.BytesIO(raw)) as z:
  if sum(i.file_size for i in z.infolist())>80*1024*1024:raise ValueError('압축 해제 크기 제한 초과')
 wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=True,keep_links=False)
 try:
  sheet=sheet or ('2026월세' if kind in ('rent','rent_history') and '2026월세' in wb.sheetnames else wb.sheetnames[0]);ws=wb[sheet];out=[]
  if kind in ('rent','rent_history'):
   seen=set()
   for rn,r in enumerate(ws.iter_rows(max_row=min(ws.max_row or 2000,2000),max_col=26,values_only=True),1):
    if rn==1 or not room(r[0]) or not r[1]:continue
    a=list(r)+[None]*26;warn=[];start,end=dt(a[8]),dt(a[9]);
    duplicate=room(a[0]) in seen;seen.add(room(a[0]))
    if duplicate or kind=='rent_history':warn.append('참고 이력만 보존 (활성 계약 생성 제외)')
    if not start or not end or start>end:warn.append('계약 날짜 확인 필요');start,end=(start,end) if not(start and end and start>end) else (None,None)
    if money(a[4]) is None or money(a[5]) is None:warn.append('월세·관리비 구분 확인')
    if not a[2]:warn.append('연락처 누락')
    out.append(dict(row=rn,room=room(a[0]),reference_only=duplicate or kind=='rent_history',tenant=safe(text(a[1])),phone=safe(text(a[2])),deposit=money(a[3]),rent=money(a[4]),fee=money(a[5]),agreed_total=money(a[6]),start_date=start,end_date=end,warnings=warn,source=[safe(x) for x in r],note='원본 계약·납부일 확인 필요'))
  elif kind=='settlement':
   group=None
   for rn,r in enumerate(ws.iter_rows(max_row=min(ws.max_row or 3000,3000),max_col=12,values_only=True),1):
    m=re.match(r'^\s*(B?\d{2,4})\s*호.*정산',text(r[0]),re.I)
    if m:
     if group:out.append(group)
     group=dict(row=rn,room=m.group(1).upper(),title=text(r[0]),source=[],warnings=['과거 정산 원본: 계약 연결 및 부호 확인 필요'])
    elif group and any(x is not None for x in r):group['source'].append([safe(x) for x in r])
   if group:out.append(group)
  else:raise ValueError('알 수 없는 가져오기 유형')
  for r in out:r['key']=hashlib.sha256(json.dumps([kind,sheet,r['row'],r['source']],ensure_ascii=False,default=str).encode()).hexdigest()
  return dict(sheet=sheet,sheets=wb.sheetnames,rows=out)
 finally:wb.close()
