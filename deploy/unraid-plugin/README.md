# Topcoat as an Unraid plugin (D163)

One plugin instead of containers: the node runs natively, as an unprivileged user, in a mount namespace that
holds only the folders you name. The container stack in `deploy/unraid/` stays as it is for other hosts.

Status: **UNVERIFIED on real hardware.** Needs Unraid 7.2 or newer.

## Build and install

```bash
deploy/unraid-plugin/build.sh 0.2.44                  # or: build.sh 0.2.44 OUT_DIR path/to/topcoat-node
```

Copy `dist/topcoat.plg` and `dist/topcoat-<version>.txz` into `/boot/config/plugins/topcoat/` on the server, then:

```bash
plugin install /boot/config/plugins/topcoat/topcoat.plg
```

## Set up

1. Data folder: a folder on a pool, for example `/mnt/cache/topcoat` (not under `/mnt/user`). It must already hold
   the node's identity (`node.json`, its key and the hub's CA):
   - from an earlier container: stop it and copy its data volume there
     (`cp -a "$(docker volume inspect topcoat-tools-data --format '{{.Mountpoint}}')/." /mnt/cache/topcoat/`),
   - or pair a new node: `topcoat-node pair --hub URL --code CODE --ca-fingerprint FP --role tools --data-dir /mnt/cache/topcoat`.
2. On the settings page (Utilities, Topcoat) enter the data folder, the folders to read and the folders to change,
   one a line. Only folders like `/mnt/<pool or user>/<share>` or below.
3. "Apply and restart". `rc`: `/usr/local/emhttp/plugins/topcoat/scripts/topcoat.sh start|stop|status`;
   logs in `/var/log/topcoat/`.
4. In the hub, set the node's config to paths inside those folders (`tools.sort_areas`, `tools.scan_roots`,
   `tools.read_roots`) and `tools.docker_host: unix:///run/topcoat/docker/docker.sock`.

Never run the plugin and an old container with the same identity at once.

`media.probe`, `media.history`, `tracks.*` need `ffprobe`, `sqlite3` and MKVToolNix on the server; Unraid does not
ship all of them and the plugin does not bundle them yet, so those capabilities are not offered or fail.

**Rollback:** remove the plugin (Plugins page), start the old container again. The data volume was only read.

## Checks on the first run (one at a time)

1. `topcoat.sh status` shows `node: running`; the node is connected in the hub.
2. `nsenter -t <node pid> -m findmnt` lists under `/mnt` only your folders; the writable ones say `rw`.
3. A file the node creates is changeable over SMB.
4. Stop the array: it stops without "device busy". Start it: the node comes back.
5. Saving the settings page works (the webGui's CSRF check).
