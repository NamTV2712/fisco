#!/usr/bin/env bash
# Called by FiSco CD on the GitHub-hosted runner.
set -euo pipefail
[[ "$DIGEST" =~ ^sha256:[a-f0-9]{64}$ ]] || { echo "Invalid GHCR digest" >&2; exit 2; }
: "${DEPLOY_HOST:?Missing DEPLOY_HOST}" "${DEPLOY_USER:?Missing DEPLOY_USER}"
: "${SSH_PRIVATE_KEY:?Missing SSH_PRIVATE_KEY}" "${SSH_KNOWN_HOSTS:?Missing SSH_KNOWN_HOSTS}"
image="ghcr.io/${GITHUB_REPOSITORY,,}@$DIGEST"
umask 077
keys=$(mktemp -d)
trap 'rm -f "$keys/key" "$keys/known_hosts"; rmdir "$keys"' EXIT
printf '%s\n' "$SSH_PRIVATE_KEY" > "$keys/key"
printf '%s\n' "$SSH_KNOWN_HOSTS" > "$keys/known_hosts"
ssh -T -i "$keys/key" -o IdentitiesOnly=yes -o BatchMode=yes \
  -o ConnectTimeout=15 -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$keys/known_hosts" \
  -l "$DEPLOY_USER" -- "$DEPLOY_HOST" \
  "cd /opt/fisco && test -f .env && flock -w 15 .rollout.lock bash -s -- '$image'" < deploy/rollout.sh
printf 'Deployed `%s`\n' "$image" >> "$GITHUB_STEP_SUMMARY"
