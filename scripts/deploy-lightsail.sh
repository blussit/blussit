#!/usr/bin/env bash
# Deploys the backend to the Lightsail VM (api + worker + Caddy via Docker Compose, in /opt/blussit).
#
#   scripts/deploy-lightsail.sh              build, validate, switch, health-check (auto-rollback on failure)
#   scripts/deploy-lightsail.sh --rollback   put the previous image back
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
SSH=(ssh -i "$KEY" -o IdentitiesOnly=yes -o ConnectTimeout=15 "$HOST")
RSYNC_SSH="ssh -i $KEY -o IdentitiesOnly=yes"

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
[[ -f "$KEY" ]] || fail "SSH key not found: $KEY"

rollback() {
  "${SSH[@]}" "cd $REMOTE && docker image inspect blussit-backend:previous >/dev/null 2>&1 || exit 3
    docker tag blussit-backend:previous blussit-backend:current && docker compose up -d --remove-orphans" \
    || fail "No previous image to roll back to"
  printf 'Rolled back to the previous image.\n'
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
rsync -az -e "$RSYNC_SSH" deploy/lightsail/docker-compose.yml deploy/lightsail/Caddyfile "$HOST:$REMOTE/"
"${SSH[@]}" "test -f $REMOTE/.env || echo 'API_HOSTS=api-new.blussit.com' > $REMOTE/.env"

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
"${SSH[@]}" "cd $REMOTE && docker build -q -t blussit-backend:$TAG backend >/dev/null && echo 'Image built.'"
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

printf 'Waiting for the API to be healthy (up to %ss)...\n' "$WAIT_SECONDS"
ok=false
for ((i = 0; i < WAIT_SECONDS; i += 5)); do
  state="$("${SSH[@]}" "docker inspect -f '{{.State.Health.Status}}' blussit-api-1 2>/dev/null" || true)"
  if [[ "$state" == "healthy" ]]; then ok=true; break; fi
  sleep 5
done
if [[ "$ok" != true ]]; then
  printf 'The API did not become healthy — rolling back.\n' >&2
  "${SSH[@]}" "docker logs --tail 30 blussit-api-1 2>&1 | tail -30" >&2 || true
  rollback
  exit 1
fi

# 5. Tidy: keep the three newest image tags
"${SSH[@]}" "docker images blussit-backend --format '{{.Tag}}' | grep -vE '^(current|previous)\$' | sort -r | tail -n +4 | xargs -r -I{} docker rmi blussit-backend:{} >/dev/null 2>&1 || true; docker image prune -f >/dev/null"

printf '\nDeployed %s. Containers:\n' "$TAG"
"${SSH[@]}" "cd $REMOTE && docker compose ps --format 'table {{.Name}}\t{{.Status}}'"
