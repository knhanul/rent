# 누니 임대관리 (NUNI RENT) v0.6

**개인용 모바일 웹서비스 / 기존 PostgreSQL 사용 / 두 관리자 공동 관리**

기존 원룸 장부와 퇴실 정산 업무를 대체하는 실행 가능한 MVP 소스입니다. 초기 설치 후 건물과 사용자 데이터를 직접 등록합니다. 실제 세입자 정보, 기존 엑셀 파일, 서버 비밀번호, 운영 데이터는 이 저장소에 포함하지 않습니다.

## 1. 구현 범위

- 누니 ID(카카오) 로그인·로그아웃(허용 목록에 있는 최대 2명), 동일 PostgreSQL 원장 공동 사용 — 비밀번호 로그인은 2026-12-10 제거(DEPLOY.md)
- 모바일 반응형 화면 및 PC 브라우저, 대시보드, 건물·호실·세입자·계약
- 갱신 의사(미확인/고민 중/갱신 희망/퇴실 희망), 확인일·재확인일·변경 조건·담당자·협의 이력, 갱신 계약 생성 및 이전 계약 보존
- 월별 청구, 부분 납부, 입금 배분 및 취소, 은행 CSV 가져오기, 입금자명 매칭 후보
- 호실별 사진 및 계약서 PDF, 분류·목적·촬영일(EXIF 또는 직접 입력)·등록일·등록자, 사진 비교, 원본 및 미리보기
- 전기·가스·수도 고객번호/계량기 번호, 검침값 및 사진 연결
- 세입자 대화 묶음(문자·카톡·통화 메모 직접 입력, 메신저형 보기, 요약 별도 보관), 시설 수리 및 일정·담당자, 변경 이력
- 사진 분류·촬영 목적·대화 주제 선택지 관리, 같은 파일(SHA-256) 재업로드 시 기존 원본 재사용
- 통합 수집함: 촬영·앨범·스마트폰 공유로 받은 자료를 원본으로 먼저 보관하고, 자료 유형·호실·계약을 직접 골라 등록(호실 사진, 대화 캡처, 계량기, 수리, 계약서 등). 층별 호실 선택, 최근 호실 추천, 묶음 나누기
- 앱 설치(PWA)와 공유 받기: 갤러리·카카오톡의 '공유 → 누니렌트'로 바로 수집함에 넣기
- AI(Google Gemini) 대화 캡처 글자 추출: 여러 장·긴 캡처의 겹침은 코드가 정리하고 애매하면 '중복 의심' 표시, 사용자가 확인·수정한 메시지만 등록. 대화 AI 요약(원문과 분리 표시). 키가 없거나 장애여도 나머지 기능은 그대로 동작
- 계량기 사진 AI 읽기 제안(사용자가 확인·수정해 등록), 검침 이상 경고(직전보다 작음·급증 등, 확인 후 저장), 공과금 고객번호 변경 이력, 고지서 AI 읽기 → 청구·납부 기록, 정산서에 입주·퇴실 검침 사용량, 입퇴실·수리 전후 사진 비교
- 계약 갱신 6개 상태·계약서 작성 여부·근거 대화 연결, 만기 예정 구간 목록, 대화에서 AI가 갱신 의사를 제안(확인해야 기록), 수리·정산·갱신에 대화·사진 연결, 호실 통합 업무 이력(유형·기간·계약·세입자 필터)
- 은행 거래내역 캡처 AI 읽기 → 거래 후보 확인(캡처 겹침·이미 등록된 거래는 중복으로 빼 두고 저장도 차단) → 입출금 등록(수납 배분은 직접), 계약서·영수증 AI 읽기(확인 후 반영), 첨부 하나를 여러 업무에 연결
- v0.6에서 v1.0까지 쓸 전체 DB 구조(통합 수집함, AI 분석 작업, 업무 연결, 공과금 고지서 등) — 개발 계획과 진행 현황은 `PLAN.md`
- 퇴실 보증금 정산 초안, 일할 월세 계산, 공제/추가 항목, 정산 확정·계약 종료, 브라우저 인쇄/PDF 저장
- 기존 엑셀 미리보기 및 가져오기, JSON 장부 내보내기

## 2. 기술 구성

FastAPI + SQLAlchemy + PostgreSQL(psycopg 3), HTML/CSS/JavaScript, Pillow, openpyxl. AI는 Google Gemini REST API를 서버에서 직접 호출(추가 패키지 없음, `.env` 의 `GEMINI_*`). 별도 npm 빌드가 없으며 프런트와 API가 같은 출처에서 제공됩니다. 초기 운영 단순화를 위해 이전 계획의 React/Node 대신 Python 단일 서비스로 구현했습니다. 향후 Android 앱에서 API를 재사용할 수 있습니다.

## 3. 실행 준비

Python 3.11~3.13 권장. 기존 PostgreSQL 서버에 이 앱 전용 DB 및 전용 역할을 생성하는 것을 권장합니다. 기존 타 서비스 DB에 직접 테이블을 생성하지 마세요. DBA 권한으로 psql 등에 접속해 예시를 실행합니다. 기존 DB가 있다면 생성 명령은 생략하고 별도 역할의 권한을 확인하세요.

```sql
CREATE ROLE nuni_rent LOGIN PASSWORD 'REPLACE_WITH_STRONG_PASSWORD';
CREATE DATABASE nuni_rent OWNER nuni_rent;
```

프로젝트 폴더에서:

```sh
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell에서는: .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
# Linux/macOS
cp .env.example .env
# Windows PowerShell: Copy-Item .env.example .env
```

`.env`를 실제 DB 주소로 수정합니다. 특수문자를 포함한 DB 비밀번호는 URL 인코딩합니다. DB 접속 주소·포트·인증 방식은 실제 서버에 맞춥니다. 로컬 개발 예시:

```dotenv
DATABASE_URL=postgresql+psycopg://nuni_rent:YOUR_PASSWORD@127.0.0.1:5432/nuni_rent
UPLOAD_DIR=./private_uploads
COOKIE_SECURE=false
PUBLIC_ORIGIN=http://127.0.0.1:8000
```

```sh
python manage.py init-db
# 로그인은 누니 ID(카카오)입니다. .env 에 NUNI_ID_* 와 RENT_ALLOWED_NUNI_SUBS(허용할 누니 회원 ID)를 넣으세요.
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

사용자 관리: `python manage.py list-users` / `disable-user --username nuni:<회원ID>` / `sign-out-all`. 접속 허용 목록은 `.env` 의 `RENT_ALLOWED_NUNI_SUBS`. 점검: `python manage.py stats`(표별 건수·입출금 합계) / `verify-files`(첨부 원본 존재·SHA-256 확인). 자세한 운영 방법은 `DEPLOY.md`.

## 4. 운영 배포(필수 확인)

- 인터넷에 직접 Uvicorn 포트나 PostgreSQL 포트를 공개하지 않습니다. HTTPS 역방향 프록시(Caddy/Nginx 등) 뒤에 Uvicorn을 배치하고 방화벽으로 DB 접속을 제한합니다.
- `.env`에 `COOKIE_SECURE=true`, `PUBLIC_ORIGIN=https://실제도메인` 지정. 로그인 요청은 프록시에서 요청 속도 제한을 적용하고, 가능하면 VPN 또는 허용된 접근망을 사용합니다.
- DB와 `UPLOAD_DIR`은 앱 전용 권한으로 관리합니다. 파일 폴더를 정적 파일 서버로 노출하지 않습니다. API 인증을 거쳐 파일을 내려받습니다. 업로드 최대 20MB (프록시도 해당 크기 이상 허용).
- `.env`, 실데이터, 원본 사진을 GitHub 또는 로그에 올리지 않습니다. 브라우저 저장소에 업무 데이터를 영구 캐시하지 않습니다(예외: 스마트폰 공유로 받은 파일은 업로드가 끝날 때까지만 임시 보관하고 바로 지움. 기본 건물·최근 호실 같은 화면 편의 설정만 기기에 기억). 서버 데이터와 백업은 저장소 암호화 및 접근제어를 적용하세요.
- 현재 두 관리자는 같은 데이터에 동일한 권한을 갖습니다. 회원 공개 가입, 고객별 테넌트 격리, 구독·결제는 구현하지 않았습니다. 공개 상용 배포 전 권한 분리, 개인정보 처리방침, 업로드 악성파일 검사, 보안 테스트가 필요합니다.

백업은 DB 덤프와 파일 디렉터리를 함께, 가능하면 서비스 쓰기를 중지한 상태에서 확보합니다.

```sh
pg_dump -Fc -h 127.0.0.1 -U nuni_rent -d nuni_rent -f rent_backup.dump
# private_uploads/ 전체도 별도 암호화 백업
```

복구 시 별도 테스트 DB에서 `pg_restore`와 파일 복원을 검증합니다(운영: `deploy/ovh/restore-check.sh`, 개발: `tools/restore_rehearsal.sh <작업폴더>` — 로컬 PostgreSQL 필요, `PGURL` 지정). JSON 내보내기는 업무 자료 열람용이며 완전한 복구 파일이 아닙니다. `manage.py init-db`는 없는 테이블만 만들며, DB 구조가 코드와 다르면 멈춥니다. 구조가 바뀐 버전으로 올릴 때는 백업 후 `manage.py reset-db --confirm "DELETE ALL RENT DATA"`로 초기화합니다(DEPLOY.md).

## 5. 기존 엑셀 이전

1. 호실 관리에서 건물(예: 트라움)을 등록합니다.
2. 더보기 → 엑셀 가져오기 → 현재 임대 장부 → 해당 건물 → `트라움.xlsx` 선택. 기본 시트는 `2026월세`입니다.
3. 미리보기에서 확인 후 가져옵니다. 실제 파일 기준 첫 13개 호실은 현재 계약 후보로 등록, 반복된 13개 행은 참고 이력으로 보존합니다. 기존 활성 계약이 있으면 덮어쓰지 않습니다.
4. 시작일·만기일·납부일·금액·공실/퇴실 상태를 실제 계약서와 대조합니다. 불완전한 날짜는 NULL, 월세/관리비 구분 미상은 NULL, 원본 월 납입 합계는 별도 저장합니다. 303호처럼 과거 정산 기록과 충돌할 가능성이 있는 계약은 직접 확인하세요. 과거 납부 메모는 입금 확정 자료로 자동 변환하지 않습니다.
5. 과거 임대 장부를 보존하려면 유형을 '과거 임대 장부 (참고 이력)'으로 바꾸고 시트 이름을 지정합니다. 시트 열 순서가 현재 장부와 다른 경우 원본 데이터 구조를 검토 후 변환해야 합니다. 모든 과거 시트의 열 배치에 대한 자동 매핑은 제공하지 않습니다.
6. `이사보증금정산.xlsx`는 유형 '이사보증금 정산'으로 가져옵니다. 실제 파일에서 28개 정산 구역을 인식합니다. 금액 부호 및 계약 연결이 불명확하므로 과거 참고 기록으로 보존하며 새 정산이나 수납을 생성하지 않습니다. 호실 상세의 전체 이력에서 확인합니다. 동일 파일/행/내용은 중복 제외합니다.

주민등록번호 형태 문자열은 가져오기 시 일부 마스킹하지만 모든 민감정보를 탐지하는 것은 아닙니다. 입력 전 원본을 점검하세요. 실제 Excel 파일은 ZIP에 포함하지 않습니다.

## 6. 기본 업무

- **계약 갱신**: 만기 대상 선택 → 세입자 의사 확인 → 날짜와 협의 내용을 기록 → 반복 저장 시 협의 이력이 누적 → 갱신 희망 상태에서 새 계약 확정. 새 계약 시작일이 미래면 예정 계약으로 저장되며, 시작일 도래 후 계약 메뉴에서 활성화합니다. 기존 계약은 종료 상태로 보존합니다. 법적 통지 기한은 자동 판정하지 않습니다.
- **월세**: 납부일이 입력되고 월 전체가 계약 기간에 포함되는 활성 계약만 월 청구 자동 생성합니다. 부분월·날짜 미확인·납부일 미입력 계약은 직접 청구합니다. 입금 등록/CSV 가져오기 후 청구에 배분(동일 입금자명 우선 표시)합니다. 청구 및 거래 잔액을 초과하지 못합니다. 잘못된 연결은 연결 내역에서 취소합니다.
- **사진**: 호실 → 사진·문서 → 등록. JPG/PNG/WebP 및 문서 PDF. 촬영일을 비워두면 EXIF 촬영일을 읽으며 없으면 미확인입니다. EXIF 촬영일은 시간대가 없을 수 있어 직접 확인하세요. 등록일은 서버 기록입니다. 사진 두 장을 선택하여 비교할 수 있습니다. 사진 수정은 메타데이터만 변경하고 원본은 유지합니다.
- **정산**: 관련 계약 선택 → 보증금 및 미수 내역 확인 → 일할 계산 기준일수와 항목 입력 → 초안 → 정산서 확인 → 실제 퇴실일 이후 확정. 반환액은 보증금 + 추가 반환 - 공제 항목. 정산 확정은 실제 송금과 동일하지 않으며 송금 증빙은 별도로 사진·문서에 등록합니다. 공제의 계약상/법률상 타당성은 관리자가 판단합니다.
- **공동 관리**: 로그인/메뉴 이동/저장/새로고침 시 같은 서버 데이터를 읽습니다. 별도 Drive 동기화나 실시간 공동 편집은 없습니다. 같은 항목을 동시에 수정하지 않는 운영 전제입니다.

## 7. 은행 CSV

`날짜,구분,금액,입금자,분류,비고,거래번호` 헤더, 날짜 `YYYY-MM-DD`, 구분 `입금` 또는 `출금`, 금액 양수 정수. 거래번호 선택 필드. 은행 원본 열을 이 형식으로 변경해 가져옵니다. 거래번호가 없고 내용이 완전히 같은 정상 거래 두 건은 중복으로 인식될 수 있으므로 검토가 필요합니다. 계좌별 원본 거래번호가 충돌할 수 있으므로 접두사에 계좌 별칭을 포함할 것을 권장합니다. CSV 예제는 `examples/bank-template.csv`입니다.

## 8. 프로젝트 구조

```
app/config.py            설정, 버전
app/db.py                전체 스키마, init-db / reset-db, 이전 구조 감지
app/core.py              DB 세션·인증·입력 검증·변경 이력
app/routes/              API: auth, data(기본 장부·이력·내보내기), ledger(장부·갱신·수납·정산),
                         files(사진·문서), conversations(대화), importer(엑셀·은행 CSV)
app/services/storage.py  원본 파일 저장(모든 업로드 공통): SHA-256 중복 재사용, EXIF, 미리보기
app/services/links.py    업무 연결(한 파일을 여러 업무에)
app/imports.py           기존 Excel 해석
app/nuni_auth.py         누니 ID(OIDC) 로그인
app/static/index.html    웹 앱 진입점
app/static/style.css     모바일/PC 반응형 UI
app/static/js/           빌드 없는 ES 모듈 (main.js → view.js 등록부 → pages/*.js 화면별)
manage.py                init-db, reset-db, 사용자 관리, stats, verify-files
tools/restore_rehearsal.sh  백업→복구 리허설(로컬 PostgreSQL)
tests/                   pytest (SQLite / PostgreSQL), tests/ui/ 브라우저 점검
CLAUDE.md                개발 원칙·구조 요약 (AI 개발 도구용)
PLAN.md                  개발 계획 및 진행 현황
```

## 9. 테스트 및 한계

```sh
python -m pip install pytest httpx
python -m pytest -q tests                      # 임시 SQLite
TEST_DATABASE_URL=postgresql+psycopg://user:pw@127.0.0.1:5432/nuni_rent_test python -m pytest -q tests
# 브라우저 점검 (Playwright + Chromium 필요): 임시 DB로 서버를 띄우고 모든 화면을 갤럭시 크기로 연다
python tests/ui/serve.py /tmp/rent-ui 8765 &
node tests/ui/smoke.mjs /tmp/rent-ui 8765
```

PostgreSQL 테스트 DB 이름은 `_test`로 끝나야 하며 테스트마다 모든 테이블을 지우고 다시 만듭니다. 운영 DB를 지정하지 마세요. 스마트폰 실기기 확인은 별도로 필요합니다.

단계별 진행 현황과 미검증 항목은 `PLAN.md`를 참고하세요. 실제 은행 API, Android 앱, Google Drive 저장, 구독·결제는 범위 밖입니다.
