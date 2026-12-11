// 화면 편의 설정만 기기에 기억한다(업무 데이터는 저장하지 않음):
// 기본 건물, 최근 호실·자료 유형, 자료 유형별 마지막 등록 설정(분류·목적 등)
// 최근 값은 '추천'으로만 보여주고 자동으로 선택하지 않는다.

const KEY = 'rent.prefs.v1';

function read() {
  try {
    return JSON.parse(localStorage.getItem(KEY)) || {};
  } catch {
    return {};
  }
}
function write(p) {
  try {
    localStorage.setItem(KEY, JSON.stringify(p));
  } catch {
    /* 저장 공간이 없거나 막힌 경우: 기억 기능만 빠진다 */
  }
}

export const prefs = {
  get property() {
    return read().property || null;
  },
  set property(id) {
    write({ ...read(), property: id || null });
  },
  recentUnits: () => read().units || [],
  recentTypes: () => read().types || [],
  lastOptions: (docType) => (read().options || {})[docType] || null,
  remember(unitId, docType, options) {
    const p = read();
    const push = (arr, v) => (v ? [v, ...(arr || []).filter((x) => x !== v)].slice(0, 6) : arr || []);
    p.units = push(p.units, unitId);
    p.types = push(p.types, docType);
    if (docType && options) {
      // 매번 달라지는 값(검침값·날짜·제목·메모)은 기억하지 않는다
      const keep = Object.fromEntries(
        Object.entries(options).filter(([k, v]) => v !== '' && v != null && !['reading_value', 'reading_date', 'captured_at', 'title', 'note', 'task_title', 'task_id', 'utility_id', 'amount', 'period_start', 'period_end', 'due_date', 'paid_on', 'date', 'vendor', 'apply_cost', 'record_tx'].includes(k)),
      );
      p.options = { ...(p.options || {}), [docType]: keep };
    }
    write(p);
  },
};
