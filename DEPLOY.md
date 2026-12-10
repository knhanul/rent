# 운영 배포 — OVH (2026-12-10 부터)

> 누니 임대관리(NUNI RENT)는 **OVH 51.79.248.184** 에서 `rent.nuni.co.kr` 로 서비스한다. 일반 설치 방법은 `README.md`.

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

## 배포
```bash
# 박스/PC: 배포할 커밋 소스를 /srv/rent/app 으로
git archive <커밋> | ssh ubuntu@51.79.248.184 'sudo bash -c "rm -rf /srv/rent/app.new && mkdir /srv/rent/app.new && tar -C /srv/rent/app.new -xf - && rm -rf /srv/rent/app.prev && { [ -d /srv/rent/app ] && mv /srv/rent/app /srv/rent/app.prev || true; } && mv /srv/rent/app.new /srv/rent/app"'
# OVH: NAS 확인 → 빌드 → init-db(없는 테이블만 생성) → 교체 → 헬스 확인
sudo /srv/rent/deploy.sh <커밋>
```
(`allow-member.sh` 등 `deploy/ovh/` 파일은 `/srv/rent/` 로 복사: `sudo cp /srv/rent/app/deploy/ovh/*.sh /srv/rent/ && sudo chmod 700 /srv/rent/*.sh`)
`init-db` 는 마이그레이션 도구가 아니다(새 테이블만 생성). 테이블/컬럼을 바꾸는 버전은 별도 SQL 이 필요.

## 되돌리기 (OVH 안에서)
- 앱만: `sudo /srv/rent/rollback.sh image <이전커밋>` (`docker images local/rent`)
- DB: `sudo /srv/rent/rollback.sh db /var/backups/nuni-db/<날짜>` (그 폴더의 `nuni_rent.dump`) — 지금 DB 를 먼저 덤프해 둠
- 첨부 파일은 NAS `/mnt/nas-svc/rent/` 에 있으며 DB 되돌리기와 무관(별도 백업 필요 시 폴더 복사)

## 확인
`curl -fsS https://rent.nuni.co.kr/healthz`

## 도메인
- 2026-12-10 11:16 KST: DNS A `rent` → 51.79.248.184 확인 후 Caddy 에 rent 사이트 켬. Let's Encrypt 인증서 발급 성공, 외부에서 https://rent.nuni.co.kr 정상.
- Caddy 백업: `/srv/caddy/conf/Caddyfile.bak-pre-rent-on-*`
