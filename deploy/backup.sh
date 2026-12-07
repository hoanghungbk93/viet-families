#!/usr/bin/env bash
# Sao lưu Postgres mã hoá bằng age, giữ 14 bản mới nhất, đẩy lên kho ngoài bằng rclone.
# Khoá GIẢI MÃ không để trên server; server chỉ có khoá công khai (AGE_RECIPIENT).
#
# Biến bắt buộc: AGE_RECIPIENT (age1...), BACKUP_REMOTE (đích rclone, vd b2:bucket/giadinh hoặc /thư/mục)
# Biến tuỳ chọn: BACKUP_DIR (mặc định /var/backups/giadinh), KEEP (14),
#                PG_DUMP_CMD (mặc định: docker compose exec -T db pg_dump -Fc -U giadinh giadinh)
set -euo pipefail

die() { echo "backup.sh: $*" >&2; exit 1; }

[ -n "${AGE_RECIPIENT:-}" ] || die "thiếu biến AGE_RECIPIENT"
[ -n "${BACKUP_REMOTE:-}" ] || die "thiếu biến BACKUP_REMOTE"

BACKUP_DIR="${BACKUP_DIR:-/var/backups/giadinh}"
KEEP="${KEEP:-14}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PG_DUMP_CMD="${PG_DUMP_CMD:-docker compose -f $HERE/docker-compose.yml exec -T db pg_dump -Fc -U giadinh giadinh}"

command -v age >/dev/null || die "chưa cài age"
command -v rclone >/dev/null || die "chưa cài rclone"

mkdir -p "$BACKUP_DIR"
umask 077
out="$BACKUP_DIR/giadinh-$(date +%F).dump.age"
tmp="$out.partial"
trap 'rm -f "$tmp"' EXIT

# pipefail: pg_dump hoặc age lỗi thì cả script lỗi, không để lại file dở.
$PG_DUMP_CMD | age -r "$AGE_RECIPIENT" > "$tmp"
[ -s "$tmp" ] || die "file sao lưu rỗng"
mv "$tmp" "$out"

# Giữ KEEP bản mới nhất ở máy.
ls -1t "$BACKUP_DIR"/giadinh-*.dump.age | tail -n +"$((KEEP + 1))" | while read -r old; do rm -f -- "$old"; done

rclone copy "$out" "$BACKUP_REMOTE"
# Kho ngoài cũng hết hạn sau 14 ngày (khớp chính sách riêng tư).
rclone delete "$BACKUP_REMOTE" --include 'giadinh-*.dump.age' --min-age "${KEEP}d"
echo "backup.sh: xong $out"
