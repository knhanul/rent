# 운영 배포 — OVH (2026-12-10 부터)

> 누니 임대관리(NUNI RENT, 현재 v0.6)는 **OVH 51.79.248.184** 에서 `rent.nuni.co.kr` 로 서비스한다. 일반 설치 방법은 `README.md`.

| 항목 | 값 |
|---|---|
| 위치 | `/srv/rent/` (`docker-compose.yml`, `.env` root 600, `app/` = 배포 커밋 소스, `CURRENT`, `deploy.sh`, `rollback.sh`) |
| 컨테이너 | `rent` (이미지 `local/rent:<커밋>`, python 3.13, uid 1000, 384MB, read-only) — 외부 포트 없음, uvicorn 은 프록시 헤더 신뢰 |
| 프록시/TLS | Caddy 컨테이너(`web` 네트워크) → `rent:8000`. 사이트 블록 `/srv/caddy/conf/pending/rent.caddy` (`deploy/ovh/rent.caddy`), 업로드 25MB |
| DB | 공용 Postgres 17 `nuni-db` 의 `nuni_rent` DB / `nuni_rent` 역할 (internal 네트워크). 매일 03:40 `nuni-db-backup` 이 `nuni_rent.dump` 포함 |
| 파일(사진·계약서 PDF) | NAS `Nuni-service/rent` → `/srv/rent/nas/uploads`(CIFS, uid 1000, fstab) → 컨테이너 `/data/uploads`. NAS 가 빠지면 업로드가 바로 오류(로컬 디스크에 안 쌓임) |
| 로그인 | 누니 ID(카카오) — 비밀번호 로그인 없음. 허용 목록(`RENT_ALLOWED_NUNI_SUBS`)에 있는 회원만(최대 2명, 동일 권한). 세션 7일, 쿠키 HttpOnly·Secure·SameSite=Lax |
| 설정 | `.env`: `DATABASE_URL`, `UPLOAD_DIR=/data/uploads`, `COOKIE_SECURE=true`, `PUBLIC_ORIGIN=https://rent.nuni.co.kr` |

## 로그인 — 누니 ID(카카오) (2026-12-10 부터)
- 화면에는 노란 **"카카오로 로그인 (nuni-id)"** 버튼만 있다. `/api/login` 은 410. 흐름: `/auth/nuni/login` → id.nuni.co.kr(`idp_hint=kakao`, PKCE·state·nonce) → `/auth/nuni/callback` → id_token(RS256, JWKS) 검증 → 허용 목록 확인 → 세션 쿠키. 코드 `app/nuni_auth.py`.
- 누니 ID 클라이언트 `nuni-rent-web` (브랜드 `nuni`, first-party, redirect `https://rent.nuni.co.kr/auth/nuni/callback`, 로그아웃 후 `https://rent.nuni.co.kr/`). 시크릿은 `/srv/rent/.env` 에만. 카카오 콘솔 변경 불필요.
- **접속 허용 목록**: `/srv/rent/.env` 의 `RENT_ALLOWED_NUNI_SUBS` (누니 회원 ID, 쉼표 구분). 목록에 없는 사람은 로그인해도 거절되고 화면에 **본인의 회원 ID** 가 표시된다. 목록에서 빼면 그 사람의 기존 로그인도 바로 무효.
- **두 번째 사람 추가**: 그 사람이 https://rent.nuni.co.kr 에서 카카오 로그인 → 거절 화면의 회원 ID 를 복사해 전달 → 아래 실행 → 다시 로그인.
  ```bash
  sudo /srv/rent/allow-member.sh add <회원ID>      # remove / list 도 가능. .env 를 고치고 컨테이너만 다시 띄움
  ```
- **비상 로그인**(기본 꺼짐): `/srv/rent/.env` 에 `RENT_EMERGENCY_LOGIN_SECRET=<24자 이상 무작위>` 추가 → `cd /srv/rent && sudo APP_REV=$(cat CURRENT) docker compose up -d --no-build --force-recreate rent` → `https://rent.nuni.co.kr/?emergency=1` 에서 키 입력 → 허용 목록 첫 번째 회원으로 24시간 로그인. 쓴 뒤 줄을 지우고 다시 up.
- `manage.py`: `init-db`, `list-users`, `disable-user --username nuni:<회원ID>`, `sign-out-all` (비밀번호 관련 명령은 없어짐).

## v0.6 첫 배포 — DB 1회 초기화 (2026-12 결정: 마이그레이션 없이 재입력)
v0.6은 DB 구조가 바뀌었다. 이전 DB에 그대로 배포하면 `init-db`가 **이전 구조를 감지하고 멈추므로** `deploy.sh`도 중단되고 기존 컨테이너가 그대로 돈다(안전). 아래 순서로 한 번만 초기화한다.
```bash
# 1) 소스 올리기: 아래 '배포'의 git archive 명령으로 v0.6 커밋을 /srv/rent/app 에
# 2) 현재 DB 백업 (되돌릴 때 필요)
SAFE=/var/backups/rent/pre-v06-$(date +%Y%m%d-%H%M%S); sudo mkdir -p "$SAFE"; sudo chmod 700 /var/backups/rent "$SAFE"
sudo docker exec nuni-db pg_dump -U postgres -d nuni_rent -Fc | sudo tee "$SAFE/nuni_rent.dump" > /dev/null
ls -l "$SAFE"   # 크기가 0 이 아닌지 확인
# 3) 새 이미지로 DB 초기화 (모든 장부·로그인 기록 삭제. 확인 문구가 정확해야 실행됨)
cd /srv/rent && sudo APP_REV=<커밋> docker compose build
sudo APP_REV=<커밋> docker compose run --rm --no-deps rent python manage.py reset-db --confirm "DELETE ALL RENT DATA"
# 4) 배포
sudo /srv/rent/deploy.sh <커밋>
```
- 초기화 후 카카오로 다시 로그인하면 사용자 기록은 자동으로 다시 만들어진다(허용 목록은 `.env` 그대로).
- 이전 사진·계약서 원본은 NAS `uploads/` 에 그대로 남지만 새 DB와 연결되지 않는다. 다시 등록이 끝날 때까지 지우지 말고 두었다가, 필요하면 별도 폴더로 옮긴다.
- **v0.5로 되돌릴 때는 앱과 DB를 함께** 되돌린다: `rollback.sh db "$SAFE"` 후 `rollback.sh image <v0.5 커밋(d135b47)>`. 앱만 되돌리면 구조가 맞지 않아 오류가 난다.

## 배포
```bash
# 박스/PC: 배포할 커밋 소스를 /srv/rent/app 으로
git archive <커밋> | ssh ubuntu@51.79.248.184 'sudo bash -c "rm -rf /srv/rent/app.new && mkdir /srv/rent/app.new && tar -C /srv/rent/app.new -xf - && rm -rf /srv/rent/app.prev && { [ -d /srv/rent/app ] && mv /srv/rent/app /srv/rent/app.prev || true; } && mv /srv/rent/app.new /srv/rent/app"'
# OVH: NAS 확인 → 빌드 → init-db(없는 테이블만 생성) → 교체 → 헬스 확인
sudo /srv/rent/deploy.sh <커밋>
```
(`allow-member.sh` 등 `deploy/ovh/` 파일은 `/srv/rent/` 로 복사: `sudo cp /srv/rent/app/deploy/ovh/*.sh /srv/rent/ && sudo chmod 700 /srv/rent/*.sh`)
`init-db` 는 마이그레이션 도구가 아니다(새 테이블만 생성 + 기본 선택지 보충). DB 구조가 코드와 다르면 아무것도 바꾸지 않고 멈춘다(위 v0.6 첫 배포 참고).

## 되돌리기 (OVH 안에서)
- 앱만: `sudo /srv/rent/rollback.sh image <이전커밋>` (`docker images local/rent`)
- DB: `sudo /srv/rent/rollback.sh db /var/backups/nuni-db/<날짜>` (그 폴더의 `nuni_rent.dump`) — 지금 DB 를 먼저 덤프해 둠
- 첨부 파일은 NAS `/mnt/nas-svc/rent/` 에 있으며 DB 되돌리기와 무관(별도 백업 필요 시 폴더 복사)

## 백업 복구 확인 (v0.6 6단계부터, 월 1회 권장) — 미검증
매일 밤 DB 백업(`/var/backups/nuni-db/<날짜>/nuni_rent.dump`)이 실제로 복구되는지 임시 DB에서 확인한다. 운영 DB와 NAS 파일은 바꾸지 않는다.
```bash
sudo /srv/rent/restore-check.sh                              # 가장 최근 백업
sudo /srv/rent/restore-check.sh /var/backups/nuni-db/<날짜>   # 특정 날짜
```
- 백업을 임시 DB `nuni_rent_restore_check` 에 복구 → 표별 건수(복구본 | 지금 운영 DB)와 입출금 합계 비교 → 구조 확인 → `verify-files`(NAS 첨부 원본이 모두 있고 SHA-256 이 같은지) → 임시 DB 삭제.
- 건수는 백업 이후 입력한 만큼만 운영 쪽이 많아야 정상. 복구본이 0 이거나 크게 적으면 백업을 점검한다.
- `verify-files` 가 `없음`/`내용 다름` 을 보고하면 NAS 를 점검한다(종료 코드 1). `DB에 없는 파일` 은 v0.5 시절 원본 등으로 문제는 아니다.
- **NAS 첨부 파일 백업**은 DB 백업과 별개다. NAS 쪽 스냅샷/복제(Hyper Backup 등)로 `Nuni-service/rent` 폴더를 백업하고, 가끔 한 파일을 꺼내 열리는지 확인한다.
- 개발 환경에서는 `tools/restore_rehearsal.sh` 가 같은 과정(pg_dump → pg_restore → stats 비교 → verify-files → init-db)을 로컬 PostgreSQL 로 끝까지 돌린다.

운영 점검용 명령(컨테이너 안): `python manage.py stats`(표별 건수·입출금 합계), `python manage.py verify-files`(첨부 원본 점검).
v0.6 6단계부터 `/openapi.json`·`/docs` 는 열리지 않는다(외부에 API 목록을 보이지 않음).

## 확인
`curl -fsS https://rent.nuni.co.kr/healthz`
`curl -fsSI https://rent.nuni.co.kr/sw.js` · `curl -fsS https://rent.nuni.co.kr/manifest.webmanifest` (v0.6 1단계부터)

## AI(Gemini) 설정 (v0.6 2단계부터)
- `/srv/rent/.env` 에 추가(키는 Google AI Studio에서 발급, **유료 등급 권장** — 무료 등급은 요청 한도가 낮고 입력 데이터 이용 조건이 다르므로 Google 약관을 확인):
  ```dotenv
  GEMINI_API_KEY=<키>
  GEMINI_MODEL=            # 비우면 gemini-flash-latest. 고정하려면 정확한 모델 이름
  GEMINI_PRICE_IN=1.5      # 공식 가격표의 100만 토큰당 입력 단가(달러)
  GEMINI_PRICE_OUT=7.5     # 출력 단가(생각 토큰 포함)
  AI_MONTHLY_LIMIT_USD=10  # 월 추정 비용 한도
  ```
  → `cd /srv/rent && sudo APP_REV=$(cat CURRENT) docker compose up -d --no-build --force-recreate rent`
- 확인: 더보기 → **AI 설정·사용량** → '키 설정됨', '작업 처리기 동작 중' → **연결 테스트**. 404면 모델 이름, 401/403이면 키를 확인.
- 컨테이너에서 `generativelanguage.googleapis.com`(HTTPS)으로 나가는 연결이 필요하다.
- AI 작업은 앱 안의 스레드 하나가 처리한다. uvicorn 작업자(worker)를 여러 개로 늘려도 작업이 겹치지 않게 되어 있지만, 지금처럼 1개를 권장.
- 키를 지우거나 한도에 도달하면 AI 버튼만 막히고, 캡처 연결·직접 입력·기존 업무는 그대로 된다.

## 스마트폰 앱 설치와 공유 (v0.6 1단계부터)
- 갤럭시 크롬에서 https://rent.nuni.co.kr 로그인 → 더보기의 **앱 설치**(없으면 크롬 메뉴 ⋮ → **홈 화면에 추가** / **앱 설치**). 두 사람 모두 각자 폰에서.
- 설치하면 갤러리·카카오톡 사진·캡처의 **공유** 메뉴에 '누니렌트'가 나온다. 공유하면 앱이 열리면서 수집함에 묶음이 생기고, 유형·호실을 골라 등록한다. 공유 메뉴에 안 보이면 앱을 지웠다가 다시 설치(공유 대상은 설치할 때 등록됨).
- 로그인이 풀린 상태에서 공유하면 파일은 폰 안에 잠시 남아 있다가, 로그인하면 자동으로 올라간다.
- 서비스워커는 HTTPS에서만 동작한다(운영은 Caddy TLS로 충족). `/sw.js` 는 앱이 직접 응답하며(`no-cache`, 매번 새 버전 확인) 화면 파일이 바뀌면 서비스워커 캐시 이름도 바뀐다.
- 공유 파일은 한 장씩 올리므로 Caddy 업로드 한도(25MB)는 파일 한 개 기준이다. 서비스워커가 없을 때의 대비 경로(`/share-target` 직접 전송)는 여러 장 합계가 25MB를 넘으면 실패할 수 있다.

## 도메인
- 2026-12-10 11:16 KST: DNS A `rent` → 51.79.248.184 확인 후 Caddy 에 rent 사이트 켬. Let's Encrypt 인증서 발급 성공, 외부에서 https://rent.nuni.co.kr 정상.
- Caddy 백업: `/srv/caddy/conf/Caddyfile.bak-pre-rent-on-*`
