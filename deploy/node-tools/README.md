# Tool node in containers (hosts without systemd, e.g. Unraid)

> **On Unraid use `deploy/unraid/`** (#845): one node with its parts (read proxy, model runner) as one stack,
> instead of a tools node and a CPU model node side by side. Its README moves this setup over and keeps the
> node's identity. The steps below stay for the earlier layout and for other hosts without systemd.

Two containers from one image. Placeholders: hub `https://hub.example.lan:8443`, Docker's group
`281` (look it up: `stat -c %g /var/run/docker.sock`). The node's data (its identity key and config)
lives in the named volume `topcoat-tools-data`, the read proxy's socket in the named volume
`topcoat-dr`. **Neither belongs on a share or under `/mnt/user`** (on Unraid also not
`/mnt/user/appdata`): shares are world-writable and exported, so another container or a share user
could read the node's key or put its own socket in place of the proxy's (D132 section 1).
Status: UNVERIFIED on real hardware until the maintainer's first run (#389).

```bash
docker build -f deploy/node-tools/Dockerfile -t sloppy-topcoat-node-tools:local .   # on a build machine
docker save sloppy-topcoat-node-tools:local | gzip | ssh <host> 'gunzip | docker load'  # to the host
```

**1. The Docker read proxy** – the only container that sees docker.sock. It passes on GET of
list/inspect/logs and one stats snapshot (`stream=false`), only the fields the node uses (no environment, no command lines).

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
docker volume create topcoat-tools-data
docker run -d --name topcoat-tools --init --restart unless-stopped \
  --read-only --tmpfs /tmp \
  -e TOPCOAT_HUB_URL=https://hub.example.lan:8443 -e TOPCOAT_PAIR_CODE=ABCD-1234 \
  -e TOPCOAT_CA_FINGERPRINT=sha256:<64 hex> -e TOPCOAT_NODE_NAME=tools-<host> \
  -v topcoat-tools-data:/data \
  -v topcoat-dr:/run/dr:ro \
  -v /proc:/host/proc:ro \
  -v /mnt/user/<share>:/mnt/user/<share>:ro \
  sloppy-topcoat-node-tools:local
```

The image owns `/data` as 10001, so a new named volume starts with that owner. Mount released folders at the same
path as on the host, so paths in answers match what a person sees. Then, in the hub, the node's
config: `roles: [tools]`, `tools.docker_host: unix:///run/dr/docker.sock`,
`tools.read_roots: [...]` (the mounted folders) and the capabilities: `system.*`, `disk.usage`,
`docker.ps/inspect/logs/stats`, `compose.projects`, `inventory.snapshot`, `health.check`, `logs.search`,
`files.list`, `files.read`, `files.search`, `media.probe`, `media.history`. Without systemd the journal and service
capabilities are not offered. Update: build a new image, `docker load`, re-create the two
containers; the volume `topcoat-tools-data` keeps the node's identity.

**Play history (`media.history`, #400).** Mount the media server's database folder read-only and name the
file in the node's config, for example
`"media_databases": {"plex": "/mnt/user/appdata/plex/Library/Application Support/Plex Media Server/Plug-in Support/Databases/com.plexapp.plugins.library.db"}`
(Jellyfin: `.../data/jellyfin.db`), and add `media.history` to its capabilities (the node page's file reading
section does both). Do **not** add the folder to `read_roots`: since #755 `media.history` reads the named file
without it, and a read root would also open the folder's other databases and backups to `files.*`. The path may
hold no link. Update the node first: a node from before #755 refuses a config whose database lies outside
`read_roots`. The node reads it with fixed
queries only (never passwords or tokens) while the server runs: SQLite reads the server's write-ahead log
through the `-shm` file the server keeps next to it, so recent plays are included. Mount the whole folder,
not the single file. UNVERIFIED on real hardware.

**Moving from a bind-mounted data folder** (an older setup with `-v /mnt/user/appdata/topcoat-tools:/data`).
The node keeps its identity (no new pairing) when `node.json` and its key move with owner and mode:

```bash
docker stop topcoat-tools
docker volume create topcoat-tools-data
docker run --rm --network none --user 10001:10001 \
  -v /mnt/user/appdata/topcoat-tools:/old:ro -v topcoat-tools-data:/data \
  --entrypoint /bin/sh sloppy-topcoat-node-tools:local -c 'cp -a /old/. /data/ && ls -ln /data'
docker rm topcoat-tools
# then run the node as in step 2 (with -v topcoat-tools-data:/data)
```

Use an image built from this version: it owns `/data` as 10001, and Docker gives a new volume that
owner when it is first mounted at `/data`. `cp -a` keeps the mode (the key stays `0600`); `ls -ln`
shows owner and mode. Once the node is
`connected` again on its page, delete the old folder: it holds the node's private key on a share.

**Later: the restart proxy (#392).** Restarts after a click go through a second proxy with its own
socket volume and its **own group `2103`** (D132 section 1). Only the node container gets
`--group-add 2103`; the read proxy never does, and the node's group `10001` opens only the read
socket. So read access never implies restart access. Nothing to set up until #392 ships.
