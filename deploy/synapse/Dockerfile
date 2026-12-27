# Synapse: official image, plus a /data directory owned by the non-root
# user so the named volume inherits that ownership.
FROM ghcr.io/element-hq/synapse:v1.167.1@sha256:7349ce7195d8154b9aa1ba683cbae695d94b8eae172819bd3b372b94f2eb0550
RUN mkdir -p /data && chown 10001:10001 /data
