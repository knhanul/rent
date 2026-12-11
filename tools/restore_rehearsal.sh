#!/usr/bin/env bash
# 백업·복구 리허설(개발 환경용, 운영 DB와 무관).
#   1) 연습용 PostgreSQL DB에 예제 데이터 + UI 점검 전체 흐름으로 장부·첨부·AI 기록을 만든다
#   2) pg_dump(-Fc) + 첨부 폴더 tar 로 백업
#   3) 새 DB·새 폴더에 복구 → manage.py stats 비교, verify-files(SHA-256) 확인, 복구본으로 앱 상태 확인
# 사용: PGURL=postgresql://nuni_rent:<pw>@127.0.0.1:5432 tools/restore_rehearsal.sh /tmp/rehearsal
# 필요: pg_dump, pg_restore, psql, node + playwright (tests/ui/smoke.mjs)
set -euo pipefail
WORK="${1:?작업 폴더}"; PGURL="${PGURL:?PGURL=postgresql://user:pw@host:port}"
SRC=rent_rehearsal_src; DST=rent_rehearsal_dst; PORT="${PORT:-8790}"
cd "$(dirname "$0")/.."
rm -rf "$WORK"; mkdir -p "$WORK/backup" "$WORK/restored"
for db in $SRC $DST; do psql "$PGURL/postgres" -qc "DROP DATABASE IF EXISTS $db" -c "CREATE DATABASE $db"; done
PY="postgresql+psycopg://${PGURL#postgresql://}"

echo '== 1) 연습 데이터 만들기 (UI 점검 전체 흐름)'
UI_DATABASE_URL="$PY/$SRC" python tests/ui/serve.py "$WORK/src" "$PORT" > "$WORK/server.log" 2>&1 &
SERVER=$!; trap 'kill $SERVER 2>/dev/null || true' EXIT
for _ in $(seq 60); do grep -q ready "$WORK/server.log" && break; sleep 0.5; done
node tests/ui/smoke.mjs "$WORK/src" "$PORT"
kill $SERVER; wait $SERVER 2>/dev/null || true

echo '== 2) 백업'
pg_dump "$PGURL/$SRC" -Fc -f "$WORK/backup/nuni_rent.dump"
tar -C "$WORK/src/files" -czf "$WORK/backup/files.tar.gz" .
ls -l "$WORK/backup"

echo '== 3) 복구'
pg_restore -d "$PGURL/$DST" --no-owner --no-acl "$WORK/backup/nuni_rent.dump"
mkdir -p "$WORK/restored/files"; tar -C "$WORK/restored/files" -xzf "$WORK/backup/files.tar.gz"

echo '== 4) 확인'
DATABASE_URL="$PY/$SRC" UPLOAD_DIR="$WORK/src/files" python manage.py stats > "$WORK/stats-src.txt"
DATABASE_URL="$PY/$DST" UPLOAD_DIR="$WORK/restored/files" python manage.py stats > "$WORK/stats-dst.txt"
diff "$WORK/stats-src.txt" "$WORK/stats-dst.txt" && echo "표별 건수·금액 합계 일치 ($(wc -l < "$WORK/stats-dst.txt")줄)"
DATABASE_URL="$PY/$DST" UPLOAD_DIR="$WORK/restored/files" python manage.py verify-files
DATABASE_URL="$PY/$DST" UPLOAD_DIR="$WORK/restored/files" python manage.py init-db  # 복구본 구조 확인(이전 구조면 멈춤)
echo '리허설 성공'
