#!/usr/bin/env bash
#   sudo /srv/rent/rollback.sh image <이전태그>     앱만 이전 이미지로 (DB·파일 그대로)
#   sudo /srv/rent/rollback.sh db <백업폴더>         nuni_rent DB 를 백업 덤프로 되돌림 (현재 DB 는 먼저 덤프해 둠)
set -euo pipefail
cd /srv/rent
case "${1:-}" in
  image)
    TAG="${2:?tag}"; docker image inspect "local/rent:$TAG" >/dev/null
    APP_REV="$TAG" docker compose up -d --no-build; echo "$TAG" > CURRENT; echo "앱을 $TAG 로 되돌림";;
  db)
    DIR="${2:?backup dir}"; test -s "$DIR/nuni_rent.dump"
    SAFE=/var/backups/rent/pre-rollback-$(date +%Y%m%d-%H%M%S); mkdir -p "$SAFE"; chmod 700 /var/backups/rent "$SAFE"
    docker exec nuni-db pg_dump -U postgres -d nuni_rent -Fc > "$SAFE/nuni_rent.dump"
    docker stop rent
    docker exec nuni-db psql -U postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE nuni_rent" -c "CREATE DATABASE nuni_rent OWNER nuni_rent"
    docker exec -i nuni-db pg_restore -U nuni_rent -d nuni_rent --no-owner --no-acl < "$DIR/nuni_rent.dump"
    docker start rent; echo "DB 를 $DIR 로 되돌림 (직전 상태: $SAFE)";;
  *) sed -n '2,3p' "$0"; exit 1;;
esac
