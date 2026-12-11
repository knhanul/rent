"""데이터베이스 연결과 전체 스키마.

v0.6에서 v1.0까지 필요한 구조를 한 번에 정의한다(PLAN.md 2.2).
이후 변경은 "새 테이블" 또는 "NULL 허용 컬럼 추가"로만 한다.
"""
import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.orm import sessionmaker

load_dotenv()

URL = os.environ.get('DATABASE_URL')
if not URL:
    raise RuntimeError('DATABASE_URL is required. Copy .env.example to .env.')
if not URL.startswith(('postgresql+psycopg://', 'sqlite://')):
    raise RuntimeError('Use postgresql+psycopg:// (SQLite only for tests).')
if URL.startswith('sqlite://') and os.getenv('ALLOW_SQLITE_TEST') != '1':
    raise RuntimeError('SQLite is for tests only.')

IS_SQLITE = URL.startswith('sqlite')
engine = create_engine(
    URL,
    pool_pre_ping=True,
    connect_args={'check_same_thread': False} if IS_SQLITE else {},
)
if IS_SQLITE:

    @event.listens_for(engine, 'connect')
    def _sqlite_fk(dbapi, _rec):
        dbapi.execute('PRAGMA foreign_keys=ON')


Session = sessionmaker(engine)
metadata = MetaData()


def now():
    return datetime.now(timezone.utc)


def col(name, type_, nullable=False, **kw):
    return Column(name, type_, nullable=nullable, **kw)


def fk(name, target, nullable=False):
    return Column(name, Integer, ForeignKey(target + '.id', ondelete='RESTRICT'), nullable=nullable)


def table(name, *cols):
    return Table(
        name,
        metadata,
        Column('id', Integer, primary_key=True),
        *cols,
        col('created_at', DateTime(timezone=True), default=now),
        col('updated_at', DateTime(timezone=True), default=now, onupdate=now),
    )


# ── 사용자·로그인 ───────────────────────────────────────────────
users = table(
    'users',
    col('username', String(80), unique=True),
    col('display_name', String(80)),
    col('password_hash', Text),
    col('active', Boolean, default=True),
)
sessions = table(
    'sessions',
    fk('user_id', 'users'),
    col('token_hash', String(64), unique=True),
    col('expires_at', DateTime(timezone=True)),
)

# ── 기본 장부 ──────────────────────────────────────────────────
properties = table(
    'properties',
    col('name', String(120)),
    col('address', Text, default=''),
    col('note', Text, default=''),
)
units = table(
    'units',
    fk('property_id', 'properties'),
    col('number', String(30)),
    col('floor', String(30), default=''),
    col('note', Text, default=''),
    UniqueConstraint('property_id', 'number'),
)
tenants = table(
    'tenants',
    col('name', String(120)),
    col('phone', String(80), default=''),
    col('note', Text, default=''),
)
leases = table(
    'leases',
    fk('unit_id', 'units'),
    fk('tenant_id', 'tenants'),
    fk('previous_lease_id', 'leases', True),
    col('start_date', Date, True),
    col('end_date', Date, True),
    col('deposit', BigInteger, True),
    col('rent', BigInteger, True),
    col('fee', BigInteger, True),
    col('agreed_total', BigInteger, True),
    col('due_day', Integer, True),
    col('status', String(30), default='active'),  # active / planned / ended
    col('note', Text, default=''),
)

# ── 계약 갱신 ─────────────────────────────────────────────────
# intent: unknown / thinking / renew / negotiating / leave / renewed
# stage:  open / negotiating / agreed / leave_planned / closed
renewals = table(
    'renewals',
    fk('lease_id', 'leases'),
    col('intent', String(30), default='unknown'),
    col('stage', String(30), default='open'),
    col('contact_date', Date, True),
    col('next_date', Date, True),
    col('proposed_deposit', BigInteger, True),
    col('proposed_rent', BigInteger, True),
    col('proposed_fee', BigInteger, True),
    col('contract_written', Boolean, default=False),
    col('note', Text, default=''),
    fk('assigned_to', 'users', True),
    UniqueConstraint('lease_id'),
)
renewal_events = table(
    'renewal_events',
    fk('renewal_id', 'renewals'),
    col('event_date', Date),
    col('intent', String(30)),
    col('stage', String(30)),
    col('proposed_deposit', BigInteger, True),
    col('proposed_rent', BigInteger, True),
    col('proposed_fee', BigInteger, True),
    col('note', Text),
    fk('user_id', 'users'),
)

# ── 월세·입출금 ────────────────────────────────────────────────
charges = table(
    'charges',
    fk('lease_id', 'leases'),
    col('month', String(7)),
    col('due_date', Date, True),
    col('amount', BigInteger),
    col('note', Text, default=''),
    UniqueConstraint('lease_id', 'month'),
)
transactions = table(
    'transactions',
    col('date', Date),
    col('time', String(8), True),  # HH:MM 또는 HH:MM:SS (은행 화면에 있을 때)
    col('direction', String(10)),  # in / out
    col('amount', BigInteger),
    col('payer', String(150), default=''),
    col('category', String(80), default=''),
    col('account', String(80), default=''),  # 계좌 별칭
    col('balance', BigInteger, True),  # 거래 후 잔액 (중복 판단 보조)
    col('note', Text, default=''),
    col('source', String(20), default='manual'),  # manual / csv / capture
    col('source_key', String(64), True, unique=True),
)
allocations = table(
    'allocations',
    fk('transaction_id', 'transactions'),
    fk('charge_id', 'charges'),
    col('amount', BigInteger),
    UniqueConstraint('transaction_id', 'charge_id'),
)

# ── 공과금·검침 ────────────────────────────────────────────────
# 고객번호·납입자번호가 바뀌면 기존 행에 ended_on을 넣고 새 행을 만든다(덮어쓰지 않음).
utilities = table(
    'utilities',
    fk('unit_id', 'units'),
    col('kind', String(30)),  # electric / gas / water / other
    col('customer_no', String(120), default=''),
    col('meter_no', String(120), default=''),
    col('provider', String(120), default=''),
    col('payer_name', String(120), default=''),
    col('started_on', Date, True),
    col('ended_on', Date, True),
    col('note', Text, default=''),
)
readings = table(
    'readings',
    fk('utility_id', 'utilities'),
    fk('lease_id', 'leases', True),
    col('reading_date', Date),
    col('value', String(40)),  # 앞자리 0·소수점 보존을 위해 문자열
    col('unit_label', String(10), default=''),  # kWh, m³ …
    col('kind', String(20), default='regular'),  # regular / move_in / move_out / replaced / reset
    col('source', String(20), default='manual'),  # manual / ai (AI 추출 후 사용자 확인)
    col('note', Text, default=''),
)
utility_bills = table(
    'utility_bills',
    fk('utility_id', 'utilities'),
    col('period_start', Date, True),
    col('period_end', Date, True),
    col('amount', BigInteger, True),
    col('due_date', Date, True),
    col('paid_on', Date, True),
    fk('transaction_id', 'transactions', True),
    col('note', Text, default=''),
)

# ── 시설·정산 ─────────────────────────────────────────────────
tasks = table(
    'tasks',
    fk('unit_id', 'units'),
    col('title', String(200)),
    col('kind', String(40)),
    col('status', String(30)),  # open / doing / done
    col('due_date', Date, True),
    col('cost', BigInteger, True),
    fk('assigned_to', 'users', True),
    col('note', Text, default=''),
)
settlements = table(
    'settlements',
    fk('lease_id', 'leases'),
    col('move_date', Date),
    col('deposit', BigInteger),
    col('items', JSON),
    col('refund', BigInteger),
    col('status', String(30)),  # draft / final
    col('note', Text, default=''),
)

# ── 첨부파일 (원본 보존, SHA-256으로 같은 파일 재사용) ──────────────
files = table(
    'files',
    col('sha256', String(64), unique=True),
    col('storage_key', String(80), unique=True),
    col('mime', String(80)),
    col('size', BigInteger),
    col('original_name', String(255), default=''),
    col('width', Integer, True),
    col('height', Integer, True),
    col('kind', String(30)),  # photo / document
    col('doc_type', String(30), True),  # 수집함 자료 유형 (room_photo, conversation, bank …) — 등록 시 지정
    fk('unit_id', 'units', True),  # 건물 전체 자료나 호실 미지정 자료는 NULL
    fk('lease_id', 'leases', True),
    col('title', String(200), default=''),
    col('category', String(80), default=''),
    col('purpose', String(80), default=''),
    col('captured_at', String(35), True),
    col('capture_source', String(30), default='unknown'),  # exif / manual / unknown
    col('note', Text, default=''),
    fk('user_id', 'users'),
)

# 업무 연결(다대다). 파일을 복제하지 않고 연결만 추가한다.
# 종류: file, conversation, renewal, task, settlement, reading, bill, transaction, lease
links = table(
    'links',
    col('a_type', String(20)),
    col('a_id', Integer),
    col('b_type', String(20)),
    col('b_id', Integer),
    col('role', String(40), default=''),
    fk('user_id', 'users'),
    UniqueConstraint('a_type', 'a_id', 'b_type', 'b_id'),
)

# ── 세입자 대화 ────────────────────────────────────────────────
conversations = table(
    'conversations',
    fk('unit_id', 'units', True),
    fk('lease_id', 'leases', True),
    col('channel', String(30), default='sms'),  # sms / kakao / call / other
    col('topic', String(80), default=''),  # 계약 갱신, 퇴실, 청소, 월세, 시설 수리 …
    col('title', String(200), default=''),
    col('counterpart', String(120), default=''),
    col('summary', Text, default=''),  # 원문과 분리된 요약
    col('summary_source', String(20), default=''),  # '' / ai / manual
    col('last_message_date', Date, True),
    fk('user_id', 'users'),
)
conversation_messages = table(
    'conversation_messages',
    fk('conversation_id', 'conversations'),
    col('seq', Integer),  # 정렬 순서 (간격을 두고 부여)
    col('direction', String(10)),  # in(세입자) / out(관리자) / memo
    col('sent_date', Date, True),  # 확인 불가 시 NULL
    col('sent_time', String(8), True),
    col('time_text', String(60), default=''),  # 캡처에 보인 시각 원문
    col('sender_name', String(120), default=''),
    col('body', Text),  # 원문 그대로 (교정·각색 금지)
    fk('file_id', 'files', True),  # 근거 원본 이미지
    col('origin', String(10), default='manual'),  # manual / ocr
    col('dup_state', String(12), default='ok'),  # ok / suspect / duplicate
    fk('user_id', 'users'),
)

# ── 통합 수집함 (공통 자료 등록) ─────────────────────────────────
# status: held(임시 보관) / needs_info(등록 정보 확인 필요) / queued(분석 대기)
#         analyzing(분석 중) / review(분석 완료·확인 필요) / failed(분석 실패) / done(등록 완료)
intake_batches = table(
    'intake_batches',
    col('status', String(20), default='held'),
    col('doc_type', String(30), True),  # conversation / room_photo / meter_electric / meter_gas / bank / bill / contract / repair / other
    col('source', String(20), default='inbox'),  # share / inbox / room
    fk('property_id', 'properties', True),
    fk('unit_id', 'units', True),
    fk('lease_id', 'leases', True),
    fk('conversation_id', 'conversations', True),  # 기존 대화에 추가할 때
    col('options', JSON, default=dict),  # 분류·촬영 목적·AI 분석 안 함 등
    col('shared_text', Text, default=''),
    col('note', Text, default=''),
    col('result', JSON, default=dict),  # 등록 결과 (생성된 기록 id)
    col('completed_at', DateTime(timezone=True), True),
    fk('user_id', 'users'),
)
intake_items = table(
    'intake_items',
    fk('batch_id', 'intake_batches'),
    fk('file_id', 'files'),
    col('position', Integer, default=0),
    col('reused', Boolean, default=False),  # 이미 저장돼 있던 파일(같은 SHA-256)을 다시 받은 경우
    UniqueConstraint('batch_id', 'file_id'),
)

# ── AI 분석 작업 (결과는 원본과 분리 보관, 장부에는 사용자 확정값만) ─────
ai_jobs = table(
    'ai_jobs',
    fk('batch_id', 'intake_batches', True),
    fk('file_id', 'files', True),
    col('kind', String(30)),  # conversation / meter / bill / bank / contract / summary …
    col('provider', String(20), default='gemini'),
    col('model', String(80), default=''),
    col('prompt_version', String(20), default=''),
    col('input_hash', String(64), default=''),  # 같은 입력 재분석 방지
    col('status', String(20), default='queued'),  # queued / running / done / failed
    col('attempts', Integer, default=0),
    col('response_raw', Text, default=''),
    col('result', JSON, True),
    col('error', Text, default=''),
    col('input_tokens', Integer, default=0),
    col('output_tokens', Integer, default=0),
    col('cost_usd_micro', BigInteger, default=0),  # 추정 비용 (백만분의 1달러)
    col('started_at', DateTime(timezone=True), True),
    col('finished_at', DateTime(timezone=True), True),
    fk('user_id', 'users'),
)

# ── 사용자 정의 선택지 (사진 분류·촬영 목적·대화 주제) ──────────────
options = table(
    'options',
    col('kind', String(30)),  # photo_category / photo_purpose / topic
    col('value', String(80)),
    col('position', Integer, default=0),
    col('active', Boolean, default=True),
    UniqueConstraint('kind', 'value'),
)
DEFAULT_OPTIONS = {
    'photo_category': ['방 내부', '주방', '화장실', '현관', '벽지', '바닥', '에어컨', '냉장고', '세탁기', '보일러', '기타'],
    'photo_purpose': ['입주 전', '입주 시', '퇴실', '정기점검', '수리 전', '수리 후', '기타'],
    'topic': ['계약 갱신', '퇴실', '청소', '월세', '시설 수리', '보증금 정산', '기타'],
}

# ── 이력 ─────────────────────────────────────────────────────
audit = table(
    'audit',
    fk('user_id', 'users'),
    col('entity', String(40)),
    col('entity_id', Integer),
    fk('unit_id', 'units', True),
    col('action', String(40)),
    col('summary', Text),
    col('changes', JSON, default=dict),
)
legacy = table(
    'legacy',
    fk('unit_id', 'units', True),
    col('source', String(120)),
    col('sheet', String(120)),
    col('row_number', Integer),
    col('payload', JSON),
    col('source_key', String(64), unique=True),
)


def seed_options(conn):
    """기본 선택지를 넣는다. 이미 있으면 건너뛴다(반복 실행 안전)."""
    from sqlalchemy import insert, select

    existing = {(r.kind, r.value) for r in conn.execute(select(options.c.kind, options.c.value))}
    for kind, values in DEFAULT_OPTIONS.items():
        for i, value in enumerate(values):
            if (kind, value) not in existing:
                conn.execute(insert(options).values(kind=kind, value=value, position=i * 10))


class SchemaMismatch(RuntimeError):
    pass


def schema_problems():
    """DB에 있는 테이블에 이 버전이 쓰는 컬럼이 빠져 있으면 목록을 돌려준다."""
    from sqlalchemy import inspect

    insp = inspect(engine)
    existing = set(insp.get_table_names())
    problems = []
    for t in metadata.sorted_tables:
        if t.name not in existing:
            continue
        have = {c['name'] for c in insp.get_columns(t.name)}
        missing = [c.name for c in t.columns if c.name not in have]
        if missing:
            problems.append(f'{t.name}: {", ".join(missing)}')
    return problems


def init_db():
    """없는 테이블만 만들고 기본 선택지를 채운다. 기존 데이터는 건드리지 않는다.

    이전 버전 구조의 테이블이 남아 있으면 아무것도 바꾸지 않고 멈춘다(deploy.sh 중단 → 기존 컨테이너 유지).
    """
    problems = schema_problems()
    if problems:
        raise SchemaMismatch(
            '이전 버전 DB 구조입니다. 백업 후 `python manage.py reset-db` 가 필요합니다.\n  ' + '\n  '.join(problems)
        )
    metadata.create_all(engine)
    with engine.begin() as conn:
        seed_options(conn)


def reset_db():
    """DB의 모든 테이블(이전 버전에만 있던 테이블 포함)을 지우고 새로 만든다. 되돌릴 수 없다."""
    current = MetaData()
    current.reflect(engine)
    with engine.connect() as conn:
        if IS_SQLITE:  # SQLite는 자기 참조 행(이전 계약)이 있으면 DROP을 거부한다
            conn.exec_driver_sql('PRAGMA foreign_keys=OFF')
        current.drop_all(conn)
        conn.commit()
        if IS_SQLITE:
            conn.exec_driver_sql('PRAGMA foreign_keys=ON')
    metadata.create_all(engine)
    with engine.begin() as conn:
        seed_options(conn)
