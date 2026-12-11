// 더보기: 관리 메뉴, 선택지(사진 분류·촬영 목적·대화 주제) 관리, 계정, 내보내기

import { api } from '../api.js';
import { canInstall, install } from '../pwa.js';
import { S, list } from '../store.js';
import { btn, card, field, form, row } from '../ui.js';
import { esc, lab } from '../util.js';
import { actions, pages, refresh } from '../view.js';

const MENU = [
  ['inbox', '수집함 (자료 등록)'],
  ['renewals', '계약 갱신'],
  ['files', '첨부자료'],
  ['tenants', '세입자'],
  ['leases', '계약'],
  ['transactions', '은행 입출금'],
  ['settlements', '입퇴실 정산'],
  ['tasks', '시설 및 일정'],
  ['messages', '세입자 대화'],
  ['history', '변경 이력'],
  ['options', '선택지 관리'],
  ['ai', 'AI 설정·사용량'],
  ['import', '엑셀 가져오기'],
];
const OPTION_KINDS = ['photo_category', 'photo_purpose', 'topic'];

function morePage() {
  return (
    card('관리 메뉴', MENU.map(([k, t]) => row(t, '', btn('열기', 'nav:' + k))).join('')) +
    card(
      '계정 및 데이터',
      row(S.me.display_name, '공동 관리자', btn('로그아웃', 'logout')) +
        (canInstall() ? row('앱 설치', '홈 화면에 추가하면 갤러리·카카오톡에서 바로 공유할 수 있습니다', btn('설치', 'install', 'primary')) : '') +
        row('데이터 내보내기', 'JSON 장부 (사진 파일 별도 백업)', `<a class="btn" href="/api/export">다운로드</a>`) +
        `<div class="muted version">NUNI RENT v${esc(S.D.version || '')}</div>`,
    )
  );
}

function optionsPage() {
  return OPTION_KINDS.map((kind) => {
    const chips = list('options')
      .filter((o) => o.kind === kind)
      .map((o) => `<button type="button" class="chip ${o.active ? '' : 'off'}" data-action="opt-toggle:${o.id}" title="눌러서 사용/숨김 전환">${esc(o.value)}</button>`)
      .join('');
    return card(
      lab(kind),
      `<div class="notice">항목을 누르면 사용/숨김이 바뀝니다. 숨겨도 이미 기록된 값은 그대로 남습니다.</div><div class="chips">${chips}</div>`,
      btn('항목 추가', 'opt-new:' + kind, 'primary'),
    );
  }).join('');
}

pages.more = { title: '운영 관리', render: morePage };
pages.options = { title: '선택지 관리', render: optionsPage };

Object.assign(actions, {
  install: () => install(),
  'opt-new': (kind) => {
    const last = Math.max(0, ...list('options').filter((o) => o.kind === kind).map((o) => o.position));
    form(lab(kind) + ' 추가', [field('value', '이름', 'text', null, true)], {}, (x) =>
      api('/items/options', 'POST', { kind, value: x.value, position: last + 10 }),
    );
  },
  'opt-toggle': async (k) => {
    const o = list('options').find((x) => x.id === Number(k));
    await api('/items/options/' + o.id, 'PUT', { active: !o.active });
    await refresh();
  },
});
