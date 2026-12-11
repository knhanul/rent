#!/usr/bin/env bash
#   sudo /srv/rent/restore-check.sh [백업폴더]
#   매일 밤 백업(nuni_rent.dump)을 임시 DB 에 복구해 정상인지 확인한다. 운영 DB·NAS 파일은 바꾸지 않는다.
#   백업폴더를 안 주면 /var/backups/nuni-db/ 의 가장 최근 폴더. 끝나면 임시 DB 는 지운다.
set -euo pipefail
cd /srv/rent
DIR="${1:-$(ls -d /var/backups/nuni-db/*/ | sort | tail -1)}"
test -s "$DIR/nuni_rent.dump" || { echo "백업 파일 없음: $DIR/nuni_rent.dump"; exit 1; }
TMP=nuni_rent_restore_check
URL=$(grep '^DATABASE_URL=' .env | cut -d= -f2-)
TMP_URL=$(printf '%s' "$URL" | sed -E "s#/nuni_rent([?]|$)#/$TMP\1#")
[ "$TMP_URL" != "$URL" ] || { echo 'DATABASE_URL 에서 DB 이름(nuni_rent)을 찾지 못함'; exit 1; }
cleanup() { docker exec nuni-db psql -U postgres -qc "DROP DATABASE IF EXISTS $TMP" || true; }
trap cleanup EXIT
echo "== 백업 $DIR 을 임시 DB $TMP 에 복구"
docker exec nuni-db psql -U postgres -v ON_ERROR_STOP=1 -qc "DROP DATABASE IF EXISTS $TMP" -c "CREATE DATABASE $TMP OWNER nuni_rent"
docker exec -i nuni-db pg_restore -U nuni_rent -d "$TMP" --no-owner --no-acl --exit-on-error < "$DIR/nuni_rent.dump"
run() { APP_REV=$(cat CURRENT) docker compose run --rm --no-deps -T "$@"; }
echo '== 표별 건수 (복구본 | 지금 운영 DB — 백업 이후 입력분만큼 차이 날 수 있음)'
paste <(run -e DATABASE_URL="$TMP_URL" rent python manage.py stats) <(run rent python manage.py stats | cut -f2) | column -t
echo '== 복구본 구조 확인'
run -e DATABASE_URL="$TMP_URL" rent python -c "from app.db import schema_problems; p = schema_problems(); print(p or '구조 정상'); raise SystemExit(1 if p else 0)"
echo '== 첨부 원본 확인 (운영 DB 기준, NAS 파일의 존재·SHA-256)'
run rent python manage.py verify-files
echo '복구 확인 끝 (임시 DB 삭제)'
