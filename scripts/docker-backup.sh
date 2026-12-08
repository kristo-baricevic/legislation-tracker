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
  shasum -a 256 postgres.dump minio_data.tar.gz env.docker.backup* > SHA256SUMS
)

cat > "$dest/RESTORE.txt" <<EOF
Backup created (UTC): $timestamp
Postgres volume:      $postgres_vol
MinIO volume:         $minio_vol

Restore steps (never run 'docker compose down -v' on a DB you want to keep):
1. Verify checksums:
   (cd "$dest" && shasum -a 256 -c SHA256SUMS)
2. Restore .env.docker (keep original Fernet LLM_CREDENTIAL_ENCRYPTION_KEYS!):
   cp "$dest/env.docker.backup" .env.docker
   # Or if encrypted:
   # openssl enc -d -aes-256-cbc -pbkdf2 -in "$dest/env.docker.backup.enc" -out .env.docker
3. Restore Postgres into a running postgres container:
   docker compose --env-file .env.docker exec -T postgres \\
     pg_restore -U "$pg_user" -d "$pg_db" --clean --if-exists < "$dest/postgres.dump"
4. Restore MinIO volume:
   docker run --rm -v "${minio_vol}:/target" -v "${dest}:/backup:ro" alpine:3.20 \\
     sh -c "rm -rf /target/* && tar -xzf /backup/minio_data.tar.gz -C /target"
EOF

printf 'Backup complete: %s\n' "$dest"
ls -lh "$dest"
