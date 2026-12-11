"""AI 분석 작업(ai_jobs): 대화 캡처 글자 추출, 대화 요약.

원칙: AI 결과는 ai_jobs 에만 보관한다. 장부(conversation_messages 등)에는 사용자가 확인 화면에서 확정한 값만 들어간다.
- 작업은 백그라운드 스레드 하나가 순서대로 처리한다(서버 재시작 시 '실행 중' 작업은 '대기'로 되돌림).
- 같은 파일 + 같은 유형 + 같은 프롬프트 버전의 결과가 있으면 다시 호출하지 않고 재사용한다.
- 월 추정 비용이 한도를 넘으면 새 호출을 멈춘다(직접 입력은 계속 가능).
"""
import base64
import hashlib
import io
import logging
import re
import threading
from datetime import date, datetime, timezone

from PIL import Image, ImageOps
from sqlalchemy import func, select, update

from .. import db
from ..config import KST, TODAY, UPLOAD
from ..db import (ai_jobs, conversation_messages, conversations, files, intake_batches, intake_items, leases, now, tenants, units,
                  utilities)
from . import convmerge, gemini
from .gemini import AIError

log = logging.getLogger('rent.ai')

CONV_VERSION = 'conv-1'
SUMMARY_VERSION = 'sum-1'
AI_BATCH_STATES = ('queued', 'analyzing', 'review', 'failed')
# 수집함 자료 유형 → AI 작업 종류
DOC_KIND = {'conversation': 'conversation', 'meter_electric': 'meter', 'meter_gas': 'meter', 'bill': 'bill',
            'bank': 'bank', 'contract': 'contract', 'receipt': 'receipt'}
VERSIONS = {'conversation': CONV_VERSION, 'meter': 'meter-1', 'bill': 'bill-1', 'bank': 'bank-1', 'contract': 'contract-1',
            'receipt': 'receipt-1'}
PDF_KINDS = ('bill', 'contract', 'receipt')  # 사진 외에 PDF도 읽는 종류

CONV_PROMPT = """이 이미지는 스마트폰 메신저(카카오톡 또는 문자) 대화 화면 캡처다. 화면에 보이는 메시지를 위에서 아래 순서로 모두 옮겨라.
규칙:
- text 는 말풍선 글자를 보이는 그대로 옮긴다. 맞춤법·띄어쓰기·이모지·줄바꿈을 고치거나 번역·요약하지 않는다.
- 보이지 않거나 읽을 수 없는 값은 null 로 둔다. 추측하지 않는다.
- side: 화면 오른쪽 말풍선(이 폰 주인이 보낸 것)은 "right", 왼쪽(상대방)은 "left", 가운데 알림(입장·퇴장 등)은 "center".
- sender_name: 말풍선 위에 보이는 보낸 사람 이름. 없으면 null.
- time_text: 말풍선 옆에 보이는 시각 원문(예: "오후 3:21"). 없으면 null.
- date_text: 이 메시지보다 위에 보이는 가장 가까운 날짜 구분선 원문(예: "2026년 12월 3일 수요일"). 화면에서 위쪽에 구분선이 없으면 null. 날짜 구분선 자체는 메시지로 넣지 않는다.
- 사진·이모티콘·파일 말풍선은 text 를 "[사진]", "[이모티콘]", "[파일: 파일이름]" 처럼 대괄호로 쓴다.
- partial: 말풍선이 이미지 위나 아래 가장자리에서 잘려 일부만 보이면 true.
- chat_title: 화면 맨 위 대화방 이름이나 상대 번호가 보이면 그대로, 없으면 null.
- room_mentions: 화면 어디든 보이는 호실 표기(예: "302호")를 그대로 모두. 없으면 빈 목록.
"""

CONV_SCHEMA = {
    'type': 'OBJECT',
    'properties': {
        'chat_title': {'type': 'STRING', 'nullable': True},
        'room_mentions': {'type': 'ARRAY', 'items': {'type': 'STRING'}},
        'messages': {
            'type': 'ARRAY',
            'items': {
                'type': 'OBJECT',
                'properties': {
                    'side': {'type': 'STRING', 'enum': ['left', 'right', 'center']},
                    'sender_name': {'type': 'STRING', 'nullable': True},
                    'text': {'type': 'STRING'},
                    'time_text': {'type': 'STRING', 'nullable': True},
                    'date_text': {'type': 'STRING', 'nullable': True},
                    'partial': {'type': 'BOOLEAN'},
                },
                'required': ['side', 'text'],
            },
        },
    },
    'required': ['messages'],
}

SUMMARY_PROMPT = """다음은 원룸 임대인(관리자)과 세입자의 대화 기록이다. 기록에 적힌 사실만으로 정리하라.
- title: 대화 주제를 30자 이내로.
- summary: 요청·약속·일정·금액 등 핵심 사실을 3~6줄로. 기록에 없는 내용(의도·결정)을 추측하지 않는다.
  계약 갱신·퇴실·납부 여부를 확정하지 말고, 대화에 나온 말만 옮긴다.
이전 요약이 있으면 새 메시지를 반영해 전체를 다시 쓴다.
"""
SUMMARY_SCHEMA = {
    'type': 'OBJECT',
    'properties': {'title': {'type': 'STRING'}, 'summary': {'type': 'STRING'}},
    'required': ['title', 'summary'],
}
SIDE = {'left': 'in', 'right': 'out', 'center': 'memo'}

METER_PROMPT = """이 사진은 원룸의 전기 또는 가스 계량기다. 보이는 그대로만 읽어라. 추측하지 않는다.
- value: 누적 사용량 숫자창의 값. 앞자리 0도 그대로 쓴다(예: "01234"). 소수점 아래 자리(다른 색 칸, 빨간 테두리 등)가 분명하면 "." 뒤에 붙인다.
  숫자가 가려지거나 흐리거나 돌아가는 중이라 확실하지 않으면 null.
- unit_label: 계량기에 보이는 단위(kWh, m³ 등). 없으면 null.
- meter_no: 계량기 번호(제조번호·계기번호 등 라벨이 붙은 번호). 없으면 null.
- note: 읽기 어려운 이유나 확인할 점(예: "마지막 자리 흐림"). 없으면 null.
"""
METER_SCHEMA = {
    'type': 'OBJECT',
    'properties': {
        'value': {'type': 'STRING', 'nullable': True},
        'unit_label': {'type': 'STRING', 'nullable': True},
        'meter_no': {'type': 'STRING', 'nullable': True},
        'note': {'type': 'STRING', 'nullable': True},
    },
    'required': ['value'],
}

BILL_PROMPT = """이 이미지는 한국의 전기·가스·수도 요금 고지서(또는 납부 안내)다. 보이는 값만 옮긴다. 계산하거나 추측하지 않는다.
- provider: 공급사 이름(예: 한국전력공사). customer_no: 고객번호(또는 납부자번호) 원문.
- period_start, period_end: 사용(청구) 기간을 YYYY-MM-DD로. 연도가 없으면 null.
- amount: 이번 달 납부할 금액(원, 숫자만). 미납·연체 포함 총액이 따로 있으면 amount 는 이번 달 청구액, note 에 총액을 적는다.
- due_date: 납부 기한 YYYY-MM-DD. usage: 사용량 숫자 원문, usage_unit: 단위.
- billed_to: 고지서에 적힌 주소나 받는 사람(호실 확인용) 원문. 없으면 null.
- 보이지 않는 값은 null.
"""
BILL_SCHEMA = {
    'type': 'OBJECT',
    'properties': {k: {'type': 'STRING', 'nullable': True} for k in
                   ('provider', 'customer_no', 'period_start', 'period_end', 'due_date', 'usage', 'usage_unit', 'billed_to', 'note')}
    | {'amount': {'type': 'INTEGER', 'nullable': True}},
    'required': ['amount'],
}


BANK_PROMPT = """이 이미지는 한국 은행 앱(또는 인터넷뱅킹)의 거래내역 화면 캡처다. 보이는 거래를 위에서 아래 순서로 모두 옮겨라. 계산하거나 추측하지 않는다.
- date_text: 그 거래의 날짜를 화면 글자 그대로(예: "2026.11.28", "11.28", "11월 28일"). 날짜가 목록 위쪽 구분 머리글에만 있으면 그 머리글 글자를 쓴다. 안 보이면 null.
- time: 거래 시각 원문(예: "14:03"). 없으면 null.
- direction: 입금이면 "in", 출금(이체·결제·인출)이면 "out". 화면에서 분명하지 않으면 null.
- amount: 거래 금액(원, 숫자만, 부호 없이). 잔액과 헷갈리지 않는다.
- balance: 거래 후 잔액(원, 숫자만). 없으면 null.
- counterpart: 입금자·받는 사람·적요 이름 원문(예: "김세입", "홍길동(301)"). memo: 그 밖의 메모 원문.
- 화면 맨 위·아래가 잘린 거래는 truncated=true.
- bank: 은행 이름, account: 화면에 보이는 계좌번호 일부(없으면 null).
"""
BANK_SCHEMA = {
    'type': 'OBJECT',
    'properties': {
        'bank': {'type': 'STRING', 'nullable': True},
        'account': {'type': 'STRING', 'nullable': True},
        'transactions': {'type': 'ARRAY', 'items': {'type': 'OBJECT', 'properties': {
            'date_text': {'type': 'STRING', 'nullable': True},
            'time': {'type': 'STRING', 'nullable': True},
            'direction': {'type': 'STRING', 'enum': ['in', 'out'], 'nullable': True},
            'amount': {'type': 'INTEGER', 'nullable': True},
            'balance': {'type': 'INTEGER', 'nullable': True},
            'counterpart': {'type': 'STRING', 'nullable': True},
            'memo': {'type': 'STRING', 'nullable': True},
            'truncated': {'type': 'BOOLEAN'},
        }, 'required': ['amount']}},
    },
    'required': ['transactions'],
}

CONTRACT_PROMPT = """이 이미지는 한국 주택 임대차 계약서의 한 쪽(사진 또는 PDF)이다. 보이는 값만 옮긴다. 추측하지 않는다.
- tenant_name, tenant_phone: 임차인 이름·연락처 원문. landlord_name: 임대인 이름.
- address: 임대할 부분의 소재지 원문, unit_no: 호실(예: "301호").
- start_date, end_date: 임대차 기간 YYYY-MM-DD. contract_date: 계약일.
- deposit: 보증금(원, 숫자만). rent: 월 차임(월세, 원). fee: 관리비(원). 한글 금액(예: 오백만원)도 숫자로 바꾼다.
- due_day: 월세 지급일(매월 며칠, 숫자).
- special_terms: 특약사항 원문(줄바꿈 유지). 이 쪽에 없는 값은 null.
"""
CONTRACT_SCHEMA = {
    'type': 'OBJECT',
    'properties': {k: {'type': 'STRING', 'nullable': True} for k in
                   ('tenant_name', 'tenant_phone', 'landlord_name', 'address', 'unit_no', 'start_date', 'end_date', 'contract_date',
                    'special_terms')}
    | {k: {'type': 'INTEGER', 'nullable': True} for k in ('deposit', 'rent', 'fee', 'due_day')},
    'required': ['tenant_name'],
}

RECEIPT_PROMPT = """이 이미지는 영수증(카드 전표, 간이영수증, 세금계산서, 이체 확인증 등)이다. 보이는 값만 옮긴다.
- vendor: 상호(가게·업체 이름). date: 거래일 YYYY-MM-DD(연도가 안 보이면 null). amount: 합계 금액(원, 숫자만).
- items: 품목·작업 내용 원문 요약 한 줄(예: "수전 교체, 출장비"). payment_method: 카드/현금/이체 등 원문.
- 보이지 않는 값은 null.
"""
RECEIPT_SCHEMA = {
    'type': 'OBJECT',
    'properties': {k: {'type': 'STRING', 'nullable': True} for k in ('vendor', 'date', 'items', 'payment_method', 'note')}
    | {'amount': {'type': 'INTEGER', 'nullable': True}},
    'required': ['amount'],
}


# ── 사용량·한도 ──────────────────────────────────────────────
def month_start():
    """이번 달 1일 0시(한국 시간)를 UTC로 — DB의 created_at(UTC)과 비교"""
    return datetime.now(KST).replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def month_usage(s):
    r = s.execute(
        select(
            func.count(), func.coalesce(func.sum(ai_jobs.c.input_tokens), 0), func.coalesce(func.sum(ai_jobs.c.output_tokens), 0),
            func.coalesce(func.sum(ai_jobs.c.cost_usd_micro), 0),
        ).where(ai_jobs.c.created_at >= month_start(), ai_jobs.c.attempts > 0)
    ).one()
    return dict(calls=r[0], input_tokens=int(r[1]), output_tokens=int(r[2]), cost_usd=round(int(r[3]) / 1e6, 4))


def over_limit(s):
    return month_usage(s)['cost_usd'] >= gemini.settings()['limit_usd']


def status(s):
    cfg = gemini.settings()
    return dict(configured=bool(cfg['key']), model=cfg['model'], limit_usd=cfg['limit_usd'], price_in=cfg['price_in'],
                price_out=cfg['price_out'], month=month_usage(s), over_limit=over_limit(s), worker=WORKER.alive())


def ensure_available(s, fail):
    if not gemini.configured():
        fail('Gemini API 키가 설정되지 않아 AI 기능을 쓸 수 없습니다. 직접 입력해 주세요.')
    if over_limit(s):
        fail('이번 달 AI 사용 한도에 도달했습니다. 직접 입력하거나 한도(AI_MONTHLY_LIMIT_USD)를 조정하세요.')


# ── 이미지 준비: 긴 캡처는 겹치게 잘라서 보낸다 ───────────────────────────
def image_parts(raw, max_side=2048, tall=True):
    """JPEG 조각 목록. tall 이고 세로가 가로의 2.4배를 넘으면(긴 캡처) 가로 2배 높이로, 25%씩 겹치게 자른다."""
    im = Image.open(io.BytesIO(raw))
    im = ImageOps.exif_transpose(im).convert('RGB')
    w, h = im.size
    if tall and w > 1280:
        im = im.resize((1280, round(h * 1280 / w)))
        w, h = im.size
    boxes = []
    if not tall or h <= w * 2.4:
        boxes.append((0, 0, w, h))
    else:
        size, step = w * 2, int(w * 1.5)
        top = 0
        while True:
            bottom = min(top + size, h)
            boxes.append((0, top, w, bottom))
            if bottom >= h:
                break
            top += step
    out = []
    for box in boxes:
        part = im.crop(box)
        if max(part.size) > max_side:
            part.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        part.save(buf, 'JPEG', quality=85)
        out.append(buf.getvalue())
    im.close()
    return out


def validate_conv(data):
    """Gemini 결과를 검사해 메시지 목록으로. 형식이 틀리면 AIError."""
    if not isinstance(data, dict) or not isinstance(data.get('messages'), list):
        raise AIError('대화 추출 결과 형식이 올바르지 않습니다(messages 없음).')
    out = []
    for m in data['messages'][:400]:
        if not isinstance(m, dict) or m.get('side') not in SIDE or not isinstance(m.get('text'), str):
            raise AIError('대화 추출 결과 형식이 올바르지 않습니다(메시지 항목).')
        text = m['text'].strip('\n')
        if not text.strip():
            continue

        def opt(k, n):
            v = m.get(k)
            return v[:n] if isinstance(v, str) and v.strip() else None

        out.append(dict(direction=SIDE[m['side']], body=text[:20000], sender_name=opt('sender_name', 120),
                        time_text=opt('time_text', 60), date_text=opt('date_text', 60), partial=m.get('partial') is True))
    mentions = [x[:30] for x in data.get('room_mentions') or [] if isinstance(x, str)][:20]
    title = data.get('chat_title') if isinstance(data.get('chat_title'), str) else None
    return dict(messages=out, chat_title=(title or '')[:120] or None, room_mentions=mentions)


def _text(v, n):
    return v.strip()[:n] if isinstance(v, str) and v.strip() else None


def validate_meter(data):
    if not isinstance(data, dict) or 'value' not in data:
        raise AIError('계량기 읽기 결과 형식이 올바르지 않습니다.')
    value = _text(data.get('value'), 40)
    note = _text(data.get('note'), 300)
    if value:
        value = value.replace(',', '').replace(' ', '')
        if not re.match(r'^\d+(\.\d+)?$', value):  # 숫자가 아니면 값으로 쓰지 않는다
            note = f'읽은 값 "{value}"이 숫자가 아님' + (f' / {note}' if note else '')
            value = None
    return dict(value=value, unit_label=_text(data.get('unit_label'), 10), meter_no=_text(data.get('meter_no'), 120), note=note)


def _iso(v):
    v = _text(v, 10)
    try:
        return date.fromisoformat(v).isoformat() if v else None
    except ValueError:
        return None


def validate_bill(data):
    if not isinstance(data, dict):
        raise AIError('고지서 읽기 결과 형식이 올바르지 않습니다.')
    amount = data.get('amount')
    if isinstance(amount, str) and amount.replace(',', '').isdigit():
        amount = int(amount.replace(',', ''))
    if not isinstance(amount, int) or isinstance(amount, bool) or amount < 0:
        amount = None
    out = dict(amount=amount, period_start=_iso(data.get('period_start')), period_end=_iso(data.get('period_end')),
               due_date=_iso(data.get('due_date')))
    for k, n in (('provider', 120), ('customer_no', 120), ('usage', 40), ('usage_unit', 10), ('billed_to', 300), ('note', 300)):
        out[k] = _text(data.get(k), n)
    if out['period_start'] and out['period_end'] and out['period_start'] > out['period_end']:
        out['period_start'] = out['period_end'] = None
        out['note'] = ((out['note'] or '') + ' 기간 앞뒤가 맞지 않아 비움').strip()
    return out


# ── 작업 만들기 ───────────────────────────────────────────────
def _won(v):
    """금액: 정수 또는 '1,200,000원' 같은 글자 → 정수. 음수·이상값은 None."""
    if isinstance(v, str):
        v = re.sub(r'[,\s원₩]', '', v)
        v = int(v) if v.isdigit() else None
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 10**12 else None


def validate_bank(data):
    from . import banktx
    if not isinstance(data, dict) or not isinstance(data.get('transactions'), list):
        raise AIError('거래내역 읽기 결과 형식이 올바르지 않습니다.')
    out = []
    for t in data['transactions']:
        if not isinstance(t, dict):
            continue
        amount = _won(t.get('amount'))
        if not amount:
            continue
        date_text = _text(t.get('date_text'), 40)
        out.append(dict(date_text=date_text, date=banktx.parse_date(date_text), time=banktx.parse_time(t.get('time')),
                        direction=t.get('direction') if t.get('direction') in ('in', 'out') else None, amount=amount,
                        balance=_won(t.get('balance')), payer=_text(t.get('counterpart'), 150) or '', memo=_text(t.get('memo'), 300) or '',
                        truncated=t.get('truncated') is True))
    return dict(bank=_text(data.get('bank'), 40), account=_text(data.get('account'), 40), transactions=out)


def validate_contract(data):
    if not isinstance(data, dict):
        raise AIError('계약서 읽기 결과 형식이 올바르지 않습니다.')
    due = data.get('due_day')
    due = due if isinstance(due, int) and not isinstance(due, bool) and 1 <= due <= 31 else None
    out = dict(tenant_name=_text(data.get('tenant_name'), 120), tenant_phone=_text(data.get('tenant_phone'), 40),
               landlord_name=_text(data.get('landlord_name'), 120), address=_text(data.get('address'), 300),
               unit_no=_text(data.get('unit_no'), 20), start_date=_iso(data.get('start_date')), end_date=_iso(data.get('end_date')),
               contract_date=_iso(data.get('contract_date')), deposit=_won(data.get('deposit')), rent=_won(data.get('rent')),
               fee=_won(data.get('fee')), due_day=due, special_terms=_text(data.get('special_terms'), 5000))
    if out['start_date'] and out['end_date'] and out['start_date'] > out['end_date']:
        out['start_date'] = out['end_date'] = None  # 바뀐 기간은 쓰지 않는다
    return out


def validate_receipt(data):
    if not isinstance(data, dict) or 'amount' not in data:
        raise AIError('영수증 읽기 결과 형식이 올바르지 않습니다.')
    return dict(vendor=_text(data.get('vendor'), 150), date=_iso(data.get('date')), amount=_won(data.get('amount')),
                items=_text(data.get('items'), 500), payment_method=_text(data.get('payment_method'), 40), note=_text(data.get('note'), 300))


def input_hash(file_sha, kind, version):
    return hashlib.sha256(f'{file_sha}:{kind}:{version}'.encode()).hexdigest()


def latest_jobs(s, batch_id, kind=None):
    """묶음의 파일별 최신 작업 {file_id: job} (kind 를 주면 그 종류만)"""
    q = select(ai_jobs).where(ai_jobs.c.batch_id == batch_id).order_by(ai_jobs.c.id)
    if kind:
        q = q.where(ai_jobs.c.kind == kind)
    return {j['file_id']: dict(j) for j in s.execute(q).mappings()}


def batch_kind(batch):
    return DOC_KIND.get(batch['doc_type'] or '')


def enqueue(s, batch, user_id):
    """묶음의 파일 중 아직 결과가 없거나 실패한 것만 작업으로 만든다. 같은 파일·종류·프롬프트 버전의 이전 결과는 재사용."""
    cfg = gemini.settings()
    kind = batch_kind(batch)
    version = VERSIONS[kind]
    items = s.execute(
        select(intake_items.c.file_id, files.c.sha256, files.c.mime)
        .join(files, files.c.id == intake_items.c.file_id)
        .where(intake_items.c.batch_id == batch['id'])
        .order_by(intake_items.c.position, intake_items.c.id)
    ).mappings().all()
    current = latest_jobs(s, batch['id'], kind)
    created = reused = 0
    for it in items:
        if not (it['mime'].startswith('image/') or (kind in PDF_KINDS and it['mime'] == 'application/pdf')):
            continue
        job = current.get(it['file_id'])
        if job and job['status'] in ('queued', 'running', 'done'):
            continue
        h = input_hash(it['sha256'], kind, version)
        prev = s.execute(
            select(ai_jobs).where(ai_jobs.c.input_hash == h, ai_jobs.c.status == 'done').order_by(ai_jobs.c.id.desc()).limit(1)
        ).mappings().first()
        base = dict(batch_id=batch['id'], file_id=it['file_id'], kind=kind, provider='gemini',
                    prompt_version=version, input_hash=h, user_id=user_id)
        if prev:  # 같은 이미지를 이미 분석함 → 호출 없이 결과 복사 (attempts=0 = 재사용 표시)
            s.execute(ai_jobs.insert().values(**base, model=prev['model'], status='done', attempts=0, result=prev['result'],
                                              finished_at=now()))
            reused += 1
        else:
            s.execute(ai_jobs.insert().values(**base, model=cfg['model'], status='queued', attempts=0))
            created += 1
    refresh_batch(s, batch['id'])
    return dict(created=created, reused=reused)


def refresh_batch(s, batch_id):
    b = s.execute(select(intake_batches.c.status, intake_batches.c.doc_type).where(intake_batches.c.id == batch_id)).first()
    if not b or b.status == 'done' or b.doc_type not in DOC_KIND:
        return
    states = [j['status'] for j in latest_jobs(s, batch_id, DOC_KIND[b.doc_type]).values()]
    if not states:
        return
    if 'running' in states:
        st = 'analyzing'
    elif 'queued' in states:
        st = 'queued'
    elif 'done' in states:
        st = 'review'
    else:
        st = 'failed'
    s.execute(update(intake_batches).where(intake_batches.c.id == batch_id).values(status=st, updated_at=now()))


# ── 작업 실행 ───────────────────────────────────────────────
def _claim():
    with db.Session() as s:
        jid = s.execute(select(ai_jobs.c.id).where(ai_jobs.c.status == 'queued').order_by(ai_jobs.c.id).limit(1)).scalar()
        if jid is None:
            return None
        r = s.execute(
            update(ai_jobs).where(ai_jobs.c.id == jid, ai_jobs.c.status == 'queued')
            .values(status='running', attempts=ai_jobs.c.attempts + 1, started_at=now(), error='')
        )
        if r.rowcount != 1:
            s.rollback()
            return 0  # 다른 처리기가 가져감 → 다시 시도
        job = dict(s.execute(select(ai_jobs).where(ai_jobs.c.id == jid)).mappings().one())
        if job['batch_id']:
            refresh_batch(s, job['batch_id'])
        limited = over_limit(s)
        f = s.execute(select(files.c.storage_key, files.c.mime).where(files.c.id == job['file_id'])).first() if job['file_id'] else None
        s.commit()
    return job, limited, f


def _finish(job, **values):
    with db.Session.begin() as s:
        s.execute(update(ai_jobs).where(ai_jobs.c.id == job['id']).values(**values, finished_at=now()))
        if job['batch_id']:
            refresh_batch(s, job['batch_id'])


def run_one():
    """대기 작업 하나를 처리. 처리할 것이 없으면 None."""
    claimed = _claim()
    if not claimed:
        return claimed
    job, limited, f = claimed
    if limited:
        _finish(job, status='failed', error='이번 달 AI 사용 한도에 도달해 분석하지 않았습니다.')
        return job['id']
    usage = dict(input_tokens=0, output_tokens=0)
    raws = []

    def call(prompt, schema, mime, data):
        try:
            out, raw, u = gemini.generate([{'text': prompt}, {'inline_data': {'mime_type': mime, 'data': base64.b64encode(data).decode()}}],
                                          schema)
        except AIError as e:
            usage['input_tokens'] += e.usage.get('input_tokens', 0)
            usage['output_tokens'] += e.usage.get('output_tokens', 0)
            raws.append(e.raw)
            raise
        usage['input_tokens'] += u['input_tokens']
        usage['output_tokens'] += u['output_tokens']
        raws.append(raw)
        return out

    try:
        if job['kind'] not in VERSIONS or not f:
            raise AIError('지원하지 않는 작업입니다.')
        raw_file = (UPLOAD / f.storage_key).read_bytes()
        if job['kind'] == 'conversation':
            parts = image_parts(raw_file)
            results = [validate_conv(call(CONV_PROMPT, CONV_SCHEMA, 'image/jpeg', jpg)) for jpg in parts]
            merged = dict(
                messages=convmerge.join([r['messages'] for r in results]),  # 긴 캡처 조각 사이 겹침 정리(의심 표시 유지)
                chat_title=next((r['chat_title'] for r in results if r['chat_title']), None),
                room_mentions=sorted({x for r in results for x in r['room_mentions']}),
                slices=len(parts),
            )
        elif job['kind'] == 'meter':
            merged = validate_meter(call(METER_PROMPT, METER_SCHEMA, 'image/jpeg', image_parts(raw_file, tall=False)[0]))
        elif job['kind'] == 'bank':  # 긴 거래내역 캡처는 조각으로 나눠 읽고, 조각 사이 겹침은 확인 화면에서 코드가 정리
            parts = image_parts(raw_file)
            results = [validate_bank(call(BANK_PROMPT, BANK_SCHEMA, 'image/jpeg', jpg)) for jpg in parts]
            merged = dict(bank=next((r['bank'] for r in results if r['bank']), None),
                          account=next((r['account'] for r in results if r['account']), None),
                          transactions=[dict(t, slice=n) for n, r in enumerate(results) for t in r['transactions']], slices=len(parts))
        else:  # 고지서·계약서·영수증: PDF는 그대로, 사진은 줄여서
            prompt, schema, check = {'bill': (BILL_PROMPT, BILL_SCHEMA, validate_bill),
                                     'contract': (CONTRACT_PROMPT, CONTRACT_SCHEMA, validate_contract),
                                     'receipt': (RECEIPT_PROMPT, RECEIPT_SCHEMA, validate_receipt)}[job['kind']]
            if f.mime == 'application/pdf':
                merged = check(call(prompt, schema, 'application/pdf', raw_file))
            else:
                merged = check(call(prompt, schema, 'image/jpeg', image_parts(raw_file, tall=False)[0]))
        _finish(job, status='done', result=merged, response_raw='\n'.join(raws)[:200000], model=gemini.settings()['model'],
                input_tokens=usage['input_tokens'], output_tokens=usage['output_tokens'], cost_usd_micro=gemini.cost_micro(usage))
    except Exception as e:  # noqa: BLE001 — 어떤 실패든 작업에 기록하고 다음으로
        if not isinstance(e, AIError):
            log.exception('AI 작업 %s 실패', job['id'])
        _finish(job, status='failed', error=str(e)[:2000], response_raw='\n'.join(raws)[:200000],
                input_tokens=usage['input_tokens'], output_tokens=usage['output_tokens'], cost_usd_micro=gemini.cost_micro(usage))
    return job['id']


def run_pending(limit=100):
    """대기 작업을 모두 처리(테스트·수동 실행용)."""
    n = 0
    while n < limit:
        r = run_one()
        if r is None:
            break
        n += 1
    return n


def recover():
    """서버 재시작 때: 실행 중이던 작업을 대기로 되돌린다."""
    with db.Session.begin() as s:
        ids = s.execute(select(ai_jobs.c.batch_id).where(ai_jobs.c.status == 'running')).scalars().all()
        s.execute(update(ai_jobs).where(ai_jobs.c.status == 'running').values(status='queued'))
        for b in set(i for i in ids if i):
            refresh_batch(s, b)


class Worker:
    def __init__(self):
        self.event = threading.Event()
        self.thread = None
        self.stop = False

    def alive(self):
        return bool(self.thread and self.thread.is_alive())

    def start(self):
        if self.alive():
            return
        recover()
        self.stop = False
        self.thread = threading.Thread(target=self.loop, name='ai-worker', daemon=True)
        self.thread.start()

    def loop(self):
        while not self.stop:
            try:
                r = run_one()
            except Exception:  # noqa: BLE001
                log.exception('AI 처리기 오류')
                r = None
            if r is None:
                self.event.wait(5)
                self.event.clear()

    def wake(self):
        self.event.set()


WORKER = Worker()


# ── 확인 화면용 데이터 (계산만, 저장하지 않음) ─────────────────────────
def review(s, batch):
    kind = batch_kind(batch)
    if kind == 'conversation':
        return review_conversation(s, batch)
    if kind == 'bank':
        return review_bank(s, batch)
    if kind in ('meter', 'bill', 'contract', 'receipt'):
        return review_extract(s, batch, kind)
    return dict(jobs=[], results=[], suggestion={}, warnings=[])


def _batch_files(s, batch):
    return s.execute(
        select(intake_items.c.file_id, files.c.mime)
        .join(files, files.c.id == intake_items.c.file_id)
        .where(intake_items.c.batch_id == batch['id'])
        .order_by(intake_items.c.position, intake_items.c.id)
    ).mappings().all()


def digits(v):
    return re.sub(r'\D', '', v or '')


def review_extract(s, batch, kind):
    """계량기·고지서: 사진별 AI 결과와, 그중 첫 값을 '제안'으로. 화면에서 사용자가 '이 값 사용'을 눌러야 입력란에 들어간다."""
    jobs = latest_jobs(s, batch['id'], kind)
    job_view, results = [], []
    for n, it in enumerate(_batch_files(s, batch), 1):
        j = jobs.get(it['file_id'])
        if not j:
            continue
        job_view.append(dict(id=j['id'], file_id=it['file_id'], image_no=n, status=j['status'], error=j['error'],
                             reused=j['status'] == 'done' and j['attempts'] == 0))
        if j['status'] == 'done' and j['result']:
            results.append(dict(j['result'], file_id=it['file_id'], image_no=n))
    first = lambda k: next((r[k] for r in results if r.get(k) not in (None, '')), None)  # noqa: E731
    sug, warns = {k: first(k) for k in (results[0] if results else {}) if k not in ('file_id', 'image_no')}, []
    opts = batch['options'] or {}
    chosen = int(opts['utility_id']) if str(opts.get('utility_id') or '').isdigit() else None
    if kind == 'meter':
        values = sorted({r['value'] for r in results if r.get('value')})
        if len(values) > 1:
            warns.append('사진마다 읽은 값이 다릅니다: ' + ', '.join(values) + '. 사진을 보고 직접 확인하세요.')
        if results and not values:
            warns.append('AI가 검침값을 읽지 못했습니다' + (f" ({first('note')})" if first('note') else '') + '. 사진을 보고 직접 입력하세요.')
        mtype = batch['doc_type'].split('_')[1]
        utils = s.execute(select(utilities).where(utilities.c.unit_id == batch['unit_id'], utilities.c.kind == mtype)).mappings().all() \
            if batch['unit_id'] else []
        read_no = digits(sug.get('meter_no'))
        match = next((u for u in utils if read_no and digits(u['meter_no']) == read_no), None)
        if match:
            sug['utility_id'] = match['id']
        if read_no and chosen and not (match and match['id'] == chosen):
            warns.append(f"사진의 계량기 번호({sug['meter_no']})가 선택한 계량기와 다릅니다. 다른 호실 계량기인지 확인하세요.")
        if read_no and utils and not match:
            warns.append(f"사진의 계량기 번호({sug['meter_no']})가 이 호실 기록에 없습니다. 계량기 교체였다면 '계량기 교체'로 기록하세요.")
        if chosen or match:
            hist = meters_history(s, chosen or match['id'])
            if hist:
                sug['previous'] = dict(date=str(hist[-1]['reading_date']), value=hist[-1]['value'])
                try:
                    if sug.get('value') and float(sug['value']) < float(str(hist[-1]['value']).replace(',', '')):
                        warns.append(f"읽은 값({sug['value']})이 직전 검침({hist[-1]['value']})보다 작습니다. 사진을 다시 확인하세요.")
                except ValueError:
                    pass
    elif kind == 'contract':
        sug = {k: first(k) for k in sug}  # 계약서는 여러 쪽: 쪽마다 보이는 값을 모음
        for k in ('deposit', 'rent', 'start_date', 'end_date'):
            vals = sorted({str(r[k]) for r in results if r.get(k) not in (None, '')})
            if len(vals) > 1:
                warns.append(f"쪽마다 읽은 {CONTRACT_LABEL[k]} 값이 다릅니다: {', '.join(vals)}")
        lease = s.execute(select(leases).where(leases.c.id == batch['lease_id'])).mappings().first() if batch['lease_id'] else None
        if lease:
            diff = [CONTRACT_LABEL[k] for k in ('start_date', 'end_date', 'deposit', 'rent', 'fee', 'due_day')
                    if sug.get(k) not in (None, '') and lease.get(k) is not None and str(lease[k]) != str(sug[k])]
            if diff:
                warns.append('선택한 계약 기록과 다른 값: ' + ', '.join(diff) + '. 계약서를 보고 확인한 뒤 반영하세요.')
            t = s.execute(select(tenants).where(tenants.c.id == lease['tenant_id'])).mappings().first()
            if t and sug.get('tenant_name') and re.sub(r'\s', '', t['name']) not in re.sub(r'\s', '', sug['tenant_name']):
                warns.append(f"계약서의 임차인({sug['tenant_name']})이 선택한 계약의 세입자({t['name']})와 다릅니다.")
        unit = s.execute(select(units).where(units.c.id == batch['unit_id'])).mappings().first() if batch['unit_id'] else None
        if unit and sug.get('unit_no') and digits(sug['unit_no']) and digits(sug['unit_no']) != digits(unit['number']):
            warns.append(f"계약서의 호실({sug['unit_no']})이 선택한 호실({unit['number']}호)과 다릅니다.")
    elif kind == 'receipt':
        if len(results) > 1:
            amounts = sorted({r['amount'] for r in results if r.get('amount')})
            if len(amounts) > 1:
                warns.append('영수증이 여러 장입니다. 금액: ' + ', '.join(f'{a:,}원' for a in amounts) + ' — 합계는 직접 확인하세요.')
        if results and not sug.get('amount'):
            warns.append('AI가 금액을 읽지 못했습니다. 영수증을 보고 직접 입력하세요.')
    else:
        if len(results) > 1:
            sug = {k: first(k) for k in sug}  # 여러 장이면 장마다 보이는 값을 모음
        no = digits(sug.get('customer_no'))
        utils = s.execute(select(utilities).order_by(utilities.c.ended_on.is_not(None), utilities.c.id.desc())).mappings().all()
        match = next((u for u in utils if no and digits(u['customer_no']) == no), None)
        if match:
            sug['utility_id'], sug['unit_id'] = match['id'], match['unit_id']
            if batch['unit_id'] and match['unit_id'] != batch['unit_id']:
                warns.append('고지서의 고객번호는 다른 호실의 공과금 기록과 같습니다. 호실을 확인하세요.')
        elif no:
            warns.append(f"고객번호 {sug['customer_no']}와 같은 공과금 기록이 없습니다. 공과금을 먼저 등록하거나 직접 선택하세요.")
        if chosen and match and match['id'] != chosen:
            warns.append('선택한 공과금 기록과 고지서의 고객번호가 다릅니다.')
    return dict(jobs=job_view, results=results, suggestion=sug, warnings=warns)


CONTRACT_LABEL = {'start_date': '계약 시작일', 'end_date': '계약 종료일', 'deposit': '보증금', 'rent': '월세', 'fee': '관리비',
                  'due_day': '납부일'}


def review_bank(s, batch):
    """거래 후보: 캡처(조각) 사이 겹침과 장부의 기존 거래를 코드가 비교해 중복·중복 의심을 표시한다(기본은 빼 둠)."""
    from . import banktx
    jobs = latest_jobs(s, batch['id'], 'bank')
    job_view, cands, warns = [], [], []
    for n, it in enumerate(_batch_files(s, batch), 1):
        j = jobs.get(it['file_id'])
        if not j:
            continue
        job_view.append(dict(id=j['id'], file_id=it['file_id'], image_no=n, status=j['status'], error=j['error'],
                             reused=j['status'] == 'done' and j['attempts'] == 0))
        if j['status'] != 'done' or not j['result']:
            continue
        for t in j['result'].get('transactions', []):
            c = dict(t, file_id=it['file_id'], image_no=n, note=t.get('memo') or '', dup='ok', reason='', include=True)
            problems = [x for x, ok in (('날짜', c['date']), ('입출금 구분', c['direction'])) if not ok]
            if problems:
                c.update(include=False, dup='incomplete', reason=' · '.join(problems) + ' 확인 필요')
            elif c.get('truncated'):
                c.update(include=False, dup='incomplete', reason='화면에서 잘린 거래 — 다른 캡처에 전체가 있는지 확인')
            if c['include']:
                for prev in cands:
                    if prev['include'] and banktx.compare(c, prev) == 'duplicate':
                        c.update(include=False, dup='duplicate', reason=f"앞 캡처({prev['image_no']}번)와 겹침")
                        break
            if c['include']:
                state, old = banktx.existing_match(s, c)
                if state == 'duplicate':
                    c.update(include=False, dup='duplicate', reason='이미 등록된 거래: ' + banktx.describe(old))
                elif state == 'suspect':
                    c.update(include=False, dup='suspect', reason='비슷한 거래가 장부에 있음: ' + banktx.describe(old) + ' (시각·잔액이 없어 구분 불가)')
            if c['include']:
                for prev in cands:
                    if prev['include'] and banktx.compare(c, prev) == 'suspect':
                        c.update(include=False, dup='suspect', reason=f"{prev['image_no']}번 캡처의 거래와 같아 보임(시각·잔액이 없어 구분 불가)")
                        break
            cands.append(c)
    for n, c in enumerate(cands):
        c['key'] = n
    if any(c['dup'] == 'incomplete' for c in cands):
        warns.append('날짜·입출금 구분을 읽지 못했거나 잘린 거래는 빼 두었습니다. 확인 후 고쳐서 넣으세요.')
    return dict(jobs=job_view, candidates=cands, warnings=warns)


def meters_history(s, utility_id):
    from . import meters  # 순환 import 방지

    u = s.execute(select(utilities.c.unit_id, utilities.c.kind).where(utilities.c.id == utility_id)).first()
    return meters.history(s, u.unit_id, u.kind) if u else []


def review_conversation(s, batch):
    items = s.execute(
        select(intake_items.c.file_id, files.c.mime)
        .join(files, files.c.id == intake_items.c.file_id)
        .where(intake_items.c.batch_id == batch['id'])
        .order_by(intake_items.c.position, intake_items.c.id)
    ).mappings().all()
    jobs = latest_jobs(s, batch['id'], 'conversation')
    lists, job_view, titles, mentions = [], [], set(), set()
    for n, it in enumerate(items, 1):
        j = jobs.get(it['file_id'])
        if not j:
            continue
        job_view.append(dict(id=j['id'], file_id=it['file_id'], image_no=n, status=j['status'], error=j['error'],
                             reused=j['status'] == 'done' and j['attempts'] == 0))
        if j['status'] == 'done' and j['result']:
            r = j['result']
            if r.get('chat_title'):
                titles.add(r['chat_title'])
            mentions.update(r.get('room_mentions') or [])
            lists.append([dict(m, file_id=it['file_id'], image_no=n) for m in r.get('messages', [])])
    merged = convmerge.join(lists)
    if batch['conversation_id']:
        tail = s.execute(
            select(conversation_messages.c.direction, conversation_messages.c.body, conversation_messages.c.time_text)
            .where(conversation_messages.c.conversation_id == batch['conversation_id'])
            .order_by(conversation_messages.c.seq.desc(), conversation_messages.c.id.desc())
            .limit(convmerge.MAX_K)
        ).mappings().all()
        merged = convmerge.against_existing([dict(m) for m in reversed(tail)], merged)
    convmerge.fill_dates(merged, TODAY())
    for i, m in enumerate(merged):
        m['idx'] = i
        m['include'] = m['dup'] != 'duplicate'
        m.pop('partial', None)
    return dict(jobs=job_view, messages=merged, warnings=warnings(s, batch, titles, mentions, merged),
                chat_titles=sorted(titles), room_mentions=sorted(mentions))


def warnings(s, batch, titles, mentions, merged):
    out = []
    if batch['unit_id']:
        number = s.execute(select(units.c.number).where(units.c.id == batch['unit_id'])).scalar()
        found = {convmerge.norm(m).rstrip('호') for m in mentions}
        if found and convmerge.norm(number) not in found:
            out.append(f'캡처에 보이는 호실({", ".join(sorted(mentions))})이 선택한 {number}호와 다릅니다. 호실을 확인하세요.')
        lease_id = batch['lease_id'] or s.execute(
            select(leases.c.id).where(leases.c.unit_id == batch['unit_id'], leases.c.status == 'active')
        ).scalar()
        if lease_id:
            name = s.execute(select(tenants.c.name).join(leases, leases.c.tenant_id == tenants.c.id).where(leases.c.id == lease_id)).scalar()
            shown = titles | {m['sender_name'] for m in merged if m['direction'] == 'in' and m.get('sender_name')}
            key = convmerge.norm(name or '')
            if key and shown and not any(key in convmerge.norm(x) or convmerge.norm(x) in key for x in shown if convmerge.norm(x)):
                out.append(f'캡처의 대화 상대({", ".join(sorted(shown))})가 계약 세입자 {name} 님과 다릅니다. 다른 호실의 대화인지 확인하세요.')
    if any(m['dup'] == 'duplicate' for m in merged):
        out.append('이미 등록된 대화와 겹치는 메시지는 빼 두었습니다(필요하면 다시 넣을 수 있음).')
    return out


# ── 대화 요약 (텍스트만 보냄, 요청 안에서 바로 처리) ─────────────────────────
def summarize(s, conv_id, user_id):
    conv = dict(s.execute(select(conversations).where(conversations.c.id == conv_id)).mappings().one())
    ms = s.execute(
        select(conversation_messages).where(conversation_messages.c.conversation_id == conv_id)
        .order_by(conversation_messages.c.seq.desc(), conversation_messages.c.id.desc()).limit(300)
    ).mappings().all()
    if not ms:
        raise AIError('요약할 메시지가 없습니다.')
    who = {'in': '세입자', 'out': '관리자', 'memo': '메모'}
    lines = [f"[{m['sent_date'] or '날짜 미상'} {m['sent_time'] or m['time_text'] or ''}] {who[m['direction']]}: {m['body']}" for m in reversed(ms)]
    text = SUMMARY_PROMPT + (f"\n이전 요약:\n{conv['summary']}\n" if conv['summary'] else '') + '\n대화 기록:\n' + '\n'.join(lines)
    text = text[-60000:]
    h = hashlib.sha256((SUMMARY_VERSION + text).encode()).hexdigest()
    base = dict(kind='summary', provider='gemini', model=gemini.settings()['model'], prompt_version=SUMMARY_VERSION,
                input_hash=h, user_id=user_id, started_at=now(), attempts=1)
    try:
        data, raw, u = gemini.generate([{'text': text}], SUMMARY_SCHEMA, timeout=90)
        if not isinstance(data, dict) or not isinstance(data.get('summary'), str) or not data['summary'].strip():
            raise AIError('요약 결과 형식이 올바르지 않습니다.', raw=raw, usage=u)
    except AIError as e:
        s.execute(ai_jobs.insert().values(**base, status='failed', error=str(e)[:2000], response_raw=e.raw[:20000],
                                          input_tokens=e.usage.get('input_tokens', 0), output_tokens=e.usage.get('output_tokens', 0),
                                          cost_usd_micro=gemini.cost_micro(e.usage), finished_at=now()))
        raise
    result = dict(title=str(data.get('title') or '')[:200], summary=data['summary'][:5000])
    s.execute(ai_jobs.insert().values(**base, status='done', result=result, response_raw=raw[:20000], input_tokens=u['input_tokens'],
                                      output_tokens=u['output_tokens'], cost_usd_micro=gemini.cost_micro(u), finished_at=now()))
    values = dict(summary=result['summary'], summary_source='ai', updated_at=now())
    if not conv['title'] and result['title']:
        values['title'] = result['title']
    s.execute(update(conversations).where(conversations.c.id == conv_id).values(**values))
    return result


# ── 갱신 의사 제안(대화 텍스트) ─────────────────────────────────
# AI는 제안만 한다: 결과는 ai_jobs 에만 두고, 사용자가 '이 의사로 기록'을 눌러 확인·수정해야 갱신 이력에 남는다.
RENEWAL_VERSION = 'renew-1'
RENEWAL_INTENTS = ['unknown', 'thinking', 'renew', 'negotiating', 'leave']
RENEWAL_PROMPT = """다음은 원룸 임대인(관리자)과 세입자의 대화 기록이다. 계약 갱신(재계약)에 대한 세입자의 의사를 기록에 적힌 말만으로 판단하라.
- intent: unknown(갱신 이야기가 없거나 분명하지 않음) / thinking(고민 중, 나중에 알려 주겠다) / renew(계속 살겠다, 재계약하겠다)
  / negotiating(조건(보증금·월세·관리비·기간)을 바꾸자고 협의 중) / leave(나가겠다, 이사 간다). 애매하면 unknown.
- evidence: 판단 근거가 된 세입자 메시지 원문을 그대로 1~3개(고치거나 줄이지 않는다). 없으면 빈 목록.
- proposed_deposit, proposed_rent, proposed_fee: 대화에서 서로 말한 새 조건 금액(원 단위 정수). 없으면 null.
- move_out_date: 세입자가 말한 퇴실(이사) 날짜를 YYYY-MM-DD로. 연도가 없거나 불분명하면 null.
- note: 판단 이유 한두 문장. 기록에 없는 내용을 추측하지 않는다."""
RENEWAL_SCHEMA = {
    'type': 'OBJECT',
    'properties': {
        'intent': {'type': 'STRING', 'enum': RENEWAL_INTENTS},
        'evidence': {'type': 'ARRAY', 'items': {'type': 'STRING'}},
        'proposed_deposit': {'type': 'INTEGER', 'nullable': True},
        'proposed_rent': {'type': 'INTEGER', 'nullable': True},
        'proposed_fee': {'type': 'INTEGER', 'nullable': True},
        'move_out_date': {'type': 'STRING', 'nullable': True},
        'note': {'type': 'STRING'},
    },
    'required': ['intent', 'evidence', 'note'],
}


def _squash(t):
    return re.sub(r'\s+', '', str(t or ''))


def validate_renewal(data, bodies):
    """형식 검증 + 근거 문장이 실제 메시지에 있는지 확인(없는 문장은 버린다)."""
    if not isinstance(data, dict) or data.get('intent') not in RENEWAL_INTENTS:
        raise ValueError('갱신 의사 결과 형식이 올바르지 않습니다.')
    joined = [_squash(b) for b in bodies]
    ev = [str(e)[:500] for e in (data.get('evidence') or []) if isinstance(e, str) and _squash(e)]
    kept = [e for e in ev if any(_squash(e) in b for b in joined)]

    def money(k):
        x = data.get(k)
        if isinstance(x, str):
            x = re.sub(r'[,\s원]', '', x)
            x = int(x) if x.isdigit() else None
        return x if isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 10**11 else None

    return dict(intent=data['intent'], evidence=kept, dropped_evidence=len(ev) - len(kept),
                proposed_deposit=money('proposed_deposit'), proposed_rent=money('proposed_rent'), proposed_fee=money('proposed_fee'),
                move_out_date=_iso(data.get('move_out_date')), note=_text(data.get('note'), 1000))


def suggest_renewal(s, conv_id, user_id):
    ms = s.execute(
        select(conversation_messages).where(conversation_messages.c.conversation_id == conv_id)
        .order_by(conversation_messages.c.seq.desc(), conversation_messages.c.id.desc()).limit(300)
    ).mappings().all()
    if not ms:
        raise AIError('메시지가 없는 대화입니다.')
    who = {'in': '세입자', 'out': '관리자', 'memo': '메모'}
    ms = list(reversed(ms))
    lines = [f"[{m['sent_date'] or '날짜 미상'} {m['sent_time'] or m['time_text'] or ''}] {who[m['direction']]}: {m['body']}" for m in ms]
    text = (RENEWAL_PROMPT + '\n대화 기록:\n' + '\n'.join(lines))[-60000:]
    h = hashlib.sha256((RENEWAL_VERSION + text).encode()).hexdigest()
    same = s.execute(select(ai_jobs).where(ai_jobs.c.kind == 'renewal', ai_jobs.c.input_hash == h, ai_jobs.c.status == 'done')
                     .order_by(ai_jobs.c.id.desc())).mappings().first()
    if same:  # 대화가 그대로면 다시 호출하지 않는다
        return dict(same['result'], job_id=same['id'], reused=True)
    base = dict(kind='renewal', provider='gemini', model=gemini.settings()['model'], prompt_version=RENEWAL_VERSION,
                input_hash=h, user_id=user_id, started_at=now(), attempts=1)
    try:
        data, raw, u = gemini.generate([{'text': text}], RENEWAL_SCHEMA, timeout=90)
        try:
            result = validate_renewal(data, [m['body'] for m in ms if m['direction'] == 'in'] or [m['body'] for m in ms])
        except ValueError as e:
            raise AIError(str(e), raw=raw, usage=u)
    except AIError as e:
        s.execute(ai_jobs.insert().values(**base, status='failed', error=str(e)[:2000], response_raw=e.raw[:20000],
                                          result={'conversation_id': conv_id},
                                          input_tokens=e.usage.get('input_tokens', 0), output_tokens=e.usage.get('output_tokens', 0),
                                          cost_usd_micro=gemini.cost_micro(e.usage), finished_at=now()))
        raise
    result['conversation_id'] = conv_id
    result['messages'] = len(ms)
    job = s.execute(ai_jobs.insert().values(**base, status='done', result=result, response_raw=raw[:20000], input_tokens=u['input_tokens'],
                                            output_tokens=u['output_tokens'], cost_usd_micro=gemini.cost_micro(u), finished_at=now())
                    ).inserted_primary_key[0]
    return dict(result, job_id=job, reused=False)


def latest_renewal(s, conv_id):
    for j in s.execute(select(ai_jobs).where(ai_jobs.c.kind == 'renewal', ai_jobs.c.status == 'done')
                       .order_by(ai_jobs.c.id.desc()).limit(200)).mappings():
        if (j['result'] or {}).get('conversation_id') == conv_id:
            return dict(j['result'], job_id=j['id'], created_at=str(j['created_at']))
    return None
