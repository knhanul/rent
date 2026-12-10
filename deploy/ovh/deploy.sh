#!/usr/bin/env bash
# OVH 에서 실행: sudo /srv/rent/deploy.sh <커밋>   (/srv/rent/app 에 해당 커밋 소스가 있어야 함)
# NAS 마운트 확인 → 이미지 빌드 → init-db(새 테이블만 만듦, 기존 건드리지 않음) → 컨테이너 교체 → 헬스 확인
set -euo pipefail
REV="${1:?commit}"
cd /srv/rent
mountpoint -q /srv/rent/nas/uploads || mount /srv/rent/nas/uploads
mountpoint -q /srv/rent/nas/uploads || { echo "NAS(/srv/rent/nas/uploads) 미마운트 — 중단"; exit 1; }
APP_REV="$REV" docker compose build
APP_REV="$REV" docker compose run --rm --no-deps rent python manage.py init-db
APP_REV="$REV" docker compose up -d
echo "$REV" > /srv/rent/CURRENT
for i in $(seq 1 30); do
  s=$(docker inspect -f '{{.State.Health.Status}}' rent 2>/dev/null || true)
  [ "$s" = healthy ] && { echo "rent healthy ($REV)"; exit 0; }
  sleep 2
done
echo "헬스체크 실패 — docker logs rent 확인"; exit 1
