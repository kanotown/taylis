#!/usr/bin/env bash
# New values for this server's own secrets: SECRET_KEY, POSTGRES_PASSWORD and S3_SECRET_KEY (infra/README.md
# 「秘密の値の交換」). The app is down for about a minute; nobody is signed out (docs/SECURITY.md §7).
#
#   rotate-secrets.sh --dump-dir DIR [--dry-run]      (on the server, as a user who may write infra/.env)
#
# 1. a dump of the database into DIR and a copy of .env (.env.before-rotation-<time>, mode 600)
# 2. app stopped; the database role's password changed; the new .env put in place
# 3. the API keys entered in the app (AI, Notion, …) encrypted again under the new SECRET_KEY
# 4. everything started again; wait for /readyz
# If a step fails, the old password, .env and encryption are put back and the server is started as it was.
# No secret is printed or put on a command line.
#
# It works on the running compose project (PROJECT, default chikuwachat): its files and images are read from the
# app container, so it is the same for a production server and for the demo (PROJECT=taylis-demo).
set -Eeuo pipefail  # -E: the undo below also runs for a failure inside a function

PROJECT="${PROJECT:-chikuwachat}"
DUMP_DIR=""
DRY_RUN=0
while (($#)); do
  case "$1" in
    --dump-dir) DUMP_DIR="${2:?--dump-dir needs a directory}"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    *) sed -n '2,6p' "$0" >&2; exit 2 ;;
  esac
done
log() { echo "[$(date -u +%FT%TZ)] $*"; }
die() { log "$*" >&2; exit 1; }
[ -d "$DUMP_DIR" ] || die "--dump-dir must name an existing directory"
command -v openssl >/dev/null || die "openssl is missing"

container() {
  docker ps -q --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.service=$1" \
    --filter "label=com.docker.compose.oneoff=False"
}
label() { docker inspect -f "{{index .Config.Labels \"com.docker.compose.project.$2\"}}" "$1"; }
APP="$(container app)"
[ -n "$APP" ] || die "no running app container in the compose project $PROJECT"
INFRA="$(label "$APP" working_dir)"
cd "$INFRA"
COMPOSE=(docker compose -p "$PROJECT")
IFS=, read -r -a files <<< "$(label "$APP" config_files)"
for file in "${files[@]}"; do COMPOSE+=(-f "$file"); done
COMPOSE+=(--profile proxy)
CHIKUWA_SERVER_IMAGE="$(docker inspect -f '{{.Config.Image}}' "$APP")"
CADDY="$(container caddy)"
[ -n "$CADDY" ] || die "no running caddy container in the compose project $PROJECT"
CHIKUWA_WEB_IMAGE="$(docker inspect -f '{{.Config.Image}}' "$CADDY")"
export CHIKUWA_SERVER_IMAGE CHIKUWA_WEB_IMAGE

[ -w .env ] || die "$INFRA/.env is not writable for $(id -un)"
value() { sed -n "s/^$1=//p" "${2:-.env}" | tail -n 1; }
for name in SECRET_KEY POSTGRES_PASSWORD S3_SECRET_KEY; do
  [ "$(grep -c "^$name=" .env)" = 1 ] || die ".env must have exactly one $name= line"
  [[ "$(value "$name")" =~ ^[A-Za-z0-9_+/=-]{8,}$ ]] || die "$name in .env is quoted or has unusual characters: change it by hand"
done
DBUSER="$(value POSTGRES_USER)"; DBUSER="${DBUSER:-chikuwa}"
DBNAME="$(value POSTGRES_DB)"; DBNAME="${DBNAME:-chikuwa}"
[[ "$DBUSER" =~ ^[a-z_][a-z0-9_]*$ ]] || die "unexpected POSTGRES_USER"
"${COMPOSE[@]}" config -q
"${COMPOSE[@]}" exec -T app python -m app.cli reseal-keys --help >/dev/null 2>&1 \
  || die "the running release has no reseal-keys command: upgrade the server first"

log "project $PROJECT in $INFRA, image $CHIKUWA_SERVER_IMAGE"
if [ "$DRY_RUN" = 1 ]; then log "dry run: everything needed is there, nothing changed"; exit 0; fi

umask 077
STAMP="$(date +%Y%m%d%H%M%S)"
OLD=".env.before-rotation-$STAMP"
NEW=".env.new-$STAMP"
DUMP="$DUMP_DIR/db-before-rotation-$STAMP.dump"
"${COMPOSE[@]}" exec -T db pg_dump -U "$DBUSER" -Fc "$DBNAME" > "$DUMP"
"${COMPOSE[@]}" exec -T db pg_restore -l < "$DUMP" >/dev/null || die "the dump cannot be read"
log "dump: $DUMP"
cp -p .env "$OLD"
cp -p .env "$NEW"
new_secret_key="$(openssl rand -hex 32)" new_db="$(openssl rand -hex 32)" new_s3="$(openssl rand -hex 32)"
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in
    SECRET_KEY=*) printf 'SECRET_KEY=%s\n' "$new_secret_key" ;;
    POSTGRES_PASSWORD=*) printf 'POSTGRES_PASSWORD=%s\n' "$new_db" ;;
    S3_SECRET_KEY=*) printf 'S3_SECRET_KEY=%s\n' "$new_s3" ;;
    *) printf '%s\n' "$line" ;;
  esac
done < "$OLD" > "$NEW"
unset new_secret_key new_db new_s3
[ "$(wc -l < "$NEW")" -ge "$(wc -l < "$OLD")" ] || die "the new .env is incomplete"

# The role's password from the given .env file, over the local socket in the db container.
set_db_password() {
  printf "ALTER ROLE \"%s\" PASSWORD '%s';\n" "$DBUSER" "$(value POSTGRES_PASSWORD "$1")" \
    | "${COMPOSE[@]}" exec -T db psql -q -v ON_ERROR_STOP=1 -U "$DBUSER" -d "$DBNAME" >/dev/null
}
# Runs with .env as it is now: from the SECRET_KEY of the given file to the one in .env.
reseal_from() {
  value SECRET_KEY "$1" | "${COMPOSE[@]}" run --rm --no-deps -T -e RUN_MIGRATIONS=false app python -m app.cli reseal-keys --old-secret-file /dev/stdin
}
# In place, so the file keeps its owner and mode.
install_env() { cat "$1" > .env; }
ready() {
  local _
  for _ in $(seq 1 90); do
    if "${COMPOSE[@]}" exec -T app python -c \
      'import json, sys, urllib.request; sys.exit(0 if json.load(urllib.request.urlopen("http://127.0.0.1:8000/readyz", timeout=3)).get("status") == "ok" else 1)' \
      >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  return 1
}

undo() {
  trap - ERR INT TERM
  set +e
  log "failed: putting the old secrets back" >&2
  "${COMPOSE[@]}" stop app
  "${COMPOSE[@]}" up -d --wait db
  set_db_password "$OLD"
  install_env "$OLD"
  reseal_from "$NEW"
  "${COMPOSE[@]}" up -d
  if ready; then log "the server runs with the old secrets again" >&2
  else log "the server did not become ready: look at the logs; the dump is $DUMP, the old .env $INFRA/$OLD" >&2; fi
  rm -f "$NEW"
  exit 1
}
trap undo ERR INT TERM

DOWN=$SECONDS
log "stop the app"
"${COMPOSE[@]}" stop app
set_db_password "$NEW"
install_env "$NEW"
# Exit 3 = a key neither secret opens: it was unreadable before too, and must not stop the change.
resealed=0
reseal_from "$OLD" || resealed=$?
case "$resealed" in
  0) ;;
  3) log "a stored API key could not be read (see above): enter it again in the app" ;;
  *) undo ;;
esac
"${COMPOSE[@]}" up -d
ready
trap - ERR INT TERM
rm -f "$NEW"
log "done: down for $((SECONDS - DOWN)) s"
log "check the server, then remove $INFRA/$OLD and older copies of .env: they hold the old secrets"
log "if this server has a site gate: make its key again (管理 → 外部サイト) and put it in the gate's config.php"
