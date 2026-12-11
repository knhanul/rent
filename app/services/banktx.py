"""은행 거래 후보의 날짜 해석과 중복 판단(AI가 아닌 코드).

중복 기준: 같은 날짜·금액·입출금 방향에서
- 거래 후 잔액이 둘 다 있고 같으면 → 중복(같은 거래)
- 시각이 둘 다 있고 같으며 상대(입금자) 이름도 맞으면 → 중복
- 시각·잔액·상대 중 하나라도 둘 다 있는데 다르면 → 다른 거래
- 그 밖에 구분할 정보가 없으면 → 중복 의심(사용자가 판단)
"""
import re
from datetime import date

from sqlalchemy import select

from ..config import TODAY
from ..core import digest
from ..db import transactions


def payer_key(p):
    return re.sub(r'[\s().,\-㈜]|주식회사', '', str(p or '')).lower()


def _payer_same(a, b):
    a, b = payer_key(a), payer_key(b)
    return a == b or (len(a) >= 2 and len(b) >= 2 and (a in b or b in a))  # 은행 화면은 이름을 줄여 보여 주기도 한다


def _hm(t):
    t = str(t or '')
    return t[:5] if re.match(r'^\d{2}:\d{2}', t) else ''


def compare(a, b):
    """두 거래가 같은지: 'duplicate' / 'suspect' / None(다른 거래)."""
    if str(a['date']) != str(b['date']) or int(a['amount']) != int(b['amount']) or a['direction'] != b['direction']:
        return None
    ta, tb = _hm(a.get('time')), _hm(b.get('time'))
    ba, bb = a.get('balance'), b.get('balance')
    pa, pb = payer_key(a.get('payer')), payer_key(b.get('payer'))
    if (ta and tb and ta != tb) or (ba is not None and bb is not None and int(ba) != int(bb)) or (pa and pb and not _payer_same(pa, pb)):
        return None
    if ba is not None and bb is not None:
        return 'duplicate'
    if ta and tb and pa and pb:
        return 'duplicate'
    return 'suspect'


def source_key(x):
    """시각과 잔액이 모두 있을 때만 확실한 고유 키(같은 거래 두 번 저장 차단)."""
    if not _hm(x.get('time')) or x.get('balance') is None:
        return None
    return digest(f"tx:{x['date']}|{_hm(x['time'])}|{x['direction']}|{int(x['amount'])}|{int(x['balance'])}")


def existing_match(s, x, exclude_id=None):
    """장부의 거래와 비교. (상태, 거래) — 가장 강한 판정 하나."""
    day = x['date'] if isinstance(x['date'], date) else date.fromisoformat(str(x['date']))
    q = select(transactions).where(transactions.c.date == day, transactions.c.amount == int(x['amount']),
                                   transactions.c.direction == x['direction'])
    best = (None, None)
    for t in s.execute(q).mappings():
        if exclude_id and t['id'] == exclude_id:
            continue
        r = compare(x, t)
        if r == 'duplicate':
            return r, t
        if r == 'suspect' and not best[0]:
            best = (r, t)
    return best


def describe(t):
    return f"{t['date']} {_hm(t.get('time'))} {'입금' if t['direction'] == 'in' else '출금'} {int(t['amount']):,}원 {t.get('payer') or ''}".replace('  ', ' ').strip()


# ── 날짜 해석: 은행 화면은 '11.28', '2026.11.28', '11월 28일' 등으로 보인다 ──
def parse_date(text, today=None):
    """연도가 없으면 올해로 보고, 그 날짜가 오늘보다 뒤면 작년으로 본다(최근 거래 화면 기준)."""
    today = today or TODAY()
    t = str(text or '').strip()
    m = re.search(r'(20\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})', t)
    try:
        if m:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        m = re.search(r'(?<!\d)(\d{2})\s*[.\-/]\s*(\d{1,2})\s*[.\-/]\s*(\d{1,2})(?!\d)', t)  # 26.11.28
        if m:
            return date(2000 + int(m[1]), int(m[2]), int(m[3])).isoformat()
        m = re.search(r'(?<!\d)(\d{1,2})\s*[.\-/월]\s*(\d{1,2})', t)
        if m:
            d = date(today.year, int(m[1]), int(m[2]))
            if d > today:
                d = date(today.year - 1, int(m[1]), int(m[2]))
            return d.isoformat()
    except ValueError:
        return None
    return None


def parse_time(text):
    m = re.search(r'(\d{1,2}):(\d{2})(?::(\d{2}))?', str(text or ''))
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        return None
    return f'{int(m[1]):02d}:{m[2]}' + (f':{m[3]}' if m[3] else '')
