"""검침값 점검(코드 규칙, AI 아님): 직전 검침보다 작음, 평소보다 크게 늘어남, 입주·퇴실 검침의 계약 연결 등.

경고는 저장을 막지 않는다. 화면이 사용자에게 보여 주고 '그래도 저장'(confirm_warnings)을 받으면 저장한다.
같은 호실·같은 종류의 계량기는 고객번호가 바뀌어(계량기 기록이 나뉘어도) 한 흐름으로 비교한다.
"""
import re
from datetime import date

from sqlalchemy import select

from ..config import TODAY
from ..core import fail, one
from ..db import readings, utilities

NUMBER = re.compile(r'^\d+(\.\d+)?$')
RESET_KINDS = ('replaced', 'reset')
JUMP_RATIO = 5  # 하루 평균 사용량의 5배 이상이면 경고


def number(v):
    v = (v or '').strip().replace(',', '')
    if not NUMBER.match(v):
        fail('검침값은 숫자로 입력하세요(앞자리 0과 소수점은 그대로 둡니다).')
    return float(v)


def history(s, unit_id, kind, exclude_id=None):
    """같은 호실·종류 계량기의 검침 기록(날짜·id 순)."""
    q = (
        select(readings.c.id, readings.c.reading_date, readings.c.value, readings.c.kind, readings.c.unit_label)
        .join(utilities, utilities.c.id == readings.c.utility_id)
        .where(utilities.c.unit_id == unit_id, utilities.c.kind == kind)
        .order_by(readings.c.reading_date, readings.c.id)
    )
    out = [dict(r) for r in s.execute(q).mappings()]
    return [r for r in out if r['id'] != exclude_id]


def check(s, utility_id, value, reading_date, kind='regular', lease_id=None, exclude_id=None):
    """돌려줌: {previous, usage, warnings[]}. 숫자가 아니면 바로 오류."""
    util = one(s, utilities, utility_id)
    v = number(value)
    if isinstance(reading_date, str):
        try:
            reading_date = date.fromisoformat(reading_date)
        except ValueError:
            fail('검침일을 확인하세요.')
    reading_date = reading_date or TODAY()
    kind = kind or 'regular'
    past = [r for r in history(s, util['unit_id'], util['kind'], exclude_id) if r['reading_date'] <= reading_date]
    warnings = []
    prev = past[-1] if past else None
    usage = None
    if reading_date > TODAY():
        warnings.append('검침일이 오늘 이후입니다.')
    if prev and kind not in RESET_KINDS:
        pv = float(prev['value'])
        usage = round(v - pv, 3)
        if v < pv:
            warnings.append(f"직전 검침({prev['reading_date']} {prev['value']})보다 작습니다. 계량기 교체·초기화라면 검침 구분을 바꾸세요.")
        else:
            # 직전 두 검침 사이의 하루 평균 사용량과 비교 (교체·초기화 이후 구간만)
            resets = [i for i, r in enumerate(past) if r['kind'] in RESET_KINDS]
            base = past[resets[-1]:] if resets else past
            if len(base) >= 2:
                a, b = base[-2], base[-1]
                days = (b['reading_date'] - a['reading_date']).days
                per_day = (float(b['value']) - float(a['value'])) / days if days > 0 else 0
                gap = (reading_date - b['reading_date']).days
                if per_day > 0 and gap > 0 and usage > per_day * gap * JUMP_RATIO:
                    warnings.append(f'사용량({usage:g})이 평소({per_day * gap:.0f} 정도)보다 {usage / (per_day * gap):.0f}배 많습니다. 값을 다시 확인하세요.')
    if kind in ('move_in', 'move_out') and not lease_id:
        warnings.append('입주·퇴실 검침은 관련 계약을 연결해야 정산 화면에 나옵니다.')
    if util['ended_on'] and reading_date > util['ended_on']:
        warnings.append(f"이 계량기 기록은 {util['ended_on']}에 사용 종료되었습니다(고객번호 변경). 현재 기록을 선택하세요.")
    return dict(previous=prev and dict(date=str(prev['reading_date']), value=prev['value']), usage=usage, warnings=warnings)


def require_confirmed(result, v):
    """경고가 있으면 428로 알린다. 화면은 사용자에게 묻고 confirm_warnings=true로 다시 보낸다."""
    if result['warnings'] and not v.get('confirm_warnings'):
        fail(' / '.join(result['warnings']), 428)
