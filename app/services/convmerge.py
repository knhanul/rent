"""캡처 여러 장(또는 긴 캡처를 자른 조각)에서 뽑은 메시지를 하나의 대화로 잇는다. AI가 아니라 코드가 판단한다.

- 연속된 두 목록의 경계에서 '앞 목록의 끝 k개 = 뒤 목록의 앞 k개'인 가장 긴 k를 찾는다.
  (보낸 쪽, 공백을 뺀 본문, 둘 다 보이면 시각까지 같아야 함)
- 확실한 겹침(2개 이상, 또는 충분히 긴 1개 + 시각 일치)만 뒤 목록에서 뺀다.
- 애매한 겹침(짧은 1개, 글자 몇 개만 다른 경우, 잘린 말풍선)은 지우지 않고 '중복 의심'으로 표시한다 → 사용자가 결정.
- 경계가 아닌 곳의 같은 문장(실제로 두 번 보낸 메시지)은 건드리지 않는다.
메시지: dict(direction, body, time_text, date_text, partial, ...) — 결과 메시지에는 dup('ok'|'suspect'|'duplicate')와 reason이 붙는다.
"""
import re
import unicodedata
from datetime import date
from difflib import SequenceMatcher

MAX_K = 40


def norm(body):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', body or '')).lower()


def norm_time(m):
    return parse_time(m.get('time_text') or '') or None


def match(a, b):
    """'same' / 'near' / None"""
    if a['direction'] != b['direction']:
        return None
    ta, tb = norm_time(a), norm_time(b)
    if ta and tb and ta != tb:
        return None
    x, y = norm(a['body']), norm(b['body'])
    if x == y:
        return 'same'
    if min(len(x), len(y)) >= 6 and SequenceMatcher(None, x, y).ratio() >= 0.85:
        return 'near'
    return None


def boundary(prev, nxt):
    """(겹친 개수 k, 확실한지). k=0이면 겹침 없음."""
    for k in range(min(len(prev), len(nxt), MAX_K), 0, -1):
        kinds = [match(prev[len(prev) - k + i], nxt[i]) for i in range(k)]
        if all(kinds):
            if 'near' in kinds:
                return k, False
            if k >= 2:
                return k, True
            m = nxt[0]
            timed = norm_time(m) and norm_time(prev[-1])
            return k, bool(timed and len(norm(m['body'])) >= 6)
    return 0, False


def _partial(a, b):
    """경계에서 잘린 말풍선: 같은 쪽이고 한 본문이 다른 본문의 앞/뒤 일부."""
    if a['direction'] != b['direction']:
        return False
    x, y = norm(a['body']), norm(b['body'])
    if min(len(x), len(y)) < 3 or x == y:
        return False
    short, long_ = sorted((x, y), key=len)
    if len(long_) - len(short) < 2:  # 마침표 하나 차이 등은 잘림이 아니라 읽기 차이
        return False
    return long_.startswith(short) or long_.endswith(short)


def _flag(m, dup, reason):
    if m.get('dup', 'ok') == 'ok' or dup == 'duplicate':
        m['dup'] = dup
        m['reason'] = reason


def join(lists):
    """여러 목록(이미지 순서)을 하나로. 각 메시지는 복사본에 dup/reason이 붙는다."""
    out = []
    for n, lst in enumerate(lists):
        cur = [dict(m, dup=m.get('dup', 'ok'), reason=m.get('reason', '')) for m in lst]
        for m in cur:
            if m.get('partial'):
                _flag(m, 'suspect', '이미지 끝에서 잘린 말풍선일 수 있음')
        if out and cur:
            if _partial(out[-1], cur[0]):  # 잘린 말풍선이 먼저: 짧은 쪽을 의심 표시
                shorter = out[-1] if len(norm(out[-1]['body'])) < len(norm(cur[0]['body'])) else cur[0]
                _flag(shorter, 'suspect', '경계에서 잘린 말풍선 (다른 쪽에 전체 문장이 있음)')
            else:
                k, sure = boundary(out, cur)
                if k and sure:
                    cur = cur[k:]
                elif k:
                    for m in cur[:k]:
                        _flag(m, 'suspect', f'{n}번째 이미지 끝과 같은 내용 (겹침 가능)')
        out.extend(cur)
    return out


def against_existing(existing, new):
    """기존 대화의 끝부분과 새 메시지의 앞부분이 겹치면 표시. 기존 메시지는 바꾸지 않는다."""
    new = [dict(m, dup=m.get('dup', 'ok'), reason=m.get('reason', '')) for m in new]
    if not existing or not new:
        return new
    k, sure = boundary(existing, new)
    for m in new[:k]:
        if sure:
            _flag(m, 'duplicate', '이미 등록된 대화의 마지막 부분과 같음')
        else:
            _flag(m, 'suspect', '이미 등록된 대화의 마지막 메시지와 같을 수 있음')
    return new


# ── 날짜·시각 원문 해석 (보이는 값만, 추정하지 않음) ─────────────────────
def parse_time(text):
    t = unicodedata.normalize('NFKC', text or '')
    m = re.search(r'(오전|오후|AM|PM|am|pm)?\s*(\d{1,2}):(\d{2})', t)
    if not m:
        return None
    h, mi = int(m.group(2)), int(m.group(3))
    ap = (m.group(1) or '').lower()
    if ap in ('오후', 'pm') and h < 12:
        h += 12
    if ap in ('오전', 'am') and h == 12:
        h = 0
    if h > 23 or mi > 59:
        return None
    return f'{h:02d}:{mi:02d}'


def parse_date(text, today):
    """'2026년 12월 3일 수요일', '2026.12.3', '12월 3일' 등. 연도가 없으면 오늘 기준 가장 가까운 과거 날짜."""
    t = unicodedata.normalize('NFKC', text or '')
    m = re.search(r'(\d{4})\s*[년./-]\s*(\d{1,2})\s*[월./-]\s*(\d{1,2})', t)
    try:
        if m:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        m = re.search(r'(\d{1,2})\s*월\s*(\d{1,2})\s*일', t)
        if m:
            d = date(today.year, int(m.group(1)), int(m.group(2)))
            return d if d <= today else date(today.year - 1, d.month, d.day)
    except ValueError:
        return None
    return None


def fill_dates(messages, today):
    """날짜 구분선은 아래 메시지 모두에 적용된다. 구분선이 보이기 전 메시지는 날짜 미상(None)."""
    cur = None
    for m in messages:
        d = parse_date(m.get('date_text') or '', today)
        if d:
            cur = d
        m['sent_date'] = cur.isoformat() if cur else None
        m['sent_time'] = parse_time(m.get('time_text') or '')
    return messages
