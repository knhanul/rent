// AI 설정: 키 설정 여부(값은 보여 주지 않음), 모델, 이번 달 사용량·추정 비용·한도, 연결 테스트, 최근 작업

import { api } from '../api.js';
import { S, cached } from '../store.js';
import { btn, card, row, table, toast } from '../ui.js';
import { esc, fmt } from '../util.js';
import { actions, pages, show } from '../view.js';

const KIND = { conversation: '대화 캡처', summary: '대화 요약', test: '연결 테스트' };
const STATE = { queued: '대기', running: '실행 중', done: '완료', failed: '실패' };
const usd = (v) => '$' + Number(v || 0).toFixed(4);

function render() {
  const st = cached('ai:status');
  if (!st) return '';
  const m = st.month;
  const status = st.configured
    ? `<span class="badge good">키 설정됨</span>${st.over_limit ? ' <span class="badge bad">이번 달 한도 도달</span>' : ''}`
    : '<span class="badge warn">키 없음 — AI 기능 꺼짐</span>';
  const info =
    `<p>${status}</p>` +
    row('모델', st.model) +
    row('이번 달 사용', `호출 ${m.calls}회 · 입력 ${m.input_tokens.toLocaleString()} / 출력 ${m.output_tokens.toLocaleString()} 토큰`) +
    row('이번 달 추정 비용', `${usd(m.cost_usd)} / 한도 ${usd(st.limit_usd)}`) +
    row('단가(100만 토큰)', `입력 $${st.price_in} · 출력 $${st.price_out} — 공식 가격표와 다르면 서버 설정에서 수정`) +
    row('작업 처리기', st.worker ? '동작 중' : '멈춤(서버 재시작 필요)') +
    `<div class="notice">키·모델·단가·월 한도는 서버 <code>.env</code> 의 GEMINI_API_KEY, GEMINI_MODEL, GEMINI_PRICE_IN/OUT, AI_MONTHLY_LIMIT_USD 로 바꿉니다. 화면에는 키 값을 보여 주지 않습니다. 추정 비용은 토큰 수 × 단가로 계산한 값이라 실제 청구액과 다를 수 있습니다.</div>`;
  const recent = table(
    ['시각', '종류', '상태', '토큰(입력/출력)', '추정 비용', '오류'],
    st.recent.map((j) => [
      fmt(j.created_at),
      esc(KIND[j.kind] || j.kind),
      esc(j.status === 'done' && j.attempts === 0 ? '재사용' : STATE[j.status] || j.status),
      `${j.input_tokens}/${j.output_tokens}`,
      usd(j.cost_usd_micro / 1e6),
      `<span class="small break">${esc(j.error)}</span>`,
    ]),
  );
  return card('Gemini 연결', info, st.configured ? btn('연결 테스트', 'ai-test', 'primary') : '') + card('최근 AI 작업', recent);
}

pages.ai = {
  title: 'AI 설정',
  render,
  load: async () => {
    S.cache['ai:status'] = await api('/ai/status');
  },
};

Object.assign(actions, {
  'ai-test': async (k, z, el) => {
    el.disabled = true;
    el.textContent = '확인 중…';
    try {
      const r = await api('/ai/test', 'POST');
      toast(`연결 성공: ${r.model} 응답 "${r.reply}"`);
    } finally {
      await show();
    }
  },
});
