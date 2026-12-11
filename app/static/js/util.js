// 공통 서식 도우미 (화면 상태와 무관한 순수 함수)

export const esc = (v) =>
  String(v ?? '').replace(/[&<>"']/g, (x) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[x]);

export const money = (v) => (v == null ? '미입력' : Number(v).toLocaleString('ko-KR') + '원');

// 한국 시간 기준 오늘 (YYYY-MM-DD)
export const today = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul' }).format(new Date());
export const month = () => today().slice(0, 7);

// 시간대가 있는 값은 한국 시간으로, 없는 값은 그대로 'YYYY-MM-DD HH:MM'
export const fmt = (v) => {
  if (!v) return '미입력';
  const s = String(v);
  if (/[TZ+]/.test(s) && /(Z|[+-]\d\d:\d\d)$/.test(s)) {
    return esc(
      new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul', dateStyle: 'short', timeStyle: 'short' }).format(new Date(v)),
    );
  }
  return esc(s.replace('T', ' ').slice(0, 16));
};

export function addDays(n, from = today()) {
  const d = new Date(from + 'T12:00:00Z');
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

export const labels = {
  active: '입주 중',
  vacant: '공실',
  ended: '종료',
  planned: '입주 예정',
  unknown: '미확인',
  thinking: '고민 중',
  renew: '갱신 희망',
  negotiating: '협의 중',
  leave: '퇴실 희망',
  renewed: '갱신 완료',
  open: '미처리',
  agreed: '조건 합의',
  leave_planned: '퇴실 예정',
  closed: '완료',
  in: '입금',
  out: '출금',
  electric: '전기',
  gas: '가스',
  water: '수도',
  other: '기타',
  sms: '문자',
  kakao: '카카오톡',
  call: '통화',
  memo: '메모',
  doing: '진행 중',
  done: '완료',
  draft: '초안',
  final: '확정',
  regular: '정기 검침',
  move_in: '입주 검침',
  move_out: '퇴실 검침',
  replaced: '계량기 교체',
  reset: '계량기 초기화',
  photo_category: '사진 분류',
  photo_purpose: '촬영 목적',
  topic: '대화 주제',
};
export const lab = (v) => labels[v] || v || '—';
