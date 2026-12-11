# NUNI RENT — 작업 안내 (Claude용)

원룸 건물 트라움(TRAUM)을 운영하는 부부 2인이 스마트폰으로 쓰는 임대관리 웹서비스.
개발 계획·진행 현황은 `PLAN.md`, 운영 배포는 `DEPLOY.md`, 설치는 `README.md`.

## 반드시 지킬 원칙
1. **사용자가 결정한다**: 자료 유형, 건물·호실, 관련 계약, 대화 연결, 최종 등록 여부.
2. **AI는 추출·요약만 한다**: 운영 데이터(계약 상태, 수납 완료, 갱신 의사 등)를 확정하지 않는다. AI 결과는 `ai_jobs`에 원본과 분리해 두고, 장부에는 사용자가 확인한 값만 넣는다. 확인되지 않는 값은 `null`. 메시지 원문을 교정하지 않는다.
3. **정확성 > 자동화**: AI가 없어도 모든 기본 업무가 돼야 한다. 원본 파일은 바꾸거나 지우지 않는다. 이력은 덮어쓰지 않고 추가한다.

## 확정 사항
- AI 서비스는 **Google Gemini**(서버에서만 호출, 키는 `.env`의 `GEMINI_API_KEY`). 민감정보 마스킹은 하지 않는다(사용자 2인 전용).
- DB 마이그레이션 도구는 쓰지 않는다. v0.6 배포 때 한 번 `reset-db` 후 재입력. 이후 스키마 변경은 **새 테이블 또는 NULL 허용 컬럼 추가**만 한다(`init-db`가 이전 구조를 감지하면 멈춘다).
- 범위 밖: 네이티브 앱, 새 DB(Firebase 등), 결제·구독, 다중 사용자 가입, 실시간 공동 편집.

## 구조
```
app/config.py          환경 설정, 버전(APP_VERSION)
app/db.py              전체 스키마(SQLAlchemy Core), init_db / reset_db / schema_problems
app/core.py            DB 세션(요청=트랜잭션), 인증, 입력 검증 clean(), 변경 이력 record()
app/routes/*.py        API (auth, data, ledger, files, conversations, importer, intake=통합 수집함·공유)
app/services/storage.py  모든 업로드가 쓰는 원본 저장(SHA-256 중복 재사용, EXIF, 미리보기)
app/services/links.py    업무 연결(다대다) — 파일을 복제하지 않고 연결만 추가
app/services/gemini.py   Gemini REST 호출(urllib, 재시도, 사용량). 테스트는 gemini._post 를 가짜로 교체
app/services/ai.py       ai_jobs 작업(대화 추출·요약), 백그라운드 처리기 WORKER, 확인 화면 데이터 review()
app/services/convmerge.py 캡처 간 겹침·중복 의심 판단과 날짜·시각 해석(AI가 아닌 코드)
app/services/meters.py   검침값 점검 규칙(직전보다 작음·급증·계약 연결 등, AI 아님). app/routes/utilities.py 검침 점검·고객번호 변경
app/routes/work.py       업무 연결 API(/api/links, 직접 만든 'manual' 연결만 해제)와 호실 통합 업무 이력(/api/units/{id}/timeline)
app/services/banktx.py   은행 거래 날짜 해석·중복 판단(잔액/시각+상대 일치=중복, 구분 불가=의심). 캡처·직접 입력 모두 사용
app/static/js/         빌드 없는 ES 모듈. view.js 등록부(pages, roomTabs, actions)에 각 pages/*.js가 등록
                       upload.js(파일 선택·한 장씩 업로드), pwa.js(서비스워커·공유 처리), prefs.js(기기 편의 설정)
app/static/sw.js       서비스워커(화면 파일 네트워크 우선, 공유 파일 임시 보관). main.py가 빌드 id를 넣어 /sw.js로 제공
manage.py              init-db·reset-db·사용자 관리·stats(표별 건수)·verify-files(첨부 원본 SHA-256 점검)
tools/restore_rehearsal.sh  로컬 PG로 pg_dump→pg_restore→stats 비교→verify-files (운영용은 deploy/ovh/restore-check.sh)
tests/                 pytest (SQLite 기본, TEST_DATABASE_URL로 PostgreSQL), tests/ui/ Playwright 점검
```
- 프런트 버튼은 `data-action="이름:값:값"` → `actions[이름]`. 새 화면은 `pages.이름 = {title, render, load?}`, 호실 탭은 `addRoomTab({key,label,render,load?})`.
- 자료 등록은 모두 수집함 묶음(`intake_batches`)을 거친다: 호실 화면에서 바로 등록할 때도 `startBatch(pickFiles(), {source:'room', doc_type, unit_id})`. `pickFiles()`는 클릭 처리 안에서 await 전에 불러야 한다.
- AI 결과는 `ai_jobs.result`에만 둔다. 장부에는 확인 화면에서 사용자가 보낸 값(`register`의 `messages`)만 저장한다. 테스트는 `AI_WORKER=0` + `ai.run_pending()`.
- `/api/data`는 작은 기본 장부만 준다. 계속 쌓이는 자료(사진·대화·이력·AI)는 화면별 API + `load()`.
- `data-action`은 값 두 칸(k, z)만 넘긴다. 더 필요하면 `종류.번호.호실`처럼 점으로 묶는다(pages/links.js).
- 저장 전 사용자 확인이 필요한 경고는 HTTP 428 → 화면이 `confirm()` 후 `confirm_warnings: true`로 다시 보낸다(`ui.js` form, 수집함 등록).
- 새 API는 로그인 필요가 기본(`tests/test_security.py`가 모든 경로를 익명으로 호출해 401 확인). 공개가 필요하면 그 테스트의 PUBLIC에 이유와 함께 추가.
- 사용자 값은 항상 `esc()`. CSP가 인라인 스크립트·인라인 style 속성을 막는다(클래스 사용).

## 테스트
```bash
python -m pytest -q tests
TEST_DATABASE_URL=postgresql+psycopg://nuni_rent:<pw>@127.0.0.1:5432/nuni_rent_test python -m pytest -q tests
python tests/ui/serve.py /tmp/ui 8765 &   # 임시 DB+로그인 세션으로 서버
node tests/ui/smoke.mjs /tmp/ui 8765      # 모든 화면·탭을 Galaxy 크기로 열고 JS 오류·가로 넘침 검사 (작업 폴더는 매번 새로)
```
실제로 실행하지 않은 테스트를 통과했다고 쓰지 않는다. 실기기(갤럭시)·운영 서버 확인은 사용자 몫이며 PLAN.md에 "미검증"으로 표시한다.

## 작업 방식
- 단계별 브랜치·PR. 끝나면 PLAN.md 진행 현황(상태·테스트 결과·문제점)을 갱신한다.
- 운영 서버(OVH)·운영 DB에는 접근하지 않는다. 배포·초기화 명령은 문서로 안내만 한다.
- `.env`, 실데이터, API 키를 커밋하지 않는다. 의존성 추가는 꼭 필요할 때만.
