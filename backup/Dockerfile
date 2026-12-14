# syntax=docker/dockerfile:1

# Backup sidecar for Puszek: see docs/DEPLOYMENT.md (Backups).
FROM alpine:3.22
RUN apk add --no-cache age ca-certificates rclone sqlite tzdata \
    && addgroup -S -g 10001 puszek \
    && adduser -S -D -H -u 10001 -G puszek -s /sbin/nologin puszek
COPY --chmod=755 backup.sh /usr/local/bin/backup.sh
# rclone is configured only through RCLONE_CONFIG_* variables; an empty RCLONE_CONFIG
# means no config file.
ENV HOME=/tmp \
    XDG_CACHE_HOME=/tmp/cache \
    RCLONE_CONFIG=""
USER puszek
ENTRYPOINT ["backup.sh"]
CMD ["schedule"]
