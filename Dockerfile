# Static pages gateway:
# - public mode: nginx serves ./sites directly on :8000
# - secure mode: nginx fronts Pomerium on :8000, Pomerium authenticates with
#   Google OIDC, authorizes by route policy, then proxies to nginx on
#   127.0.0.1:8080
#
# All changing files/config are mounted from the host. The image contains only
# nginx, Pomerium, and the small entrypoint that chooses public vs secure mode.

ARG POMERIUM_VERSION=0.32.0
FROM pomerium/pomerium:v${POMERIUM_VERSION} AS pomerium

FROM nginx:1.27-alpine

RUN apk add --no-cache ca-certificates tini \
  && rm -f /etc/nginx/conf.d/default.conf

COPY --from=pomerium /bin/pomerium /usr/local/bin/pomerium
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

EXPOSE 8000

ENTRYPOINT ["/sbin/tini", "--", "/usr/local/bin/entrypoint.sh"]
