// 화면 등록부와 그리기.
// 각 화면 모듈은 pages / roomTabs / actions 에 자기 항목을 등록한다(main.js가 모두 불러옴).

import { api, setUnauthorizedHandler } from './api.js';
import { S, clearCache } from './store.js';
import { $, btn, close, setAfterSave, toast } from './ui.js';
import { esc } from './util.js';

// name → { title, render(), load?() }
export const pages = {};
// [{ key, label, render(unitId), load?(unitId) }] — 호실 상세 탭 순서대로
export const roomTabs = [];
// 버튼 data-action 이름 → async (k, z, el)
export const actions = {};

const nav = [
  ['home', '⌂', '홈'],
  ['rooms', '▦', '호실'],
  ['inbox', '⇩', '수집함'],
  ['payments', '₩', '수납'],
  ['more', '☰', '더보기'],
];
const sideExtra = [
  ['renewals', '↻', '갱신'],
  ['files', '▧', '첨부자료'],
  ['leases', '▤', '계약'],
  ['transactions', '⇄', '입출금'],
  ['settlements', '▣', '정산'],
  ['tasks', '☑', '시설·일정'],
  ['messages', '✉', '대화'],
  ['import', '⇧', '가져오기'],
];

function navHtml(items) {
  return items
    .map(([p, icon, t]) => {
      const on = S.page === p || (S.page === 'room' && p === 'rooms') || (S.page === 'batch' && p === 'inbox');
      const n = p === 'inbox' && S.D.intake_open ? `<span class="navcount">${S.D.intake_open}</span>` : '';
      return `<button data-action="nav:${p}" class="${on ? 'active' : ''}"><span class="symbol">${icon}${n}</span>${t}</button>`;
    })
    .join('');
}

export function render() {
  if (!S.me) return pages.login.render();
  const p = pages[S.page] || pages.home;
  $('#app').innerHTML = `<div class="shell">
    <aside class="sidebar"><div class="brand"><span class="brandmark">N</span>NUNI RENT</div>
      <nav class="nav">${navHtml(nav.concat(sideExtra))}</nav><div class="spacer"></div>
      <div class="muted">${esc(S.me.display_name)} 관리자</div>${btn('로그아웃', 'logout', 'quiet')}</aside>
    <main class="main"><header class="top"><div><div class="eyebrow">NUNI RENT / PRIVATE</div><h1>${esc(p.title)}</h1></div>
      <div class="actions">${btn('새로고침', 'refresh', 'quiet')}<span class="desktoponly muted">${esc(S.me.display_name)}</span></div></header>
      ${p.render()}</main>
    <nav class="bottomnav">${navHtml(nav)}</nav></div>`;
}

// 현재 화면에 필요한 추가 자료를 받은 뒤 그린다.
export async function show() {
  const p = pages[S.page];
  if (p?.load) await p.load();
  if (S.page === 'room') {
    const t = roomTabs.find((x) => x.key === S.tab);
    if (t?.load) await t.load(S.roomId);
  }
  render();
}

// 서버에서 최신 장부를 다시 받는다(두 관리자가 같은 데이터를 보도록 화면 이동 때마다).
export async function refresh() {
  S.D = await api('/data');
  clearCache();
  await show();
}

export function go(page) {
  S.page = page;
  S.roomId = null;
  S.compareIds = [];
  return refresh();
}

setAfterSave(() => refresh());
setUnauthorizedHandler(() => {
  S.me = null;
  pages.login.render();
});

Object.assign(actions, {
  nav: (k) => go(k),
  room: (k) => {
    S.page = 'room';
    S.roomId = Number(k);
    S.tab = 'summary';
    S.compareIds = [];
    return show();
  },
  tab: (k) => {
    S.tab = k;
    return show();
  },
  refresh: async () => {
    await refresh();
    toast('최신 자료를 불러왔습니다.');
  },
  logout: async () => {
    const r = await api('/logout', 'POST');
    S.D = {};
    S.me = null;
    location.href = r.redirect || '/';
  },
  close: () => close(),
});
