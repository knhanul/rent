# 운영 배포 — OVH (2026-12-10 부터)

> 누니 임대관리(NUNI RENT)는 **OVH 51.79.248.184** 에서 `rent.nuni.co.kr` 로 서비스한다. 일반 설치 방법은 `README.md`.

| 항목 | 값 |
|---|---|
| 위치 | `/srv/rent/` (`docker-compose.yml`, `.env` root 600, `app/` = 배포 커밋 소스, `CURRENT`, `deploy.sh`, `rollback.sh`) |
| 컨테이너 | `rent` (이미지 `local/rent:<커밋>`, python 3.13, uid 1000, 384MB, read-only) — 외부 포트 없음, uvicorn 은 프록시 헤더 신뢰 |
| 프록시/TLS | Caddy 컨테이너(`web` 네트워크) → `rent:8000`. 사이트 블록 `/srv/caddy/conf/pending/rent.caddy` (`deploy/ovh/rent.caddy`), 업로드 25MB |
| DB | 공용 Postgres 17 `nuni-db` 의 `nuni_rent` DB / `nuni_rent` 역할 (internal 네트워크). 매일 03:40 `nuni-db-backup` 이 `nuni_rent.dump` 포함 |
| 파일(사진·계약서 PDF) | NAS `Nuni-service/rent` → `/srv/rent/nas/uploads`(CIFS, uid 1000, fstab) → 컨테이너 `/data/uploads`. NAS 가 빠지면 업로드가 바로 오류(로컬 디스크에 안 쌓임) |
| 로그인 | 앱 자체 계정(관리자 2명 동일 권한, 비밀번호 12자 이상, 7일 세션). 누니 ID 연동 없음 — 코드가 그렇게 설계됨 |
| 설정 | `.env`: `DATABASE_URL`, `UPLOAD_DIR=/data/uploads`, `COOKIE_SECURE=true`, `PUBLIC_ORIGIN=https://rent.nuni.co.kr` |

## 계정 만들기 (비밀번호는 직접 입력, 화면에 남지 않음)
```bash
sudo docker exec -it rent python manage.py add-user --username <아이디> --display-name <표시이름>
sudo docker exec -it rent python manage.py reset-password --username <아이디>
sudo docker exec -it rent python manage.py disable-user --username <아이디>
```

## 배포
```bash
# 박스/PC: 배포할 커밋 소스를 /srv/rent/app 으로
git archive <커밋> | ssh ubuntu@51.79.248.184 'sudo bash -c "rm -rf /srv/rent/app.new && mkdir /srv/rent/app.new && tar -C /srv/rent/app.new -xf - && rm -rf /srv/rent/app.prev && { [ -d /srv/rent/app ] && mv /srv/rent/app /srv/rent/app.prev || true; } && mv /srv/rent/app.new /srv/rent/app"'
# OVH: NAS 확인 → 빌드 → init-db(없는 테이블만 생성) → 교체 → 헬스 확인
sudo /srv/rent/deploy.sh <커밋>
```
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
