#!/bin/sh
set -eu

: "${SECURE_STATIC_MODE:=auto}"
: "${POMERIUM_CONFIG:=/etc/pomerium/config.yaml}"
: "${NGINX_PUBLIC_CONFIG:=/etc/secure-static/nginx/public.conf}"
: "${NGINX_SECURE_CONFIG:=/etc/secure-static/nginx/secure.conf}"

mkdir -p /run/nginx /var/cache/nginx /var/lib/pomerium

has_pomerium_config() {
  [ -s "$POMERIUM_CONFIG" ] && grep -q '^routes:' "$POMERIUM_CONFIG"
}

case "$SECURE_STATIC_MODE" in
  public)
    mode="public"
    ;;
  secure)
    if ! has_pomerium_config; then
      echo "SECURE_STATIC_MODE=secure but no generated Pomerium config found at $POMERIUM_CONFIG" >&2
      echo "Run: ./scripts/init-secrets.sh && ./scripts/compile-acl.py" >&2
      exit 1
    fi
    mode="secure"
    ;;
  auto)
    if has_pomerium_config; then
      mode="secure"
    else
      mode="public"
    fi
    ;;
  *)
    echo "SECURE_STATIC_MODE must be one of: auto, public, secure" >&2
    exit 1
    ;;
esac

if [ "$mode" = "public" ]; then
  if [ ! -f "$NGINX_PUBLIC_CONFIG" ]; then
    echo "Missing nginx public config: $NGINX_PUBLIC_CONFIG" >&2
    exit 1
  fi
  echo "Starting in PUBLIC mode: nginx serves /srv/sites directly on :8000"
  exec nginx -c "$NGINX_PUBLIC_CONFIG" -g 'daemon off;'
fi

if [ ! -f "$NGINX_SECURE_CONFIG" ]; then
  echo "Missing nginx secure config: $NGINX_SECURE_CONFIG" >&2
  exit 1
fi

if [ ! -f "$POMERIUM_CONFIG" ]; then
  echo "Missing Pomerium config: $POMERIUM_CONFIG" >&2
  exit 1
fi

echo "Starting in SECURE mode: nginx listens on :8000; Pomerium listens on 127.0.0.1:8001; nginx origin listens on 127.0.0.1:8080"
nginx -c "$NGINX_SECURE_CONFIG" -g 'daemon off;' &
nginx_pid=$!

pomerium -config "$POMERIUM_CONFIG" &
pomerium_pid=$!

shutdown() {
  kill "$nginx_pid" "$pomerium_pid" 2>/dev/null || true
  wait "$nginx_pid" "$pomerium_pid" 2>/dev/null || true
}
trap shutdown INT TERM

while true; do
  if ! kill -0 "$nginx_pid" 2>/dev/null; then
    wait "$nginx_pid"
    exit $?
  fi
  if ! kill -0 "$pomerium_pid" 2>/dev/null; then
    wait "$pomerium_pid"
    exit $?
  fi
  sleep 1
done
