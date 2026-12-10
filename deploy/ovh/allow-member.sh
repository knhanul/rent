#!/usr/bin/env bash
# OVH 에서 실행: sudo /srv/rent/allow-member.sh add|remove|list [누니회원ID]
# 접속 허용 목록(.env 의 RENT_ALLOWED_NUNI_SUBS)을 고치고 컨테이너를 다시 띄운다. 빼면 그 사람의 기존 로그인도 바로 끊김.
set -euo pipefail
cd /srv/rent
cur=$(grep -E '^RENT_ALLOWED_NUNI_SUBS=' .env | head -1 | cut -d= -f2- || true)
case "${1:-}" in
  list) echo "${cur:-<비어 있음>}" | tr ',' '\n'; exit 0;;
  add|remove)
    sub=$(echo "${2:?누니 회원 ID}" | tr 'A-F' 'a-f')
    [[ "$sub" =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]] || { echo "회원 ID 형식이 아닙니다 (xxxxxxxx-xxxx-…)"; exit 1; }
    list=$(echo "$cur" | tr ',' '\n' | grep -v '^$' | grep -vx "$sub" || true)
    [ "$1" = add ] && list=$(printf '%s\n%s\n' "$list" "$sub" | grep -v '^$')
    new=$(echo "$list" | paste -sd, -)
    cp .env /var/backups/rent/env.bak-$(date +%Y%m%d-%H%M%S); chmod 600 /var/backups/rent/env.bak-*
    if grep -q '^RENT_ALLOWED_NUNI_SUBS=' .env; then sed -i "s|^RENT_ALLOWED_NUNI_SUBS=.*|RENT_ALLOWED_NUNI_SUBS=$new|" .env; else echo "RENT_ALLOWED_NUNI_SUBS=$new" >> .env; fi
    APP_REV=$(cat CURRENT) docker compose up -d --no-build --force-recreate rent >/dev/null
    echo "허용 목록: $new";;
  *) sed -n '2,3p' "$0"; exit 1;;
esac
