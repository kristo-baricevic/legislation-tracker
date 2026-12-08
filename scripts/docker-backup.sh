#!/usr/bin/env bash
# Create a timestamped backup of PostgreSQL, MinIO document storage, and .env.docker
# (including Fernet LLM_CREDENTIAL_ENCRYPTION_KEYS). Never prints secret values.
#
# Usage:
#   bash scripts/docker-backup.sh [backup-root-dir]
#
# Optional env vars:
#   DOCKER_ENV_FILE    Path to env file (default: .env.docker)
#   BACKUP_PASSPHRASE  If set, encrypts the env backup with AES-256-CBC (PBKDF2)
#                      and removes the plaintext copy.
set -euo pipefail

umask 077

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root"

env_file="${DOCKER_ENV_FILE:-.env.docker}"
if [[ ! -f "$env_file" ]]; then
  printf 'Missing %s.\n' "$env_file" >&2
  exit 1
fi

backup_root="${1:-$repo_root/backups}"
timestamp="$(date -u +%Y%m%d-%H%M%S)"
dest="$backup_root/$timestamp"
mkdir -p "$dest"

completed=0
cleanup_incomplete() {
  if [[ "$completed" -eq 0 && -d "$dest" ]]; then
    printf 'Backup failed; removing incomplete directory %s\n' "$dest" >&2
    rm -rf "$dest"
  fi
}
trap cleanup_incomplete EXIT

write_sha256sums() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$@"
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$@"
  else
    printf 'Missing sha256sum or shasum for checksum generation.\n' >&2
    return 1
  fi
}

read_env_var() {
  local key="$1"
  local default_val="$2"
  local line
  line="$(grep -E "^${key}=" "$env_file" | tail -n 1 || true)"
  if [[ -z "$line" ]]; then
    printf '%s' "$default_val"
    return
  fi
  local val="${line#*=}"
  val="${val%\"}"
  val="${val#\"}"
  val="${val%\'}"
  val="${val#\'}"
  printf '%s' "$val"
}

postgres_vol="$(read_env_var POSTGRES_VOLUME legislation-local-postgres)"
minio_vol="$(read_env_var MINIO_VOLUME legislation-local-minio)"
pg_user="$(read_env_var POSTGRES_USER legislation)"
pg_db="$(read_env_var POSTGRES_DB legislation)"

printf 'Backing up to %s\n' "$dest"

# 1. Consistent logical Postgres dump from the running container.
printf '  - Dumping Postgres (%s)...\n' "$pg_db"
docker compose --env-file "$env_file" exec -T postgres \
  pg_dump -U "$pg_user" -d "$pg_db" -Fc \
  > "$dest/postgres.dump"
if [[ ! -s "$dest/postgres.dump" ]]; then
  printf 'Postgres dump is empty.\n' >&2
  exit 1
fi

# 2. Read-only archive of the MinIO document storage volume.
printf '  - Archiving MinIO volume (%s)...\n' "$minio_vol"
docker run --rm \
  -v "${minio_vol}:/source:ro" \
  -v "${dest}:/backup" \
  alpine:3.20 \
  tar -czf /backup/minio_data.tar.gz -C /source .

# 3. Backup .env.docker (contains Fernet LLM_CREDENTIAL_ENCRYPTION_KEYS).
if [[ -n "${BACKUP_PASSPHRASE:-}" ]]; then
  printf '  - Encrypting %s (AES-256-CBC PBKDF2)...\n' "$env_file"
  openssl enc -aes-256-cbc -pbkdf2 -salt \
    -in "$env_file" \
    -out "$dest/env.docker.backup.enc" \
    -pass env:BACKUP_PASSPHRASE
  chmod 600 "$dest/env.docker.backup.enc"
else
  printf '  - Copying %s (chmod 600; set BACKUP_PASSPHRASE to encrypt)...\n' "$env_file"
  cp "$env_file" "$dest/env.docker.backup"
  chmod 600 "$dest/env.docker.backup"
fi

# 4. Write checksums and restore notes.
(
  cd "$dest"
  write_sha256sums postgres.dump minio_data.tar.gz env.docker.backup* > SHA256SUMS
)

cat > "$dest/RESTORE.txt" <<EOF
Backup created (UTC): $timestamp
Postgres volume:      $postgres_vol
MinIO volume:         $minio_vol

Restore steps (never run 'docker compose down -v' on a DB you want to keep):
1. Verify checksums (use 'sha256sum -c' on Linux or 'shasum -a 256 -c' on macOS):
   (cd "$dest" && (command -v sha256sum >/dev/null && sha256sum -c SHA256SUMS || shasum -a 256 -c SHA256SUMS))
2. Restore .env.docker (keep original Fernet LLM_CREDENTIAL_ENCRYPTION_KEYS!):
   cp "$dest/env.docker.backup" .env.docker
   # Or if encrypted:
   # openssl enc -d -aes-256-cbc -pbkdf2 -in "$dest/env.docker.backup.enc" -out .env.docker
3. Stop application/worker containers before restoring Postgres:
   docker compose --env-file .env.docker stop api client worker ingestion-api-worker ingestion-heavy-worker enhancement-worker research-worker similarity-worker beat
4. Restore Postgres into the running postgres container:
   docker compose --env-file .env.docker exec -T postgres \\
     pg_restore -U "$pg_user" -d "$pg_db" --single-transaction --clean --if-exists < "$dest/postgres.dump"
5. Restore MinIO volume (clears hidden .minio.sys metadata too):
   docker compose --env-file .env.docker stop minio
   docker run --rm -v "${minio_vol}:/target" -v "${dest}:/backup:ro" alpine:3.20 \\
     sh -c "find /target -mindepth 1 -delete && tar -xzf /backup/minio_data.tar.gz -C /target"
6. Start the stack again:
   ./scripts/docker-up.sh
EOF

completed=1
printf 'Backup complete: %s\n' "$dest"
ls -lh "$dest"
