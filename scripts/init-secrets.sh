#!/usr/bin/env sh
set -eu

if [ ! -f .env ]; then
  cp .env.example .env
fi

shared="$(head -c 32 /dev/urandom | base64)"
cookie="$(head -c 32 /dev/urandom | base64)"

tmp="$(mktemp)"
awk -v shared="$shared" -v cookie="$cookie" '
  BEGIN { seen_shared=0; seen_cookie=0 }
  /^SHARED_SECRET=/ { print "SHARED_SECRET=" shared; seen_shared=1; next }
  /^COOKIE_SECRET=/ { print "COOKIE_SECRET=" cookie; seen_cookie=1; next }
  { print }
  END {
    if (!seen_shared) print "SHARED_SECRET=" shared
    if (!seen_cookie) print "COOKIE_SECRET=" cookie
  }
' .env > "$tmp"
mv "$tmp" .env
chmod 600 .env

echo "Wrote SHARED_SECRET and COOKIE_SECRET to .env"
