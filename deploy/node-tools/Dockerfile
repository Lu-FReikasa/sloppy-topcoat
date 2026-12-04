# A tool node (role tools) in a container, for a host where the node cannot be installed as a
# service (no systemd, e.g. Unraid). Build context is the repository root:
#   docker build -f deploy/node-tools/Dockerfile -t sloppy-topcoat-node-tools:local .
# Outbound only, no port. It reads the host through what is mounted read-only (/host/proc, the
# released folders) and Docker only through the read proxy's socket, never docker.sock itself.
# ffprobe is here for media.probe (it reads headers of media files in the released folders) and
# sqlite3 for media.history (fixed read-only queries on a media server's database, #400); both are
# dependencies of this image, not of the node binary.
ARG GO_VERSION=1.27.4
FROM golang:${GO_VERSION} AS build
WORKDIR /src/node
COPY node/go.mod node/go.sum ./
RUN go mod download
COPY node/ ./
ARG VERSION=0.1.0-dev
RUN CGO_ENABLED=0 go build -trimpath -buildvcs=false \
    -ldflags "-s -w -X topcoat/node/internal/version.Version=${VERSION}" \
    -o /out/topcoat-node ./cmd/topcoat-node

FROM alpine:3.22
# gcompat: the node binary is linked against glibc's loader (purego); on musl it runs through it
RUN apk add --no-cache ca-certificates tzdata ffmpeg sqlite gcompat \
    && addgroup -g 10001 topcoat && adduser -D -H -u 10001 -G topcoat topcoat \
    && mkdir -p /run/dr /data && chown 10001:10001 /run/dr /data
COPY --from=build /out/topcoat-node /usr/local/bin/topcoat-node
COPY deploy/node-cpu/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod 0755 /usr/local/bin/entrypoint.sh
ENV TOPCOAT_NODE_DATA_DIR=/data TOPCOAT_HOST_PROC=/host/proc
VOLUME /data
# the node runs unprivileged; the read proxy (same image, see README) runs with the docker group
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
