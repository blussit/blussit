#!/usr/bin/env bash
# Deploys the backend to the Lightsail VM (api + worker + Caddy via Docker Compose, in /opt/blussit).
#
#   scripts/deploy-lightsail.sh              build, validate, switch, check, watch (auto-rollback on failure)
#   scripts/deploy-lightsail.sh --rollback   put the last release that passed every check (else the previous image) back
#
# After the switch a release must pass, in order: api AND worker healthy -> smoke requests through the public
# HTTPS front door (readiness, two catalogue reads, /api/metrics hidden) -> a BAKE_SECONDS watch of the 5xx rate.
# Any failure rolls back to the last-good image automatically. A release that passes all of it becomes `last-good`.
#
# Needs: ssh access with LIGHTSAIL_KEY, rsync. Live credentials stay in backend/.env.production (git-ignored);
# they are copied to the VM only when they changed, and are never printed or baked into an image.
set -euo pipefail
cd "$(dirname "$0")/.."

HOST="${LIGHTSAIL_HOST:-ubuntu@13.203.100.96}"
KEY="${LIGHTSAIL_KEY:-$HOME/.ssh/blussit_lightsail}"
ENV_FILE="${DEPLOY_ENV_FILE:-backend/.env.production}"
REMOTE=/opt/blussit
WAIT_SECONDS="${DEPLOY_WAIT_SECONDS:-180}"
BAKE_SECONDS="${DEPLOY_BAKE_SECONDS:-60}"
SSH=(ssh -i "$KEY" -o IdentitiesOnly=yes -o ConnectTimeout=15 "$HOST")
RSYNC_SSH="ssh -i $KEY -o IdentitiesOnly=yes"

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
[[ -f "$KEY" ]] || fail "SSH key not found: $KEY"

rollback() {
  "${SSH[@]}" "cd $REMOTE
    if docker image inspect blussit-backend:last-good >/dev/null 2>&1; then target=last-good
    elif docker image inspect blussit-backend:previous >/dev/null 2>&1; then target=previous
    else exit 3; fi
    docker tag blussit-backend:\$target blussit-backend:current && docker compose up -d --remove-orphans
    echo \"Rolled back to the \$target image.\"" \
    || fail "No earlier image to roll back to"
}
if [[ "${1:-}" == "--rollback" ]]; then rollback; exit 0; fi

[[ -f "$ENV_FILE" ]] || fail "Environment file not found: $ENV_FILE"
if git ls-files --error-unmatch "$ENV_FILE" >/dev/null 2>&1; then fail "Refusing to use a tracked production env file: $ENV_FILE"; fi

TAG="$(date +%Y%m%d-%H%M%S)-$(git rev-parse --short HEAD 2>/dev/null || echo nogit)"
printf 'Deploying %s to %s ...\n' "$TAG" "$HOST"

"${SSH[@]}" "mkdir -p $REMOTE/backend $REMOTE/secrets && chmod 700 $REMOTE/secrets"

# 1. Code + deploy files (never the env files, tests or local uploads)
rsync -az --delete -e "$RSYNC_SSH" \
  --exclude='.env*' --exclude='.venv/' --exclude='venv/' --exclude='tests/' --exclude='__pycache__/' \
  --exclude='*.pyc' --exclude='uploads/' --exclude='private_uploads/' --exclude='.pytest_cache/' --exclude='*.log' \
  backend/ "$HOST:$REMOTE/backend/"
# --inplace keeps the Caddyfile's inode: it is bind-mounted as a single file, and a replaced file (rsync's default
# temp-file + rename) would leave the running Caddy looking at the OLD content.
rsync -az --inplace -e "$RSYNC_SSH" deploy/lightsail/docker-compose.yml deploy/lightsail/Caddyfile "$HOST:$REMOTE/"
"${SSH[@]}" "test -f $REMOTE/.env || echo 'API_HOSTS=api-new.blussit.com' > $REMOTE/.env"
# Redis read cache's password (docker-compose.yml REDIS_URL): generated once, kept on the server
# only — it is never the same value as any Atlas/Razorpay/JWT secret and protects nothing but a
# disposable in-memory cache, so there is no need to round-trip it through backend/.env.production.
"${SSH[@]}" "grep -q '^REDIS_PASSWORD=' $REMOTE/.env || echo \"REDIS_PASSWORD=\$(openssl rand -hex 24)\" >> $REMOTE/.env"

# 2. Live settings: copied only when they changed (the file must be readable by the container user)
local_sum="$(sha256sum "$ENV_FILE" | cut -d' ' -f1)"
remote_sum="$("${SSH[@]}" "sha256sum $REMOTE/secrets/.env.production 2>/dev/null | cut -d' ' -f1" || true)"
if [[ "$local_sum" != "$remote_sum" ]]; then
  rsync -az -e "$RSYNC_SSH" "$ENV_FILE" "$HOST:$REMOTE/secrets/.env.production"
  "${SSH[@]}" "chmod 644 $REMOTE/secrets/.env.production"
  printf 'Settings file updated on the server.\n'
else
  printf 'Settings file unchanged.\n'
fi

# 3. Build the image and validate the settings with the app's own start-up checks (both roles)
"${SSH[@]}" "cd $REMOTE && docker build -q --build-arg INSTALL_OTEL=${INSTALL_OTEL:-0} -t blussit-backend:$TAG backend >/dev/null && echo 'Image built.'"
for role in api worker; do
  "${SSH[@]}" "docker run --rm -e RUN_MODE=$role -e ENV_FILE=/run/blussit/.env.production \
      -v $REMOTE/secrets/.env.production:/run/blussit/.env.production:ro blussit-backend:$TAG \
      python -m app.core.config --check --require-production" \
    || fail "The backend would refuse to start as $role — nothing was switched"
done
"${SSH[@]}" "docker run --rm -e ENV_FILE=/dev/null blussit-backend:$TAG python -c 'import app.main'" \
  || fail "The backend code does not import — nothing was switched"

# 4. Switch (keep the old image as :previous) and wait for the API to report healthy
"${SSH[@]}" "cd $REMOTE
  if docker image inspect blussit-backend:current >/dev/null 2>&1; then docker tag blussit-backend:current blussit-backend:previous; fi
  docker tag blussit-backend:$TAG blussit-backend:current
  docker compose up -d --remove-orphans"

# Apply a changed Caddyfile without dropping connections (a failed reload keeps the old config running)
"${SSH[@]}" "cd $REMOTE && docker compose exec -T caddy caddy reload --config /etc/caddy/Caddyfile >/dev/null 2>&1" \
  || printf 'NOTE: Caddy reload did not apply — the old front-door config is still running.\n' >&2

printf 'Waiting for the API and worker to be healthy (up to %ss)...\n' "$WAIT_SECONDS"
ok=false
for ((i = 0; i < WAIT_SECONDS; i += 5)); do
  api="$("${SSH[@]}" "docker inspect -f '{{.State.Health.Status}}' blussit-api-1 2>/dev/null" || true)"
  worker="$("${SSH[@]}" "docker inspect -f '{{.State.Health.Status}}' blussit-worker-1 2>/dev/null" || true)"
  if [[ "$api" == "healthy" && "$worker" == "healthy" ]]; then ok=true; break; fi
  sleep 5
done
abort() {
  printf '%s — rolling back.\n' "$1" >&2
  "${SSH[@]}" "docker logs --tail 30 blussit-api-1 2>&1 | tail -30; docker logs --tail 15 blussit-worker-1 2>&1 | tail -15" >&2 || true
  rollback
  exit 1
}
[[ "$ok" == true ]] || abort "The API/worker did not become healthy"

# 4b. Smoke test through the PUBLIC front door (Caddy + TLS + app), not just the container's own health
FRONT="$("${SSH[@]}" "grep -E '^API_HOSTS=' $REMOTE/.env | head -1 | cut -d= -f2- | tr -d '\"' | awk '{print \$1}'")"
[[ -n "$FRONT" ]] || abort "Could not read API_HOSTS on the server"
smoke() {
  local label="$1" url="$2" want="$3" code
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12; do
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$url" || true)"
    [[ "$code" == "$want" ]] && { printf '  smoke ok: %s (%s)\n' "$label" "$code"; return 0; }
    sleep 5
  done
  abort "Smoke test failed: $label answered ${code:-no response} (wanted $want)"
}
smoke "readiness"       "https://$FRONT/api/ready" 200
smoke "services list"   "https://$FRONT/api/v1/services?page_size=1" 200
smoke "vehicle types"   "https://$FRONT/api/v1/vehicle-types?active_only=true" 200
smoke "metrics hidden"  "https://$FRONT/api/metrics" 404

# 4c. Bake: watch real traffic's 5xx rate for a short while; a release that is "healthy" but erroring is rolled back
printf 'Watching error rate for %ss...\n' "$BAKE_SECONDS"
for ((i = 0; i < BAKE_SECONDS; i += 15)); do
  sleep 15
  rc=0
  "${SSH[@]}" "docker exec blussit-api-1 python -m app.scripts.metrics_summary --max-error-rate 0.05 --min-requests 20 >/dev/null" || rc=$?
  [[ $rc -ne 1 ]] || abort "More than 5% of requests are failing with 5xx after the switch"
  state="$("${SSH[@]}" "docker inspect -f '{{.State.Health.Status}}' blussit-api-1 blussit-worker-1 | tr '\n' ' '" || true)"
  [[ "$state" == "healthy healthy " ]] || abort "A container turned unhealthy during the watch ($state)"
done

# 4d. This release passed everything: it is the new last-good rollback target
"${SSH[@]}" "docker tag blussit-backend:$TAG blussit-backend:last-good && echo $TAG > $REMOTE/LAST_GOOD"

# 4e. Nightly encrypted database backup + weekly restore check (only when the backup key is configured)
if "${SSH[@]}" "grep -qE '^BACKUP_ENCRYPTION_KEY=.+' $REMOTE/secrets/.env.production"; then
  "${SSH[@]}" "sudo tee /etc/cron.d/blussit-backup >/dev/null <<'CRON'
# Managed by scripts/deploy-lightsail.sh — database backup to R2 (02:30 IST) and a weekly restore check (Sun 03:15 IST)
30 21 * * * root cd /opt/blussit && docker compose exec -T worker python -m app.scripts.backup_mongo >> /var/log/blussit-backup.log 2>&1
45 21 * * 0 root cd /opt/blussit && docker compose exec -T worker python -m app.scripts.backup_mongo --restore-check >> /var/log/blussit-backup.log 2>&1
CRON
sudo chmod 644 /etc/cron.d/blussit-backup" && printf 'Backup cron installed.\n'
else
  printf 'NOTE: BACKUP_ENCRYPTION_KEY is not set in %s — no automated backup is scheduled.\n' "$ENV_FILE" >&2
fi

# 5. Tidy: keep the three newest image tags
"${SSH[@]}" "docker images blussit-backend --format '{{.Tag}}' | grep -vE '^(current|previous|last-good)\$' | sort -r | tail -n +4 | xargs -r -I{} docker rmi blussit-backend:{} >/dev/null 2>&1 || true; docker image prune -f >/dev/null"

printf '\nDeployed %s. Containers:\n' "$TAG"
"${SSH[@]}" "cd $REMOTE && docker compose ps --format 'table {{.Name}}\t{{.Status}}'"
