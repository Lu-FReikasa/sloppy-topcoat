#!/usr/bin/env bash
# Builds the Unraid plugin: a Slackware package (node binary, scripts, settings page) and the .plg
# that installs it. Usage: deploy/unraid-plugin/build.sh VERSION [OUT_DIR] [NODE_BINARY]
# Without NODE_BINARY the node is built from this checkout.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
version=${1:?usage: build.sh VERSION [OUT_DIR] [NODE_BINARY]}
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "VERSION must be like 1.2.3" >&2; exit 1; }
out=${2:-$here/dist}
binary=${3:-}
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT

cp -a "$here/src/." "$stage/"
mkdir -p "$stage/usr/local/sbin" "$out"
if [ -n "$binary" ]; then
  cp "$binary" "$stage/usr/local/sbin/topcoat-node"
else
  (cd "$here/../../node" && CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -buildvcs=false \
    -ldflags "-s -w -X topcoat/node/internal/version.Version=$version" \
    -o "$stage/usr/local/sbin/topcoat-node" ./cmd/topcoat-node)
fi
chmod 0755 "$stage/usr/local/sbin/topcoat-node" \
  "$stage/usr/local/emhttp/plugins/topcoat/scripts/topcoat.sh" "$stage/usr/local/emhttp/plugins/topcoat/event/"*

tar -C "$stage" --owner=0 --group=0 -cJf "$out/topcoat-$version.txz" usr
sum=$(sha256sum "$out/topcoat-$version.txz" | cut -d' ' -f1)
sed -e "s/@VERSION@/$version/" -e "s/@SHA256@/$sum/" "$here/topcoat.plg.in" >"$out/topcoat.plg"
echo "built $out/topcoat.plg and topcoat-$version.txz"
