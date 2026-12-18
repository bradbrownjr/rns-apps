#!/bin/bash
# Deploy rns-apps to a Docker host (built for Unraid).
#
#   RNS_APPS_HOST=root@your-unraid ./deploy.sh          # sync pages/lib/apps.json
#   RNS_APPS_HOST=root@your-unraid ./deploy.sh --build  # also build a local image
#
# The published image is ghcr.io/bradbrownjr/rns-apps (built by GitHub
# Actions). --build is only for testing docker/ changes before pushing.
#
# App code is bind-mounted read-only into the container, so a page change is
# live on the next request. New page files are picked up within
# PAGE_REFRESH_INTERVAL minutes (default 5).
#
# The upload is unpacked into a staging folder inside DEST, then each
# top-level item is swapped in with mv, so pages are never missing for more
# than a moment. DEST itself is never replaced: the container bind-mounts that
# directory, and a renamed or recreated directory would leave it on the old one.
# DEST must be an absolute path at least three levels deep, and if it already
# holds files it must look like an rns-apps checkout (apps.json present).
set -euo pipefail

HOST="${RNS_APPS_HOST:?set RNS_APPS_HOST, e.g. root@your-unraid}"
DEST="${RNS_APPS_DEST:-/mnt/user/appdata/rns-apps/app}"
IMAGE="${RNS_APPS_IMAGE:-rns-apps:local}"
ITEMS="pages lib tools data apps.json feeds.json docker"

DEST="${DEST%/}"
case "$DEST" in
    /*/*/*) ;;
    *) echo "Refusing RNS_APPS_DEST='$DEST': use an absolute path at least three levels deep." >&2; exit 1 ;;
esac
if [[ "$DEST" =~ [\'\"\ \$\`\\] || "$DEST" == *"/../"* || "$DEST" == *"/.." || "$DEST" == *"/./"* ]]; then
    echo "Refusing RNS_APPS_DEST='$DEST': no quotes, spaces, \$, backticks, backslashes or . / .. parts." >&2
    exit 1
fi

cd "$(dirname "$0")"

for f in pages/*.mu lib/*.py tools/*.py docker/entrypoint.py; do
    python3 -m py_compile "$f"
done
python3 -c "import json; json.load(open('apps.json'))"
find . -name __pycache__ -prune -exec rm -rf {} +

# Remote side: check DEST, unpack to staging, swap items in, clean up.
REMOTE=$(cat <<EOF
set -eu
DEST='$DEST'
mkdir -p "\$DEST"
if [ -n "\$(ls -A "\$DEST")" ] && [ ! -f "\$DEST/apps.json" ]; then
    echo "Refusing: \$DEST is not empty and has no apps.json. Check RNS_APPS_DEST." >&2
    exit 1
fi
STAGE="\$DEST/.deploy-new.\$\$"
OLD="\$DEST/.deploy-old.\$\$"
rm -rf "\$DEST"/.deploy-new.* "\$DEST"/.deploy-old.*
mkdir "\$STAGE" "\$OLD"
tar -xzf - -C "\$STAGE"
for item in $ITEMS; do
    [ -e "\$STAGE/\$item" ] || continue
    if [ -e "\$DEST/\$item" ]; then mv "\$DEST/\$item" "\$OLD/\$item"; fi
    mv "\$STAGE/\$item" "\$DEST/\$item"
done
rm -rf "\$STAGE" "\$OLD"
EOF
)

# shellcheck disable=SC2086
tar -czf - $ITEMS | ssh "$HOST" "$REMOTE"
echo "Synced to $HOST:$DEST"

if [[ "${1:-}" == "--build" ]]; then
    ssh "$HOST" "docker build -t '$IMAGE' '$DEST/docker'"
    echo "Built $IMAGE - point a test container at it; the Unraid template uses GHCR."
fi
