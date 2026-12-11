# One image for a Topcoat node and all parts of its stack on an Unraid host (#845, D132 amendment):
# the node, the Docker read proxy, the Docker restart proxy and the model runner are the same
# binary (topcoat-node and its subcommands). Ubuntu, because the pinned llama.cpp CPU build needs
# glibc. Build context is the repository root:
#   docker build -f deploy/unraid/Dockerfile -t sloppy-topcoat-unraid:local .
# ffprobe (media.probe) and sqlite3 (media.history) are dependencies of this image, not of the
# node binary. Nothing here listens on a network port.
ARG GO_VERSION=1.27.5
FROM golang:${GO_VERSION} AS build
WORKDIR /src/node
COPY node/go.mod node/go.sum ./
RUN go mod download
COPY node/ ./
ARG VERSION=0.1.0-dev
RUN CGO_ENABLED=0 go build -trimpath -buildvcs=false \
    -ldflags "-s -w -X topcoat/node/internal/version.Version=${VERSION}" \
    -o /out/topcoat-node ./cmd/topcoat-node

FROM ubuntu:24.04
# ids (D132 section 1): node 10001 (its data volume from the earlier tools container keeps this
# owner), read proxy 2102 with socket group 2100, restart proxy 2104 with socket group 2103, model
# runner 2105 with socket group 2106. Each socket folder belongs to its part and its group only.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tzdata libgomp1 libstdc++6 ffmpeg sqlite3 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 topcoat && useradd -M -N -u 10001 -g 10001 -s /usr/sbin/nologin topcoat \
    && mkdir -p /data/models /data/runtime /run/topcoat-dr /run/topcoat-rs /run/topcoat-mr \
    && chown 10001:10001 /data /data/models /data/runtime && chmod 0750 /data/models /data/runtime \
    && chown 2102:2100 /run/topcoat-dr && chown 2104:2103 /run/topcoat-rs && chown 2105:2106 /run/topcoat-mr \
    && chmod 0750 /run/topcoat-dr /run/topcoat-rs /run/topcoat-mr
COPY --from=build /out/topcoat-node /usr/local/bin/topcoat-node
COPY deploy/node-cpu/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod 0755 /usr/local/bin/entrypoint.sh
ENV TOPCOAT_NODE_DATA_DIR=/data TOPCOAT_HOST_PROC=/host/proc
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
