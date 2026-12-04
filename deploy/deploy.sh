#!/usr/bin/env bash
# Kyanite landing deploy — repo truth -> org VPS srv1542844 (100.92.68.103).
#
# Sanctioned path: root SSH (Platform ruling 15116). The live tree is owned by
# uid 501 / gid 50 (staff); uid 501 has no account on the VPS, so the owner is
# pinned numerically. Override with VPS_HOST=... to run from another host.
#
# Usage: deploy.sh [--dry-run] [--health-only]
#
# WHAT THIS SCRIPT GUARANTEES (measured 2026-12-03 against the live tree)
#   * Ownership is PINNED to the live 501:50. It is never inherited from the
#     checkout, which runs as 1001:1001.
#   * Modes are PINNED: files land 664, directories 775, app.py 664 — under
#     ANY staging umask. The pins, not the operator's umask, decide the mode.
#   * The live-only files (the root-owned backup copy of the magnet settings
#     card, the mode-600 shop-tip.html, the social-ingest media file) are
#     EXCLUDED: never transferred, never deleted, never chmod-ed.
#   * --delete is scoped by those excludes, and a pre-flight dry run runs
#     before every sync. A deletion, or any mode / owner / group change, is a
#     STOP condition: the script refuses to continue and the host is not
#     touched.
#   * Security's Stripe gate (14429) is checked on the local file AND on the
#     rsynced remote file before the container restarts. A failed check means
#     stop, and no restart.
#   * The deploy is backed up first, so the rollback target exists without an
#     ad-hoc command on the production host.
#
# WHAT THIS SCRIPT REFUSES TO DO
#   * Continue past a pre-flight that reports a deletion, a mode change, an
#     owner change or a group change.
#   * Restart the container when the Stripe gate fails, or when the readback
#     shows the protected files were touched.
#   * Compare public-surface hashes: six of the eight surfaces pass through
#     Cloudflare, which rewrites them, so the health check is a status probe.
#   * Run `docker compose up` — the live compose file and the repo's are
#     different files; this is a restart only.
#
# Law: repo is TRUTH after the 08-25 fold-back; live-patching the VPS without
# a commit is the drift class that ate this site twice (lazy-media.js Jul 17,
# orphaned posts Aug 25). Edit the repo, run this, never sed the VPS.
#
# Staging: stage the checkout with `umask 002` (the --chmod pins below make
# the sync result umask-independent; the census printed by this script shows
# the staged modes so a wrong umask is visible before the sync).
set -euo pipefail
cd "$(dirname "$0")/.."
umask 002

VPS_HOST="${VPS_HOST:-root@100.92.68.103}"
VPS_DIR="/docker/kyanite-landing"
CONTAINER="kyanite-landing"
CHOWN="501:50"
CHMOD_TREE="Du=rwx,Dg=rwx,Do=rx,Fu=rw,Fg=rw,Fo=r"
CHMOD_FILE="Fu=rw,Fg=rw,Fo=r"

DRY=0
HEALTH_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --health-only) HEALTH_ONLY=1 ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done

health() {
  local i
  for i in 1 2 3 4 5; do
    if curl -sf -o /dev/null --max-time 10 https://kyanitelabs.tech; then
      echo "HEALTH OK (attempt $i)"; return 0
    fi
    sleep 3
  done
  echo "HEALTH FAIL — https://kyanitelabs.tech not answering after restart"; return 1
}

if [[ $HEALTH_ONLY == 1 ]]; then health; exit $?; fi

# The tree sync. -c compares by checksum so the files whose bytes already
# match are not rewritten; --delete is scoped by the excludes; --chown and
# --chmod pin what lands, independent of who staged the checkout and of the
# staging umask.
RSYNC_TREE=(
  -a -c --delete
  "--chown=$CHOWN"
  "--chmod=$CHMOD_TREE"
  --exclude '.git' --exclude '._*' --exclude '.DS_Store'
  --exclude 'backups' --exclude '_backup*' --exclude 'deploy'
  --exclude '.magnet-settings-card.html.pre-linked-*'
  --exclude 'shop-tip.html' --exclude 'social-ingest'
)
RSYNC_APP=(
  -a
  "--chown=$CHOWN"
  "--chmod=$CHMOD_FILE"
)

ITEM="$(mktemp)"; ERR="$(mktemp)"
trap 'rm -f "$ITEM" "$ERR"' EXIT

# --- staging census: make a wrong umask visible before anything is synced ---
# The pins make the SYNC result umask-independent; the census shows whether the
# CHECKOUT itself matches the live baseline (95 files @ 664, 9 dirs @ 775).
census() {
  local f d
  echo "== staged checkout census (live baseline: 95 files @ 664, 9 dirs @ 775) =="
  echo "-- files --"; find templates static -type f -printf '%m\n' | sort | uniq -c | sed 's/^/   /'
  echo "-- dirs  --"; find templates static -type d -printf '%m\n' | sort | uniq -c | sed 's/^/   /'
  echo "-- app.py --"; stat -c '   %a %n' app.py
  f="$(find templates static -type f -printf '%m\n' | sort -u | tr '\n' ' ')"
  d="$(find templates static -type d -printf '%m\n' | sort -u | tr '\n' ' ')"
  if [[ "$f" != "664 " || "$d" != "775 " ]]; then
    echo "WARN: the checkout was staged under a different umask (files: $f dirs: $d)."
    echo "      The --chmod pins below still land 664/775 on the host; re-stage with"
    echo "      'umask 002' so the checkout matches the live baseline too."
  fi
}

# --- the gate: a deletion or a mode/owner/group change is a stop condition ---
# rsync --itemize-changes prints 11 characters: Y X c s t p o g u a x
#   Y = update type, X = file type, then the attribute flags, where
#   p = permissions differ, o = owner differs, g = group differs,
#   '.' = unchanged, '+' = set to this value (a newly created file).
# A deletion prints as "*deleting   path".
gate_itemize() {
  local file="$1" label="$2"
  local del=0 perm=0 own=0 grp=0 n=0 line flags
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ -z "$line" ]] && continue
    if [[ "$line" == \** ]]; then
      del=$((del+1)); echo "   STOP  deletion:      $line"; continue
    fi
    if [[ "$line" =~ ^([<>ch.+h][fdLDS].{9})\ (.+)$ ]]; then
      flags="${BASH_REMATCH[1]}"
      n=$((n+1))
      if [[ "${flags:5:1}" == "p" ]]; then perm=$((perm+1)); echo "   STOP  mode change:  $line"; fi
      if [[ "${flags:6:1}" == "o" ]]; then own=$((own+1));   echo "   STOP  owner change: $line"; fi
      if [[ "${flags:7:1}" == "g" ]]; then grp=$((grp+1));   echo "   STOP  group change: $line"; fi
    fi
  done < "$file"
  echo "$label: entries=$n deletions=$del mode-changes=$perm owner-changes=$own group-changes=$grp"
  [[ $del -eq 0 && $perm -eq 0 && $own -eq 0 && $grp -eq 0 ]]
}

# --- pre-flight: the same rsync as a dry run, itemized, gated ---
preflight() {
  local rc=0
  echo "== pre-flight: rsync --dry-run --itemize-changes -> $VPS_HOST:$VPS_DIR/ =="
  rsync "${RSYNC_TREE[@]}" --dry-run --itemize-changes -e ssh \
    ./templates ./static "$VPS_HOST:$VPS_DIR/" >"$ITEM" 2>"$ERR" || rc=$?
  cat "$ITEM"
  if [[ -s "$ERR" ]]; then echo "-- rsync stderr --"; cat "$ERR"; fi
  if [[ $rc -ne 0 ]]; then echo "STOP: rsync dry run exited $rc" >&2; return 1; fi
  echo "-- tree --"
  gate_itemize "$ITEM" "TREE" || return 1

  rc=0
  : >"$ITEM"; : >"$ERR"
  rsync "${RSYNC_APP[@]}" --dry-run --itemize-changes -e ssh \
    ./app.py "$VPS_HOST:$VPS_DIR/overrides/app.py" >"$ITEM" 2>"$ERR" || rc=$?
  cat "$ITEM"
  if [[ -s "$ERR" ]]; then echo "-- rsync stderr --"; cat "$ERR"; fi
  if [[ $rc -ne 0 ]]; then echo "STOP: rsync dry run exited $rc" >&2; return 1; fi
  echo "-- app.py --"
  gate_itemize "$ITEM" "APP.PY" || return 1
}

# --- Security's gate 14429: the Stripe webhook fails closed ---
gate_local() {
  local f="$1" rc=0
  if grep -q 'def verify_stripe_signature' "$f"; then
    echo "GATE1-OK   $f: def verify_stripe_signature present"
  else
    echo "GATE1-FAIL $f: def verify_stripe_signature MISSING" >&2; rc=1
  fi
  if grep -q 'webhook_endpoints/verify' "$f"; then
    echo "GATE2-FAIL $f: webhook_endpoints/verify PRESENT" >&2; rc=1
  else
    echo "GATE2-OK   $f: webhook_endpoints/verify absent"
  fi
  return $rc
}

gate_remote() {
  ssh "$VPS_HOST" "set -e; grep -q 'def verify_stripe_signature' '$VPS_DIR/overrides/app.py'; ! grep -q 'webhook_endpoints/verify' '$VPS_DIR/overrides/app.py'" \
    && echo "GATE-OK   remote $VPS_DIR/overrides/app.py" \
    || { echo "GATE-FAIL remote $VPS_DIR/overrides/app.py" >&2; return 1; }
}

# --- the protected files must come out of the sync untouched ---
check_protected() {
  local rc=0 mode owner path got
  while read -r mode owner path; do
    got="$(ssh -n "$VPS_HOST" "stat -c '%a %u:%g' '$VPS_DIR/$path'")" || rc=1
    if [[ "$got" == "$mode $owner" ]]; then
      echo "PROTECTED-OK   $path: $got"
    else
      echo "PROTECTED-FAIL $path: want '$mode $owner' got '$got'" >&2; rc=1
    fi
  done <<'EOF'
600 0:0 templates/shop-tip.html
644 0:0 templates/.magnet-settings-card.html.pre-linked-20261114
644 501:50 static/social-ingest/._minimax-m3-operator-era-20260603.mp4
EOF
  return $rc
}

census

# The Stripe gate on the staged file, before anything is synced.
echo "== security gate on the staged file =="
gate_local ./app.py || { echo "STOP: the staged app.py fails gate 14429 — nothing synced, nothing restarted" >&2; exit 1; }

# The pre-flight dry run is the gate on the sync itself: deletions and
# mode/owner/group changes stop the deploy.
preflight || { echo "STOP: pre-flight reported a deletion or a mode/owner/group change — nothing synced, nothing restarted" >&2; exit 1; }

if [[ $DRY == 1 ]]; then
  echo "== protected files (read-only) =="
  check_protected || { echo "STOP: a protected file is not in its expected mode/owner" >&2; exit 1; }
  echo "DRY RUN complete — no backup, no writes, no restart"
  exit 0
fi

# --- backup: the rollback target must exist without an ad-hoc host command ---
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
echo "== backup =="
ssh "$VPS_HOST" "cp -a '$VPS_DIR/overrides/app.py' '$VPS_DIR/overrides/app.py.bak-pre-deploy-$STAMP' \
  && tar czf '/root/kyanite-landing-pre-deploy-$STAMP.tar.gz' -C '$VPS_DIR' templates static overrides \
  && sha256sum '$VPS_DIR/overrides/app.py'"

# --- the sync ---
echo "== sync =="
rsync "${RSYNC_TREE[@]}" --itemize-changes -e ssh \
  ./templates ./static "$VPS_HOST:$VPS_DIR/"
rsync "${RSYNC_APP[@]}" --itemize-changes -e ssh \
  ./app.py "$VPS_HOST:$VPS_DIR/overrides/app.py"

# --- security gate again, on the rsynced remote file, before any restart ---
echo "== security gate on the rsynced remote file =="
gate_local ./app.py || { echo "STOP: local app.py failed gate 14429 — NOT restarting" >&2; exit 1; }
gate_remote || { echo "STOP: the rsynced remote app.py failed gate 14429 — NOT restarting" >&2; exit 1; }

# --- readback: the modes and owners that landed, and the protected files ---
echo "== readback =="
ssh "$VPS_HOST" "sha256sum '$VPS_DIR/overrides/app.py'; \
  find '$VPS_DIR/templates' '$VPS_DIR/static' -type f -printf '%m %u:%g\n' | sort | uniq -c; \
  find '$VPS_DIR/templates' '$VPS_DIR/static' -type d -printf '%m %u:%g\n' | sort | uniq -c"
check_protected || { echo "STOP: a protected file was touched by the sync — NOT restarting" >&2; exit 1; }

# --- restart only, never compose up (the live compose file is not the repo's) ---
ssh "$VPS_HOST" "docker restart $CONTAINER" >/dev/null
echo "restarted $CONTAINER at $(date -u +%Y-%m-%dT%H:%M:%SZ)"
ssh "$VPS_HOST" "docker inspect $CONTAINER --format '{{.State.StartedAt}} {{.State.Running}}'"
health
