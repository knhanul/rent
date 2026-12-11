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
import threading
from datetime import datetime, timezone

from PIL import Image, ImageOps
from sqlalchemy import func, select, update

from .. import db
from ..config import KST, TODAY, UPLOAD
from ..db import ai_jobs, conversation_messages, conversations, files, intake_batches, intake_items, leases, now, tenants, units
from . import convmerge, gemini
from .gemini import AIError

log = logging.getLogger('rent.ai')

CONV_VERSION = 'conv-1'
SUMMARY_VERSION = 'sum-1'
AI_BATCH_STATES = ('queued', 'analyzing', 'review', 'failed')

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
def image_parts(raw, max_side=2048):
    """JPEG 조각 목록. 세로가 가로의 2.4배를 넘으면 가로 2배 높이로, 25%씩 겹치게 자른다."""
    im = Image.open(io.BytesIO(raw))
    im = ImageOps.exif_transpose(im).convert('RGB')
    w, h = im.size
    if w > 1280:
        im = im.resize((1280, round(h * 1280 / w)))
        w, h = im.size
    boxes = []
    if h <= w * 2.4:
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


# ── 작업 만들기 ───────────────────────────────────────────────
def input_hash(file_sha, kind, version):
    return hashlib.sha256(f'{file_sha}:{kind}:{version}'.encode()).hexdigest()


def latest_jobs(s, batch_id):
    """묶음의 파일별 최신 작업 {file_id: job}"""
    out = {}
    for j in s.execute(select(ai_jobs).where(ai_jobs.c.batch_id == batch_id).order_by(ai_jobs.c.id)).mappings():
        out[j['file_id']] = dict(j)
    return out


def enqueue_conversation(s, batch, user_id):
    """묶음의 이미지 중 아직 결과가 없거나 실패한 것만 작업으로 만든다. 같은 이미지의 이전 결과는 재사용."""
    cfg = gemini.settings()
    items = s.execute(
        select(intake_items.c.file_id, files.c.sha256, files.c.mime)
        .join(files, files.c.id == intake_items.c.file_id)
        .where(intake_items.c.batch_id == batch['id'])
        .order_by(intake_items.c.position, intake_items.c.id)
    ).mappings().all()
    current = latest_jobs(s, batch['id'])
    created = reused = 0
    for it in items:
        if not it['mime'].startswith('image/'):
            continue
        job = current.get(it['file_id'])
        if job and job['status'] in ('queued', 'running', 'done'):
            continue
        h = input_hash(it['sha256'], 'conversation', CONV_VERSION)
        prev = s.execute(
            select(ai_jobs).where(ai_jobs.c.input_hash == h, ai_jobs.c.status == 'done').order_by(ai_jobs.c.id.desc()).limit(1)
        ).mappings().first()
        base = dict(batch_id=batch['id'], file_id=it['file_id'], kind='conversation', provider='gemini',
                    prompt_version=CONV_VERSION, input_hash=h, user_id=user_id)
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
    if not b or b.status == 'done':
        return
    states = [j['status'] for j in latest_jobs(s, batch_id).values()]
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
    try:
        if job['kind'] != 'conversation' or not f:
            raise AIError('지원하지 않는 작업입니다.')
        parts = image_parts((UPLOAD / f.storage_key).read_bytes())
        results = []
        for jpg in parts:
            try:
                data, raw, u = gemini.generate(
                    [{'text': CONV_PROMPT}, {'inline_data': {'mime_type': 'image/jpeg', 'data': base64.b64encode(jpg).decode()}}],
                    CONV_SCHEMA,
                )
            except AIError as e:
                usage['input_tokens'] += e.usage.get('input_tokens', 0)
                usage['output_tokens'] += e.usage.get('output_tokens', 0)
                raws.append(e.raw)
                raise
            usage['input_tokens'] += u['input_tokens']
            usage['output_tokens'] += u['output_tokens']
            raws.append(raw)
            results.append(validate_conv(data))
        merged = dict(
            messages=convmerge.join([r['messages'] for r in results]),  # 긴 캡처 조각 사이 겹침 정리(의심 표시 유지)
            chat_title=next((r['chat_title'] for r in results if r['chat_title']), None),
            room_mentions=sorted({x for r in results for x in r['room_mentions']}),
            slices=len(parts),
        )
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
    items = s.execute(
        select(intake_items.c.file_id, files.c.mime)
        .join(files, files.c.id == intake_items.c.file_id)
        .where(intake_items.c.batch_id == batch['id'])
        .order_by(intake_items.c.position, intake_items.c.id)
    ).mappings().all()
    jobs = latest_jobs(s, batch['id'])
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
