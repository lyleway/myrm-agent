#!/bin/sh
set -eu

# Runtime deploy mode for the static SPA: one built image serves sandbox, local and tauri modes.
case "${MYRM_DEPLOY_MODE:-sandbox}" in
  sandbox|local|tauri)
    mode="${MYRM_DEPLOY_MODE:-sandbox}"
    ;;
  *)
    echo "MYRM_DEPLOY_MODE must be sandbox, local or tauri" >&2
    exit 1
    ;;
esac

cat > /srv/frontend/runtime-config.js <<EOF
window.MYRM_RUNTIME_CONFIG = { deployMode: "${mode}" };
EOF

exec caddy run --config /etc/caddy/Caddyfile --adapter caddyfile
