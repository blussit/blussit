# Isolated QA stack (temporary — 2026-12 testing round)

Stands up a SECOND, fully isolated copy of the backend (same image, same code) against its OWN local
MongoDB — never the shared production Atlas cluster — so load testing and security testing can never slow
down the real site or touch real customer data.

## Bring up
```
scp -i ~/.ssh/blussit_lightsail deploy/lightsail/qa/docker-compose.qa.yml ubuntu@13.203.100.96:/opt/blussit/qa/
scp -i ~/.ssh/blussit_lightsail deploy/lightsail/qa/.env.qa ubuntu@13.203.100.96:/opt/blussit/qa/   # NOT committed — see below
ssh -i ~/.ssh/blussit_lightsail ubuntu@13.203.100.96 'cd /opt/blussit/qa && docker compose -p blussit-qa up -d'
```

## Point api-new.blussit.com at it (swap)
Edit `/opt/blussit/Caddyfile` on the server: change `reverse_proxy api:8080 { ... }`'s target host from `api`
to `qa-api` (same port, same block otherwise), then `docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile`.
**`test.blussit.com` now serves the isolated QA backend until reverted.**

## Revert (point back at the real test stack)
Change `qa-api` back to `api` in the Caddyfile, reload Caddy again.

## Tear down
```
ssh -i ~/.ssh/blussit_lightsail ubuntu@13.203.100.96 'cd /opt/blussit/qa && docker compose -p blussit-qa down -v'
```
`down -v` deletes the QA Mongo's data volume — there is nothing in it worth keeping.

## `.env.qa`
A copy of `backend/.env.production` with exactly these fields changed (nothing else — same WhatsApp, SMS,
Maps, Delhivery credentials as production, since those don't move money and don't need isolating):
- `MONGO_URI` → `mongodb://qa-mongo:27017/?replicaSet=rs0&directConnection=true`
- `MONGO_DB_NAME` → unchanged (same name; it is a different physical Mongo instance, so no collision)
- `RAZORPAY_KEY_ID` / `RAZORPAY_KEY_SECRET` → Razorpay TEST-mode keys (ask the founder for these; a
  placeholder `rzp_test_` pair makes the app start in "test" mode safely — real payment calls will fail with
  a clean 401 from Razorpay itself until real test keys are supplied, which is safe: no money moves and no
  stray live orders are created)
- `RAZORPAY_WEBHOOK_SECRET` → leave as-is (the webhook isn't reachable on this hostname; not exercised)
- `PUBLIC_BASE_URL` → unchanged (`https://api.blussit.com` — informational only, not used for anything
  this stack serves)
- `APP_ENV` → `staging` (keeps `RATE_LIMIT_ENABLED`/`DEBUG=false`/real security headers active — this is
  the thing being tested — while skipping `APP_ENV=production`'s hard invariant checks that would otherwise
  refuse to boot on a placeholder Razorpay key)
- `BACKUP_ENCRYPTION_KEY` → removed (no backups of throwaway test data)

This file is NOT committed (git-ignored, like `backend/.env.production`) — it contains the same live
WhatsApp/SMS/Maps/Delhivery secrets as production. It is generated once on the server from
`backend/.env.production` plus the overrides above and deleted when the QA stack is torn down.
