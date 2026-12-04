# Tool node in containers (hosts without systemd, e.g. Unraid)

Two containers from one image. Placeholders: hub `https://hub.example.lan:8443`, data folder
`/mnt/user/appdata/topcoat-tools`, socket folder `/mnt/user/appdata/topcoat-tools/run` (or a
named volume), Docker's group `281` (look it up: `stat -c %g /var/run/docker.sock`).
Status: UNVERIFIED on real hardware until the maintainer's first run (#389).

```bash
docker build -f deploy/node-tools/Dockerfile -t sloppy-topcoat-node-tools:local .   # on a build machine
docker save sloppy-topcoat-node-tools:local | gzip | ssh <host> 'gunzip | docker load'  # to the host
```

**1. The Docker read proxy** – the only container that sees docker.sock. It passes on GET of
list/inspect/logs, only the fields the node uses (no environment, no command lines).

```bash
docker volume create topcoat-dr
docker run -d --name topcoat-docker-read --restart unless-stopped \
  --network none --read-only --user 10001:10001 --group-add 281 \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v topcoat-dr:/run/dr \
  --entrypoint topcoat-node sloppy-topcoat-node-tools:local \
  docker-read-proxy --listen unix:///run/dr/docker.sock --socket-group 10001 --docker unix:///var/run/docker.sock
```

The proxy runs as UID/GID 10001 with Docker's group added (to open docker.sock) and makes its
socket 0660 for group 10001, which the node container has. The image owns `/run/dr` as 10001, so
a new named volume starts with that owner; a volume that existed before needs
`chown 10001:10001 "$(docker volume inspect topcoat-dr --format '{{.Mountpoint}}')"`.
The node's hub URL is the address the host reaches the hub at (as for any other node).

**2. The node** – outbound only, no docker.sock, everything else read-only.

```bash
docker run -d --name topcoat-tools --init --restart unless-stopped \
  --read-only --tmpfs /tmp \
  -e TOPCOAT_HUB_URL=https://hub.example.lan:8443 -e TOPCOAT_PAIR_CODE=ABCD-1234 \
  -e TOPCOAT_CA_FINGERPRINT=sha256:<64 hex> -e TOPCOAT_NODE_NAME=tools-<host> \
  -v /mnt/user/appdata/topcoat-tools:/data \
  -v topcoat-dr:/run/dr:ro \
  -v /proc:/host/proc:ro \
  -v /mnt/user/<share>:/mnt/user/<share>:ro \
  sloppy-topcoat-node-tools:local
```

The data folder must belong to UID 10001 (`chown 10001:10001`). Mount released folders at the same
path as on the host, so paths in answers match what a person sees. Then, in the hub, the node's
config: `roles: [tools]`, `tools.docker_host: unix:///run/dr/docker.sock`,
`tools.read_roots: [...]` (the mounted folders) and the capabilities: `system.*`, `disk.usage`,
`docker.ps/inspect/logs`, `compose.projects`, `inventory.snapshot`, `health.check`, `logs.search`,
`files.list`, `files.read`, `files.search`, `media.probe`, `media.history`. Without systemd the journal and service
capabilities are not offered. Update: build a new image, `docker load`, re-create the two
containers; the data folder keeps the node's identity.

**Play history (`media.history`, #400).** Mount the media server's database folder read-only and name the
file in the node's config, for example
`"media_databases": {"plex": "/mnt/user/appdata/plex/Library/Application Support/Plex Media Server/Plug-in Support/Databases/com.plexapp.plugins.library.db"}`
(Jellyfin: `.../data/jellyfin.db`), and add `media.history` to its capabilities. The folder must also be in
`read_roots`. The node reads it with fixed
queries only (never passwords or tokens) while the server runs: SQLite reads the server's write-ahead log
through the `-shm` file the server keeps next to it, so recent plays are included. Mount the whole folder,
not the single file. UNVERIFIED on real hardware.
