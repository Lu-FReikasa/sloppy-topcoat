# Topcoat on an Unraid host: one service with parts

On an Unraid host Topcoat is **one node** (one identity, one hub session, one row in the GUI) with **parts**:
containers of the same image that each hold one privilege (D132 and its amendment of 2026-12-09, #845).

| Container | What it does | Runs as | Network | Mounts |
|---|---|---|---|---|
| `topcoat-node` | the node: talks to the hub, reads the host, downloads the llama.cpp build and models | `10001`, groups `2100`, `2106` | bridge, outbound only | its data volume, models and runtime volumes, the two sockets `:ro`, `/proc` `:ro`, released folders `:ro` |
| `topcoat-docker-read` | Docker read proxy: list, inspect, logs, one stats snapshot, only the fields the node uses | `2102:2100`, group of `docker.sock` | none, read-only | `docker.sock`, its socket volume |
| `topcoat-model-runner` | runs llama-server for the node (named requests only, no host data) | `2105:2106`, group `10001` | none, read-only | models and runtime volumes `:ro`, its socket volume |
| `topcoat-docker-restart` (optional, #392) | Docker restart proxy: `POST /containers/<name>/restart` for the containers it names, nothing else | `2104:2103`, group of `docker.sock` | none, read-only | `docker.sock`, its socket volume |

Every container runs read-only, without capabilities and with `no-new-privileges`. The restart part is optional and
has its own group `2103`, so read access never opens it (see "The restart part" below). Nobody creates containers
at run time: you install the stack once and update it as a whole. The node never sees `docker.sock`.

Placeholders: hub `https://hub.example.lan:8443`, host `unraid-host`. Status: UNVERIFIED on real hardware until
the maintainer's first run.

## Volumes

| Volume | In | Holds |
|---|---|---|
| `topcoat-tools-data` | node | the node's identity key and config (the volume of the earlier tools container; **kept**, so no new pairing) |
| `topcoat-models` | node `rw`, model runner `ro` | the GGUF files, at `/data/models` in both |
| `topcoat-llama` | node `rw`, model runner `ro` | the pinned llama.cpp build, at `/data/runtime` in both |
| `topcoat-sock-dr`, `topcoat-sock-mr`, `topcoat-sock-rs` | node `ro`, its part `rw` | the parts' sockets (0660 for the part's group) |

None of them belongs on a share or under `/mnt/user` (shares are world-writable and exported): named Docker
volumes only. The models and the runtime must be the same volumes at the same paths in the node and the model
runner: the node names files by their path when it starts a model.

## Build and install

```bash
docker build -f deploy/unraid/Dockerfile -t sloppy-topcoat-unraid:local .                 # on a build machine
docker save sloppy-topcoat-unraid:local | gzip | ssh <host> 'gunzip | docker load'       # to the host
```

On the host, with the Compose Manager plug-in: a new stack named `topcoat`, its compose file is
`deploy/unraid/docker-compose.yml`, its env file a copy of `stack.env.example` with the host's values
(`TOPCOAT_DOCKER_GID` from `stat -c %g /var/run/docker.sock`, the model runner's memory and CPU limits). Check that
the ids `2100`-`2106` are free on the host (`getent group 2100`, ...). Then **Compose Up**. From a shell the same
is:

```bash
docker compose -f docker-compose.yml --env-file stack.env up -d
```

A node that is not paired yet needs `TOPCOAT_HUB_URL`, `TOPCOAT_PAIR_CODE` and `TOPCOAT_CA_FINGERPRINT` for its
first start (as every node); a node with an existing `topcoat-tools-data` ignores them.

**The node's config in the hub** (node page, or `PUT /api/nodes/{id}/config`):

- `roles: ["gpu", "tools"]` (it holds models and reads the host),
- `parts: true`,
- `runner: {"type": "llamaserver", "backend": "cpu", "part": "unix:///run/topcoat-mr/runner.sock"}`,
- `tools.docker_host: "unix:///run/topcoat-dr/docker.sock"`,
- the read roots, media databases and capabilities as before (`deploy/node-tools/README.md`).

The node page then shows a **Parts** box: each part `answers`. A part that does not answer is named there, and the
capabilities that need it are not offered until it runs again.

**Update:** load the new image, then **Compose Up** (or `docker compose ... up -d`): Compose recreates the
containers whose image changed, so every container gets the same version. (Not **Compose Pull**: the image is
loaded by hand, not from a registry, and a pull of it fails.) A part left on an older version shows `wrong_version` on the node page.

## The restart part (#392, optional)

Add it once you know which containers Topcoat may restart. Each restart still needs a click on a card in the hub
that names the one container (or the one compose stack) and runs the guard checks again (D15, D83); the agent can
only propose it.

1. In `stack.env`, `TOPCOAT_RESTART_ALLOW`: the containers, by name, comma-separated (`sonarr,radarr`). No
   patterns: the part refuses `*`, `?`, `[`, `]` and any `topcoat-` name at start and exits (Docker keeps restarting
   it, it never serves), so the node shows it as missing. **Never on the list** (D132 section 6): VMs of any kind (they may run other Topcoat machines,
   the hub included), the media servers, databases (`postgres*`, `redis*`, `mariadb*`, ...), Topcoat's own
   containers, and a remote-access connector (restarting it can cut the only way in). Add a name deliberately.
2. Compose Up with both files (in Compose Manager, the restart file as an override):

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.restart.yml --env-file stack.env up -d
   ```

   This adds `topcoat-docker-restart` and gives the node the group `2103` and the socket volume `:ro`.
3. In the node's config: `tools.docker_write_host: "unix:///run/topcoat-rs/docker.sock"` and
   `tools.restart_containers` with the **same names** (the hub refuses patterns on a node with parts). Allow
   `docker.restart` (and `compose.restart` if whole stacks may be restarted: every running container of the stack
   must then be on both lists) in its capabilities.

The Parts box then shows `docker-restart-proxy` too. To take the part away: Compose Up without the restart file,
remove `docker_write_host` and the list from the config.

## Moving from the two-node layout

The earlier setup on the same host had a tools node (`topcoat-tools`, with `topcoat-docker-read`) and a CPU model
node (`node-cpu`, `deploy/node-cpu`). They become this one node; the tools node's identity stays.

1. **Hub first.** Deploy a hub that knows `inventory.parts` and the configs `parts` and `runner.part`; an older hub
   refuses the node's inventory.
2. Build and load the image (above).
3. Stop and remove the old containers (`topcoat-tools`, `topcoat-docker-read`); **keep** their volumes and keep
   the CPU node running for now.
4. Copy the models of the CPU node into the new models volume, readable for the node's group (the CPU node's data
   volume is `topcoat-node-cpu_node-data` if it was installed with `deploy/node-cpu`'s compose file; `docker volume ls`):

   ```bash
   docker volume create topcoat-models
   docker run --rm --network none --user 0 -v <cpu node data volume>:/old:ro -v topcoat-models:/new \
     --entrypoint /bin/sh sloppy-topcoat-unraid:local \
     -c 'cp -a /old/models/. /new/ && chown -R 10001:10001 /new && chmod -R u=rwX,g=rX,o= /new && ls -ln /new'
   ```

5. Install the stack (above). In the hub: rename the tools node to the host's name (rename on the node page), set
   its config as above, and wait until the node page shows the parts and the models.
6. Move what pointed at the CPU node to this node: the embedding pick and any resident. Check one
   embedding: the same model file gives the same vectors, so nothing needs to be embedded again (compare the
   model's hash on both node pages).
7. Revoke the CPU node in the hub and remove its container. Keep its volume until you delete it on purpose.

**Rollback:** `docker compose ... down`, start the two old containers again; their volumes were not changed
(only read in step 4).

## Live checks (one at a time; the host serves media)

1. The stack comes up; the node is connected; the Parts box shows `docker-read-proxy` and `model-runner` answering.
2. Stop `topcoat-docker-read`: within a heartbeat the node page warns, and `docker.*` and `compose.projects/logs`
   are no longer offered (a Verwaltung chat does not see them). Start it again: they come back.
3. Load the embedding model from the node page; one embedding through the gateway; `docker stats
   topcoat-model-runner` stays under its limit.
4. `system.info`, `files.read` and `media.history` answer as before.
5. With the restart part: restart one listed, unimportant container from its card; a name that is not listed
   is refused by the node, and a direct `POST` on the part's socket for it answers 403.
