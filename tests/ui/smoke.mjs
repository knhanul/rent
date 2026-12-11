// UI 점검: 모든 화면·호실 탭을 열고 주요 등록 흐름을 실행한다. JS 오류가 나면 실패.
// 사용: node tests/ui/smoke.mjs <작업폴더> [포트]   (serve.py 실행 후)
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const work = process.argv[2];
const port = process.argv[3] || '8765';
const base = `http://127.0.0.1:${port}`;
const token = readFileSync(work + '/token', 'utf8').trim();
const shots = process.env.SHOTS || '';

const browser = await chromium.launch();
process.on('unhandledRejection', async (e) => {
  console.error('UI 점검 중단:', e.message.split('\n')[0], '| 마지막 알림:', await page.locator('#toast').textContent().catch(() => ''));
  process.exit(1);
});
const ctx = await browser.newContext({ ...devices['Galaxy S9+'] });
await ctx.addCookies([{ name: 'rent_session', value: token, url: base }]);
const page = await ctx.newPage();
const errors = [];
page.on('pageerror', (e) => errors.push('pageerror: ' + e.message));
// 428(경고 확인 필요)은 의도된 응답: 브라우저가 콘솔에 남기지만 오류가 아니다
page.on('console', (m) => m.type() === 'error' && !m.text().includes('status of 428') && errors.push('console: ' + m.text()));
const dialogs = [];
page.on('dialog', (d) => {
  dialogs.push(d.message());
  d.accept();
});

const snap = async (name) => shots && (await page.screenshot({ path: `${shots}/${name}.png`, fullPage: true }));
const click = (sel) => page.locator(sel).first().click();
const settle = () => page.waitForTimeout(250);
const tileCount = (n) => page.waitForFunction((n) => document.querySelectorAll('.tiles .tile').length === n, n, { timeout: 5000 }).catch(() => errors.push('expected ' + n + ' tiles'));
// 메뉴 위치와 무관하게 data-action 동작을 실행 (데스크톱 전용 메뉴도 점검)
const act = (action) =>
  page.evaluate((a) => {
    const b = document.createElement('button');
    b.dataset.action = a;
    document.body.append(b);
    b.click();
    b.remove();
  }, action);
// 모바일 화면 점검: 가로로 넘치면 오류, 너무 작은 버튼(36px 미만)은 목록으로 보고
const small = new Map();
const checkFit = async (name) => {
  const r = await page.evaluate(() => {
    const W = window.innerWidth;
    const over = document.documentElement.scrollWidth > W + 1;
    const wide = over
      ? [...document.querySelectorAll('main *, header *, nav *')]
          .filter((e) => e.getBoundingClientRect().right > W + 1 && !e.closest('.chips, .tabs, .scrollx'))
          .slice(0, 3)
          .map((e) => e.tagName + '.' + e.className)
      : [];
    const tiny = [...document.querySelectorAll('button, a[href], [data-action]')]
      .filter((e) => {
        const b = e.getBoundingClientRect();
        return b.width > 0 && b.height > 0 && (b.height < 36 || b.width < 36) && !e.closest('#modal[hidden]');
      })
      .map((e) => (e.textContent || e.getAttribute('aria-label') || '').trim().slice(0, 12));
    return { over, wide, tiny };
  });
  if (r.over) errors.push(`가로 넘침: ${name} ${r.wide.join(', ')}`);
  for (const t of r.tiny) small.set(t, (small.get(t) || new Set()).add(name));
};

await page.goto(base + '/');
await page.waitForSelector('.stats');
await snap('home');
for (const p of ['rooms', 'inbox', 'files', 'renewals', 'payments', 'more', 'tenants', 'leases', 'transactions', 'settlements', 'tasks', 'messages', 'history', 'options', 'import', 'ai']) {
  await act('nav:' + p);
  await settle();
  const h1 = await page.locator('h1').first().textContent();
  if (!h1 || h1 === 'undefined') errors.push('no title for ' + p);
  await checkFit('page-' + p);
  if (['messages', 'options'].includes(p)) await snap('page-' + p);
}
// 호실 상세: 모든 탭
await act('nav:rooms');
await settle();
await click('button.room:has-text("301")');
await settle();
const tabs = await page.locator('.tabs button').allTextContents();
for (const t of tabs) {
  await click(`.tabs button:has-text("${t}")`);
  await settle();
  await checkFit('room-' + t);
  if (t === '대화' || t === '사진·문서' || t === '기본정보') await snap('room-' + t.replace('·', ''));
}
// 대화 보기 → 메시지 추가 → 다시 열린 대화에 반영
await click('.tabs button:has-text("대화")');
await settle();
await click('[data-action^="conv:"] button');
await page.waitForSelector('.chat .bubble');
await snap('conversation');
await click('[data-action^="conv-msg:"]');
await page.fill('#field-body', '테스트 메시지 추가');
await click('#dialogform button[type=submit]');
await page.waitForSelector('.chat .bubble:has-text("테스트 메시지 추가")');
await click('#modal [data-action=close]');
// 새 대화 등록
await click('[data-action^="conv-new:"]');
await page.selectOption('#field-channel', 'sms');
await page.fill('#field-topic', '월세');
await page.fill('#field-body', '이번 달 월세 이체했습니다');
await click('#dialogform button[type=submit]');
await page.waitForSelector('.chat .bubble:has-text("이번 달 월세")');
await click('#modal [data-action=close]');
await settle();
const convCount = await page.locator('.convrow').count();
if (convCount !== 3) errors.push('expected 3 conversations, got ' + convCount);
// 선택지 추가
await act('opt-new:photo_category');
await page.fill('#field-value', '베란다');
await click('#dialogform button[type=submit]');
await settle();
// ── 수집함: 앨범에서 3장 → 유형·호실 선택 → 1장 나누기 → 각각 등록 ──
const pick = async (trigger, files) => {
  const [fc] = await Promise.all([page.waitForEvent('filechooser'), trigger()]);
  await fc.setFiles(files.map((f) => `${work}/${f}`));
};
await act('nav:inbox');
await page.waitForSelector('[data-action="inbox-pick:album"]');
await snap('inbox-empty');
await pick(() => click('[data-action="inbox-pick:album"]'), ['upload1.jpg', 'upload2.jpg', 'upload3.jpg']);
await page.waitForSelector('.tiles .tile:nth-child(3)');
await click('[data-action="b-type:room_photo"]');
await page.waitForSelector('[data-action="b-type:room_photo"].on');
await click('.floorrow button:has-text("302")');
await page.waitForSelector('.floorrow button.on:has-text("302")');
await page.fill('#field-category', '욕실');
await click('.tile:nth-child(3) .tilepick');
await page.waitForSelector('.tile.selected');
await snap('batch-edit');
await click('[data-action="b-split"]');
await tileCount(1);
await click('[data-action="b-type:other"]');
await page.waitForSelector('[data-action="b-type:other"].on');
await click('[data-action="b-register"]');
await page.waitForSelector('[data-action="inbox-pick:album"]');
// 남은 2장 묶음: 순서 바꾸기 후 등록
await click('.batchrow');
await tileCount(2);
const catKept = await page.inputValue('#field-category');
if (catKept !== '욕실') errors.push('category not kept after split: ' + catKept);
await click('.tile:nth-child(2) [data-action^="b-move:"]');
await settle();
await click('[data-action="b-register"]');
await page.waitForSelector('[data-action="inbox-pick:album"]');
const doneRows = await page.locator('.batchrow').count();
if (doneRows !== 2) errors.push('expected 2 done batches, got ' + doneRows);
await snap('inbox-done');
// 호실 화면에서 바로 등록 → 등록 후 호실 사진 탭으로 복귀
await act('nav:rooms');
await settle();
await click('button.room:has-text("302")');
await settle();
await click('.tabs button:has-text("사진·문서")');
await settle();
await pick(() => click('[data-action^="quick:room_photo:"]'), ['upload1.jpg']);
await page.waitForSelector('.tiles .tile');
if (!(await page.locator('.tile .reused').count())) errors.push('reused badge missing for already stored file');
await click('[data-action="b-register"]');
await page.waitForSelector('.tabs button.active:has-text("사진·문서")');
const photos302 = await page.locator('.photos .photo').count();
if (photos302 !== 3) errors.push('expected 3 files on 302 (reused file must not be duplicated), got ' + photos302);
await act('nav:files');
await page.waitForSelector('.photos .photo');
await snap('files');
// ── 2단계: 대화 캡처 2장 → AI 글자 추출(가짜 Gemini) → 확인·수정 → 등록 ──
await act('nav:inbox');
await page.waitForSelector('[data-action="inbox-pick:album"]');
await pick(() => click('[data-action="inbox-pick:album"]'), ['upload2.jpg', 'upload3.jpg']);
await tileCount(2);
await click('[data-action="b-type:conversation"]');
await page.waitForSelector('[data-action="b-type:conversation"].on');
await click('.floorrow button:has-text("301")');
await page.waitForSelector('.floorrow button.on:has-text("301")');
await page.fill('#field-title', '캡처 대화 점검');
await click('[data-action="b-analyze"]');
await page.waitForSelector('.chat.review .bubble', { timeout: 15000 });
const reviewed = await page.locator('.chat.review .bubble').count();
if (reviewed !== 5) errors.push('expected 5 reviewed messages, got ' + reviewed);
if (!(await page.locator('.chat.review .bubble.suspect').count())) errors.push('short overlap should be flagged suspect');
if (!(await page.locator('.notice.warnbox').count())) errors.push('room mismatch warning missing');
if ((await page.inputValue('#field-title')) !== '캡처 대화 점검') errors.push('title lost after analysis');
await snap('review');
await click('.chat.review .bubble.suspect [data-action^="rv-inc:"]');
await page.waitForSelector('.chat.review .bubble.off');
await click('.chat.review .bubble:last-child [data-action^="rv-edit:"]');
await page.fill('#field-body', '감사합니다!!');
await click('#dialogform button[type=submit]');
await page.waitForSelector('.chat.review .bubble:has-text("감사합니다!!")');
await click('[data-action="b-register"]');
await page.waitForSelector('[data-action="inbox-pick:album"]');
await act('nav:messages');
await page.waitForSelector('.convrow:has-text("캡처 대화 점검")');
await click('.convrow:has-text("캡처 대화 점검") button');
await page.waitForSelector('.chat .bubble:has-text("감사합니다!!")');
const saved = await page.locator('#modal .chat .bubble').count();
if (saved !== 4) errors.push('expected 4 saved messages (1 excluded), got ' + saved);
if ((await page.locator('#modal .captures img').count()) !== 2) errors.push('capture thumbnails missing');
await click('[data-action^="conv-sum:"]');
await page.waitForSelector('.summary:has-text("AI 요약")');
await snap('conversation-ai');
await click('#modal [data-action=close]');
await act('nav:ai');
await page.waitForSelector('[data-action="ai-test"]');
await click('[data-action="ai-test"]');
await page.waitForSelector('#toast:has-text("연결 성공")');
await snap('ai-settings');
// ── 3단계: 계량기 사진 → AI 읽기 제안 → 이 값 사용 → 등록(직전보다 작음 경고 확인) ──
await act('nav:rooms');
await settle();
await click('button.room:has-text("301")');
await settle();
await click('.tabs button:has-text("공과금")');
await page.waitForSelector('[data-action^="quickmeter:"]');
await pick(() => click('[data-action^="quickmeter:"]'), ['upload4.jpg']);
await page.waitForSelector('[data-action="b-analyze"]');
await click('[data-action="b-analyze"]');
await page.waitForSelector('[data-action="ex-use"]', { timeout: 15000 });
await snap('meter-review');
await click('[data-action="ex-use"]');
if ((await page.inputValue('#field-reading_value')) !== '01200') errors.push('meter suggestion not applied');
await click('[data-action="b-register"]');
await page.waitForSelector('.tabs button.active:has-text("공과금")');
await page.waitForSelector('.listrow:has-text("01200")');
if (!dialogs.some((m) => m.includes('직전'))) errors.push('decrease warning was not asked before saving');
if (!(await page.locator('.listrow:has-text("직전보다 34 작음")').count())) errors.push('usage delta missing');
// 고지서 사진 → AI 제안 → 청구 내역 등록
await pick(() => click('[data-action^="quickbill:"]'), ['upload5.jpg']);
await page.waitForSelector('[data-action="b-analyze"]');
await click('[data-action="b-analyze"]');
await page.waitForSelector('[data-action="ex-use"]', { timeout: 15000 });
await click('[data-action="ex-use"]');
if ((await page.inputValue('#field-amount')) !== '45230') errors.push('bill amount not applied');
await snap('bill-review');
await click('[data-action="b-register"]');
await page.waitForSelector('.tabs button.active:has-text("공과금")');
await page.waitForSelector('.listrow:has-text("45,230원")');
// 고객번호 변경 → 이전 기록은 이력으로
await click('[data-action^="utilchange:"]');
await page.fill('#field-customer_no', '5678');
await page.fill('#field-started_on', '2099-01-01');
await click('#dialogform button[type=submit]');
await page.waitForSelector('details:has-text("지난 고객번호 이력")');
await snap('utilities');
// 전후 사진 비교 (입주 시 / 퇴실 시)
await click('.tabs button:has-text("사진·문서")');
await page.waitForSelector('[data-action="cmpgroup"]');
await click('[data-action="cmpgroup"]');
await page.waitForSelector('#modal .cmpgrid img');
if ((await page.locator('#modal .cmpgrid img').count()) !== 2) errors.push('compare view should show 2 photos');
await snap('compare');
await click('#modal [data-action=close]');
// 정산 작성 화면에 계량기 검침 요약
await act('settle:');
await page.waitForSelector('#settle-meters');
if (!(await page.locator('#settle-meters').textContent())) errors.push('settlement meter summary empty');
await click('#modal [data-action=close]');
// ── 4단계: 만기 예정 목록 → 대화에서 AI 의사 찾기(제안) → 확인하고 기록 → 연결 자료 ──
await act('nav:renewals');
await page.waitForSelector('h3.bucket');
if (!(await page.locator('h3.bucket:has-text("31~60일")').count())) errors.push('expiry bucket missing');
await click('[data-action^="renewconv:"]');
await page.waitForSelector('#modal .card:has-text("재계약 문의") [data-action^="renewai:"]');
await click('#modal .card:has-text("재계약 문의") [data-action^="renewai:"]');
await page.waitForSelector('#modal .suggest:has-text("갱신 희망")', { timeout: 15000 });
await snap('renewal-ai');
{
  const before = await page.evaluate(() => fetch('/api/data').then((r) => r.json()).then((d) => d.renewals.length));
  if (before !== 0) errors.push('AI suggestion must not create a renewal record');
}
await click('[data-action^="renewfromai:"]');
await page.waitForSelector('#field-intent');
if ((await page.inputValue('#field-intent')) !== 'renew') errors.push('AI intent not prefilled');
await click('#dialogform button[type=submit]');
await page.waitForSelector('.renewcard .badge:has-text("갱신 희망")');
if (!(await page.locator('.renewcard .badge:has-text("계약서 미작성")').count())) errors.push('contract badge missing');
await snap('renewals');
await click('[data-action^="links:renewal."]');
await page.waitForSelector('#modal .linkrow:has-text("재계약 문의")');
await click('#modal [data-action=close]');
// 수리 업무에 사진 연결
await act('nav:rooms');
await settle();
await click('button.room:has-text("301")');
await settle();
await click('.tabs button:has-text("시설")');
await page.waitForSelector('[data-action^="links:task."]');
await click('[data-action^="links:task."]');
await page.waitForSelector('#modal [data-action^="linkadd:task."][data-action*=":file."]');
await click('#modal [data-action^="linkadd:task."][data-action*=":file."]');
await page.waitForSelector('#modal .linkrow .linkthumb');
await snap('task-links');
await click('#modal [data-action=close]');
// 업무 이력: 종류 필터
await click('.tabs button:has-text("업무 이력")');
await page.waitForSelector('.tl');
await snap('timeline');
await click('[data-action="tl:kind:renewal"]');
await page.waitForSelector('[data-action="tl:kind:renewal"].on');
const tlAll = await page.locator('.tl').count();
const tlRenew = await page.locator('.tl.tl-renewal').count();
if (!tlRenew || tlAll !== tlRenew) errors.push(`timeline filter: ${tlRenew}/${tlAll}`);
// ── 5단계: 은행 거래내역 캡처 → 거래 후보(겹침 제외) → 등록 → 수납 화면 ──
await act('nav:inbox');
await page.waitForSelector('[data-action="inbox-pick:album"]');
await pick(() => click('[data-action="inbox-pick:album"]'), ['upload1.jpg']);
await tileCount(1);
await click('[data-action="b-type:bank"]');
await page.waitForSelector('[data-action="b-analyze"]');
await click('[data-action="b-analyze"]');
await page.waitForSelector('.txrow', { timeout: 15000 });
const txAll = await page.locator('.txrow').count();
const txOff = await page.locator('.txrow.off').count();
if (txAll !== 3 || txOff !== 1) errors.push(`bank candidates: ${txAll} rows, ${txOff} excluded`);
await snap('bank-review');
await click('[data-action="b-register"]');
await page.waitForFunction(() => document.querySelector('h1')?.textContent.includes('수납'));
const txSaved = await page.evaluate(() => fetch('/api/data').then((r) => r.json()).then((d) => [d.transactions.length, d.allocations.length]));
if (txSaved[0] !== 2 || txSaved[1] !== 0) errors.push('bank register: ' + txSaved);
// 계약서 사진 → AI 제안 → 계약 정보에 반영(계약 수정 화면에서 저장)
await act('nav:inbox');
await page.waitForSelector('[data-action="inbox-pick:album"]');
await pick(() => click('[data-action="inbox-pick:album"]'), ['upload2.jpg']);
await tileCount(1);
await click('[data-action="b-type:contract"]');
await page.waitForSelector('[data-action="b-type:contract"].on');
await click('.floorrow button:has-text("301")');
await page.waitForSelector('[data-action^="b-lease:"]:not([data-action="b-lease:0"])');
await click('[data-action^="b-lease:"]:not([data-action="b-lease:0"])');
await page.waitForSelector('[data-action^="b-lease:"].on:not([data-action="b-lease:0"])');
await click('[data-action="b-analyze"]');
await page.waitForSelector('[data-action="ex-lease"]', { timeout: 15000 });
if (!(await page.locator('.notice.warnbox:has-text("월세")').count())) errors.push('contract diff warning missing');
await snap('contract-review');
await click('[data-action="ex-lease"]');
await page.waitForSelector('#field-rent');
if ((await page.inputValue('#field-rent')) !== '480000') errors.push('contract rent not prefilled');
await click('#dialogform button[type=submit]');
await settle();
await click('[data-action="b-register"]');
await page.waitForSelector('.tabs button.active, [data-action="inbox-pick:album"]');
// 영수증 → 수리 업무 연결·비용 반영
await act('nav:inbox');
await page.waitForSelector('[data-action="inbox-pick:album"]');
await pick(() => click('[data-action="inbox-pick:album"]'), ['upload3.jpg']);
await tileCount(1);
await click('[data-action="b-type:receipt"]');
await page.waitForSelector('[data-action="b-analyze"]');
await click('[data-action="b-analyze"]');
await page.waitForSelector('[data-action="ex-use"]', { timeout: 15000 });
await click('[data-action="ex-use"]');
if ((await page.inputValue('#field-amount')) !== '85000') errors.push('receipt amount not applied');
await page.selectOption('#field-task_id', { index: 1 });
await page.selectOption('#field-apply_cost', '1');
await snap('receipt-review');
await click('[data-action="b-register"]');
await page.waitForSelector('[data-action="inbox-pick:album"]');
const cost = await page.evaluate(() => fetch('/api/data').then((r) => r.json()).then((d) => d.tasks.map((t) => t.cost)));
if (!cost.includes(85000)) errors.push('receipt cost not applied: ' + cost);
const rentNow = await page.evaluate(() => fetch('/api/data').then((r) => r.json()).then((d) => d.leases[0].rent));
if (rentNow !== 480000) errors.push('lease not updated by user save: ' + rentNow);
// 첨부 다중 연결
await act('nav:files');
await page.waitForSelector('[data-action^="filelinks:"]');
await click('[data-action^="filelinks:"]');
await page.waitForSelector('#modal details');
await click('#modal details:has-text("입출금") summary');
await click('#modal details:has-text("입출금") [data-action^="filelink:"]');
await page.waitForSelector('#modal section:has-text("연결된 업무") .listrow:has-text("입출금 거래")');
await snap('file-links');
await click('#modal [data-action=close]');
// ── PWA: 서비스워커 등록 → 공유 받기(share_target) → 수집함 묶음 ──
await page.goto(base + '/');
await page.waitForSelector('.stats');
const ctl = await page.evaluate(async () => {
  await navigator.serviceWorker.ready;
  if (!navigator.serviceWorker.controller) await new Promise((r) => navigator.serviceWorker.addEventListener('controllerchange', r));
  return !!navigator.serviceWorker.controller;
});
if (!ctl) errors.push('service worker not controlling page');
const manifest = await page.evaluate(() => fetch('/manifest.webmanifest').then((r) => r.json()));
if (manifest.share_target?.action !== '/share-target') errors.push('manifest share_target missing');
const shareUrl = await page.evaluate(async () => {
  const img = await fetch('/api/files/1/content').then((r) => r.blob());
  const fd = new FormData();
  fd.append('text', '카톡 공유 텍스트');
  fd.append('files', new File([img], 'shared.jpg', { type: 'image/jpeg' }));
  const r = await fetch('/share-target', { method: 'POST', body: fd });
  return r.url;
});
if (!/\?share=/.test(shareUrl)) errors.push('share not handled by service worker: ' + shareUrl);
await page.goto(shareUrl);
await page.waitForSelector('.sharedtext');
await page.waitForSelector('.tiles .tile');
await snap('share-batch');
const left = await page.evaluate(async () => (await (await caches.open('rent-share')).keys()).length);
if (left) errors.push('share cache not cleared: ' + left);
// 자료가 쌓인 뒤 다시 모든 화면 폭 점검
await page.goto(base + '/');
await page.waitForSelector('.stats');
for (const p of ['home', 'rooms', 'inbox', 'files', 'renewals', 'payments', 'more', 'tenants', 'leases', 'transactions', 'settlements', 'tasks', 'messages', 'history', 'options', 'import', 'ai']) {
  await act('nav:' + p);
  await settle();
  await checkFit('after-' + p);
}
await act('nav:rooms');
await settle();
await click('button.room:has-text("302")');
await settle();
for (const t of await page.locator('.tabs button').allTextContents()) {
  await click(`.tabs button:has-text("${t}")`);
  await settle();
  await checkFit('after-room-' + t);
}
if (small.size) console.log('작은 터치 영역(36px 미만): ' + [...small].map(([t, w]) => `${t || '(빈 글자)'}×${w.size}`).join(' · '));

// 로그인 화면 (쿠키 없음)
const anon = await browser.newContext({ ...devices['Galaxy S9+'] });
const lp = await anon.newPage();
lp.on('pageerror', (e) => errors.push('login pageerror: ' + e.message));
await lp.goto(base + '/');
await lp.waitForSelector('#nuni-login');
const bg = await lp.locator('#nuni-login').evaluate((el) => getComputedStyle(el).backgroundColor);
if (bg !== 'rgb(254, 229, 0)') errors.push('kakao button color ' + bg);
if (shots) await lp.screenshot({ path: `${shots}/login.png` });

await browser.close();
if (errors.length) {
  console.error('UI 점검 실패:\n' + errors.join('\n'));
  process.exit(1);
}
console.log('UI 점검 통과: 화면', tabs.length, '개 탭 포함');
