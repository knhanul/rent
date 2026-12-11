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
const ctx = await browser.newContext({ ...devices['Galaxy S9+'] });
await ctx.addCookies([{ name: 'rent_session', value: token, url: base }]);
const page = await ctx.newPage();
const errors = [];
page.on('pageerror', (e) => errors.push('pageerror: ' + e.message));
page.on('console', (m) => m.type() === 'error' && errors.push('console: ' + m.text()));
page.on('dialog', (d) => d.accept());

const snap = async (name) => shots && (await page.screenshot({ path: `${shots}/${name}.png`, fullPage: true }));
const click = (sel) => page.locator(sel).first().click();
const settle = () => page.waitForTimeout(250);
// 메뉴 위치와 무관하게 data-action 동작을 실행 (데스크톱 전용 메뉴도 점검)
const act = (action) =>
  page.evaluate((a) => {
    const b = document.createElement('button');
    b.dataset.action = a;
    document.body.append(b);
    b.click();
    b.remove();
  }, action);

await page.goto(base + '/');
await page.waitForSelector('.stats');
await snap('home');
for (const p of ['rooms', 'renewals', 'payments', 'more', 'tenants', 'leases', 'transactions', 'settlements', 'tasks', 'messages', 'history', 'options', 'import']) {
  await act('nav:' + p);
  await settle();
  const h1 = await page.locator('h1').first().textContent();
  if (!h1 || h1 === 'undefined') errors.push('no title for ' + p);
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
if (convCount !== 2) errors.push('expected 2 conversations, got ' + convCount);
// 선택지 추가
await act('opt-new:photo_category');
await page.fill('#field-value', '베란다');
await click('#dialogform button[type=submit]');
await settle();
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
