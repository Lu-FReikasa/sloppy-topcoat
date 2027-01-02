# Node ↔ hub protocol (version 1)

> **Scope of this file.** The node protocol: transport, pairing, the session, the message table,
> the actions and the capabilities of tool nodes, signed updates, model transfer, versioning and the
> build service. What the **hub** does with it (the agent, memory, the knowledge base, the model gateway,
> messages and the hub's HTTP API for the web) is in [HUB-API.md](HUB-API.md). The JSON Schemas in
> `proto/v1/` are the source of truth for the node messages.

Transport: one WebSocket per node, opened **by the node** to `wss://<hub>/api/node/ws`.
A message is at most 8 MiB in the node-to-hub direction (the hub's limit for every WebSocket; a
larger one closes the socket with `1009`) and at most 4 MiB in the other (the node's read limit).
Messages are JSON objects. The JSON Schemas in `proto/` are the source of truth; this file
explains them. Every message has:

```json
{ "v": 0, "type": "<message type>", "id": "<uuid>", "ts": "<RFC 3339 UTC>", "body": { } }
```

Replies reference the request with `"re": "<id of request>"`.

## Transport security (D11)
The hub serves HTTPS/WSS itself (TLS mode `auto`: certificate from the hub's own CA; mode
`files`: an admin-provided certificate) or sits behind a TLS-terminating reverse proxy (mode
`off`). The node trusts the hub through, in this order:
1. the CA pinned at pairing time (`--ca-fingerprint sha256:<hex>` from the GUI's pair command;
   the node accepts the hub only if a certificate in the presented chain has that SHA-256
   fingerprint and the chain verifies against it, host name included) and stored as
   `hub-ca.pem` in its data dir,
2. a CA file given at pairing time (`--ca-file`), also stored as `hub-ca.pem`,
3. otherwise the operating system's trust store.

The one exception to "nodes connect outbound only" is the single-use socket of a direct model
transfer between two nodes, pinned to an ephemeral certificate per transfer (E2-07, D51, see
"Direct model transfer"). Nodes still never listen without an instruction from the hub.

`http://` hub URLs are refused unless the node was paired with `--insecure-http` (tests and
local development only). `GET /api/tls` returns `{mode, ca_fingerprint, ca_available}`,
`GET /api/tls/ca.pem` the CA certificate (both without authentication).

## Pairing (once per node)
1. Admin clicks "add node" in the GUI → hub creates a one-time pairing code (valid 15 min).
   The response also carries `hub_url` (the configured public URL or null) and
   `ca_fingerprint`, so the GUI can print the complete command.
2. On the machine: `topcoat-node pair --hub https://hub.example.lan:8443 --code ABCD-1234
   --ca-fingerprint sha256:<hex>` (or `install` with the same arguments).
3. Node generates an ed25519 key pair, sends `POST /api/node/pair {code, name, os, arch,
   public_key, role?}`. `role` is `gpu` (default), `tools` (`--role tools`, E2-04) or `dev` (`--role dev`, E6-01): a tool node
   gets a config without a runner and with the read-only capabilities (see "Tool nodes"), a dev node one with
   the workshop capabilities (see "Dev nodes").
4. Hub returns `{node_id}` and stores the public key. The node keeps the private key in its
   data dir (`node.key`, owner-only permissions). The code is burned.

   Errors: `400 invalid_request`, `404 invalid_code`, `410 code_expired` (expired or used),
   `409 name_taken`. Schemas: `proto/v1/pair_request.schema.json`, `pair_response.schema.json`.

## Session
Before every connect the node fetches a single-use nonce: `POST /api/node/challenge
{node_id}` → `{nonce, expires_in}` (valid 60 s; the hub answers the same way for unknown node
ids). It signs `topcoat-node-auth-v1\n<node_id>\n<nonce>` with its key and opens the
WebSocket with `Authorization: Topcoat-Ed25519 <node_id>.<nonce>.<signature>` (signature
base64url without padding). A missing, reused, expired or wrongly signed nonce is refused
during the handshake (HTTP 403). Schemas: `challenge_request`, `challenge_response`.

The first message must be `hello` with the node's own `node_id`. A second connection of the
same node replaces the first one (close code 4409). Other close codes: 4400 protocol error,
4408 no hello in time.

| Direction | type | body (summary) |
|---|---|---|
| node → hub | `hello` | `node_id`, `agent_version`, `protocol_version`, `config_hash` |
| hub → node | `config` | full desired config (roles, model dirs, runner incl. `backend` / `llamacpp_release` / `threads` / `default_context_length` / `model_context_lengths`, watcher rules, capabilities, idle TTL (`idle_ttl_seconds`, `fill_idle_ttl_seconds`), `residents`, `pressure`) + `config_hash` |
| node → hub | `inventory` | hardware (CPU incl. P/E-core counts, RAM, GPUs with VRAM total; iGPUs flagged `integrated` with `shared_total_mb`), runner type + llama.cpp backend/release/threads, downloaded models (with `own`: in the node's own models directory or in a configured `model_dirs` entry), loaded models (pid, port, backend, measured memory) |
| node → hub | `heartbeat` | every 10 s: RAM used, `cpu_util` (all logical processors together in percent since the previous heartbeat, when known; optional, an older node sends none), per-GPU VRAM used (and `shared_used_mb` for iGPUs; `gpu_util` = utilisation of the whole GPU in percent, when known; `foreign_vram_used_mb` / `foreign_gpu_util` = other programs, `foreign_shared_max_mb` = largest shared-memory use of one other program, when known), loaded models, `loading` = models being loaded right now, node state |
| hub → node | `action` | `name` + `args` (see below) |
| node → hub | `action_result` | `re`, `ok`, `result` or `error` |
| node → hub | `event` | state changes: `model_loaded`, `model_unloaded`, `game_detected`, `game_ended`, `download_progress`, `state_changed`, `benchmark_started`, `benchmark_progress`, `benchmark_result`, `benchmark_error`, `benchmark_finished`, `runtime_installed`, `auto_reload_paused`, `model_load_failed`, `model_load_retry`, `paused`, `resumed`, `sleeping`, `reload_ready`, `error` |
| node → hub | `queued_events` | events collected while the hub was unreachable (each keeps its own `id`/`ts`; the hub ignores ids it already stored) |
| hub → node | `error` | `code`, `message`, optional `re`: `upgrade_required`, `invalid_message` |
| hub → node | `proxy_request` | gateway request for a loaded model: `stream_id`, `model`, `method`, `path`, `headers`, `body` (base64) — see "Model gateway" |
| node → hub | `proxy_chunk` | `stream_id`, `seq`, `data` (base64, ≤ 64 KiB); the first chunk carries `status` and `content_type` |
| node → hub | `proxy_end` | `stream_id`, `status`, optional `error` |
| node → hub | `proxy_status` | `stream_id`, `state` (`paused` \| `running`), optional `reasons`: the answer stands still because the node froze its model for local use — see "Yielding to local use" |
| hub → node | `proxy_cancel` | `stream_id`: the client went away, stop forwarding (also ends a dialogue at once) |
| hub → node | `dialogue_open` | `stream_id`, `model?`, `sample_rate`, `options?`: start a live conversation (`voice.dialogue`, #250) — see "Live dialogue" |
| hub → node | `dialogue_audio` | `stream_id`, `seq`, `pcm` (base64 of 16-bit LE mono PCM, ≤ 64 KiB) |
| hub → node | `dialogue_hang_up` | `stream_id`: end once the model heard the audio sent |
| node → hub | `dialogue_frame` | `stream_id`, `seq`, `pcm`, `text?`; the first frame carries `sample_rate` |
| node → hub | `dialogue_end` | `stream_id`, `frames`, optional `error`: nothing follows for the stream |

Watcher rules match an executable name (`process`) or a folder prefix of the executable
path (`path_prefix`, e.g. a Steam library), both case-insensitive. After a match the node
waits `grace_seconds`, then unloads all models; it reports `busy_gaming` until
`cooldown_seconds` (default 60) after the last matching process ended.

Node state: `available` · `busy_gaming` · `degraded` (runner unreachable) · `yielded` (models were
unloaded because other programs need the memory, E1-06) · `paused` (models frozen for the person
using the machine, E2-05 B) · `offline` (hub-side only). Precedence when several apply:
`busy_gaming`, `degraded`, `yielded`, `paused`, `available`.

## Actions (stage 1)
| name | args | effect |
|---|---|---|
| `models.list` | – | refresh model inventory |
| `models.load` | `model`, optional `context_length`, `min_context_length`, `fill` (D135), `n_parallel`, `ttl_seconds` | load a model via the runner |
| `models.unload` | `model` or `all: true` | unload |
| `models.download` | `source` = `{"type": "huggingface", "repo", "file", optional "revision"}`, optional `target_name`, optional `target_kind` (`model` default, `stt`, `tts`; #109; `dialogue`, #250) | start download in the background, progress via `download_progress` events |
| `models.delete` | `model` | delete local files (requires `confirm: true`) |
| `models.cancel_download` | `model`, optional `kind` (`model` default, `stt`, `tts`, `dialogue`) | stop a running `models.download`; the `.part` file stays for a later resume (#424) |
| `capability.invoke` | `capability`, `input`, `url_origin`? (`"person"`, only for a capability whose inventory entry has `url_origin: true`), `release`? (`{id, task}`, only for a capability whose inventory entry has `release: true`) | run one read-only capability of a tool node (E2-04, see "Tool nodes"; `url_origin`: see "Web capabilities"; `release`: see `config.tools.temp_read_roots`) |
| `capability.execute` | `capability`, `input`, `proposal` (uuid), `hash` (SHA-256 hex) | run one **state-changing** capability the user confirmed (E3-01b, see "Proposals and confirmed execution"); the mirror of `capability.invoke` |
| `build.manage` | `capability`, `input` | run one step of the build service (NS-01, D80; see "Build service"): only a capability named `build.*` with `manage: true`; the hub starts it only on a signed-in admin's click on the Releases page; the build service never signs |
| `hub.manage` | `capability`, `input` | run the roll-out of the hub on the production host (NS-01, phase 5): only the capability `hub.update` (`image`, `digest`, optional `dry_run`), which checks that the image on the host has the digest that was built and tested and then runs `deploy/update-hub.sh` (revision check, dump, health check, automatic way back); the hub sends it only on the admin's own click |
| `workshop.manage` | `capability`, `input`, optional `repo` | run one of the person's own steps on a local repository of the dev workshop (D76, see "Local repositories"): only a capability with `manage: true`, which no other action runs |
| `node.benchmark` | `models` (non-empty list of model names), optional `quick` (bool) | start a `llama-bench` run in the background (E1-02, see below) |
| `node.benchmark_cancel` | optional `benchmark_id` | stop the running `node.benchmark`; the results so far stay (#831) |
| `node.update` | optional `version` (`MAJOR.MINOR.PATCH[-pre]`) | fetch the newest (or the named) signed build of the node's channel and stage it for the updater (E2-06, see "Signed updates"); answers `{"started": true, "channel": …}` at once |
| `models.send` | `transfer_id` (uuid), `model`, `token`, `peer_addresses` | open the single-use transfer socket for one model and report `transfer_ready` (E2-07, see "Direct model transfer"); answers `{"started": true}` |
| `models.receive` | `transfer_id`, `model` (target name), `size`, `sha256`, `token`, `cert_sha256`, `endpoints` | pull the model from the source node's socket (E2-07); answers `{"started": true, "model": …}` |
| `models.cancel_transfer` | `transfer_id` (uuid) | stop the running `models.send` or `models.receive` of this transfer (see "Direct model transfer") |

Unknown action names and invalid args are rejected by the node with `error.code = "not_allowed"` / `"invalid_args"`.
An action is only executed if its name is in the node's `config.allowed_actions` (assigned by
the hub). Other error codes: `not_implemented`, `runner_error`, `busy` (node is `busy_gaming`),
`internal`, `capability_failed` (E2-04). Hub-side only (REST): `node_offline`, `timeout`.

### Long-running actions (E1-02)
`models.download` and `node.benchmark` answer immediately and continue in the background, so
the hub's action timeout does not apply to the work itself.

- `models.download` → `result: {"started": true, "model": "<name>"}`. The model name is
  `target_name` or the file name without `.gguf`. Events `download_progress` with `data`
  `{model, status: "running"|"done"|"failed"|"cancelled", downloaded_bytes, total_bytes, bytes_per_second?, error?}`
  (throttled to about one per 2 s while running; `bytes_per_second` is the smoothed speed of a
  running download, left out until it is known). The file is stored in
  `<data dir>/models/<name>.gguf`, resumed from a `.part` file after interruptions and
  verified against the SHA-256 Hugging Face publishes for the file (LFS `oid`); a mismatch
  deletes the partial file and reports `failed`.
- **Stalls (#424).** A connection that brings no byte for 60 s, or less than 256 KiB/s on average
  over 2 minutes, is dropped and the download goes on from the `.part` file with a `Range` request on
  a fresh connection (often another CDN edge). Read errors, HTTP 5xx and 429 take the same path. After
  5 fresh connections (5 s, 10 s, 20 s … apart) it reports `failed` with an error that ends in
  `(resumable)`; the `.part` file stays, and a new `models.download` of the same file goes on from it.
- `models.cancel_download` → args `model`, optional `kind` (the `kind` of the download, `model` by
  default); `result: {"cancelled": true, "model", "kind"}`. The download ends with a
  `download_progress` of status `cancelled` (no `error`); the `.part` file stays, so a later
  `models.download` of the same file resumes. Nothing running under that name and kind is
  `invalid_args`, and the message names the downloads that do run. A second `models.download` of a
  running one stays `busy` and names the cancel. A hub adds the action to every node that has
  `models.download` (migration `dl01`, D14).
- `models.download` with `target_kind` `stt` or `tts` (#109) fetches a **voice model** instead, the
  same way (resumable `.part`, SHA-256, disk check, `busy`, `insufficient_disk`) into
  `<data dir>/voice-models/<kind>/` (see "Voice capabilities"): `stt` takes a whisper ggml `.bin`
  (`ggerganov/whisper.cpp`, `ggml-base.bin`), `tts` a Piper voice's `.onnx`, and its `<file>.json`
  comes along. The name is `target_name` or the file name without `.bin` / `.onnx`; a name that
  exists in that folder is refused with `invalid_args`. A voice from `rhasspy/piper-voices` without a
  `revision` is fetched at the pinned `a60bfb135881`; the voice config comes first and is refused
  (`failed`, before the `.onnx` is fetched) if a phoneme of its `phoneme_id_map` is more than one code
  point, which the pinned piper binary aborts on. The config is not an LFS file: it is verified
  against its git blob id (SHA-1 of `blob <size>\0` + content), which is allowed only for that file and
  up to 1 MiB. The result and every `download_progress` carry `kind`; after `done` the node sends its
  inventory (the voice capabilities list their models). A node without the feature answers
  `invalid_args` (unknown `target_kind`), one that cannot download voice models `not_implemented`.
- `models.delete` → args `model`, `confirm: true`; deletes only files inside the node's own
  `models/` directory (never files in the configured `model_dirs`). Loaded models are
  unloaded first.
- `node.benchmark` → `result: {"started": true, "benchmark_id": "<uuid>"}`. Refused with
  `busy` while the node is `busy_gaming` or another benchmark runs. Events:
  `benchmark_started {benchmark_id, models, quick}`, one `benchmark_progress {benchmark_id, model,
  backend, threads?, run, runs}` as each `llama-bench` run starts (`run` of `runs`, counted over all
  models of the benchmark, 1-based; #831), one `benchmark_result {benchmark_id,
  model, backend, threads, n_gpu_layers, pp_tps, tg_tps}` per measurement (pp512 / tg128),
  `benchmark_error {benchmark_id, model, backend, threads, n_gpu_layers?, error}` for a run that
  failed (E2-05: the benchmark goes on with the other runs), and
  `benchmark_finished {benchmark_id, ok, error?, failed_runs?, recommended_threads?}`. If a game starts
  the benchmark is aborted (`ok: false, error: "aborted: game detected"`).
  A node ends what hangs: one `llama-bench` run that takes more than 10 minutes counts as failed
  (`benchmark_error`, "timed out after 10m0s") and the benchmark goes on; a whole benchmark that takes
  more than 2 hours ends with `ok: false, error: "timeout: ..."`, its results so far are kept. A node that
  is restarted during a benchmark never sends `benchmark_finished`; the web treats a `benchmark_started`
  older than 2.5 hours without an end as lost and allows a new start.
- `node.benchmark_cancel` → optional args `benchmark_id`; `result: {"cancelled": true, "benchmark_id"}`.
  The benchmark ends like an aborted one: `benchmark_finished` with `ok: false, error: "cancelled: …"`,
  and the results measured so far stay. Nothing running is `invalid_args`, and so is a
  `benchmark_id` that is not the running one (a late click never stops a newer benchmark). A hub
  adds the action to every node that has `node.benchmark` (migration `bc01`, D14); the hub sends it
  only on an admin's click (#831). An older hub answers a `benchmark_progress` with `invalid_message`
  and drops it, which is harmless; update the hub first all the same.
  The hub stores every `benchmark_result` in `node_benchmarks` and, when
  `recommended_threads` is present, sets `config.runner.threads` and sends the new config.

Thread sweep (CPU work): candidates are *P-cores only*, *P-cores + half the E-cores*,
*all physical cores* and *all logical threads* (duplicates removed; non-hybrid CPUs give
physical cores vs. all threads). The candidate with the highest `tg_tps` on the CPU
backend becomes `recommended_threads`. A `quick` run uses one repetition and only the
first and last candidate. On nodes whose GPU is integrated, every model is measured on the
GPU backend **and** on the CPU (`--device none`), so the two can be compared.

**GPU runs let llama.cpp fit the model (E2-05).** A GPU run is `llama-bench -fitt 1024` without
`-ngl`, so a model larger than the (shared) device memory is offloaded partially instead of
failing; `n_gpu_layers` in `benchmark_result` is what llama-bench reports (absent = unknown).
A run that fails (Vulkan `ErrorOutOfDeviceMemory` …) emits `benchmark_error` and the next run
still happens; `benchmark_finished` has `ok: false` only if **every** run failed (or the
benchmark was aborted) and `failed_runs` counts the failures otherwise. Models with a
`model_backends` entry are measured with their own backend and layer count.

### llama.cpp runtime (E1-02)
`config.runner.backend` (`auto` | `cuda` | `vulkan` | `cpu`) selects the build; `auto` maps
NVIDIA → `cuda`, AMD/Intel → `vulkan`, no GPU → `cpu`; discrete NVIDIA and AMD cards in one
machine → `vulkan`, the only build that uses both. `config.runner.llamacpp_release`
pins the release; the node only installs releases listed with SHA-256 values in its
built-in pin list (`node/internal/llamacpp/releases.json`), so upgrading llama.cpp means a
new node version plus a hub config change. While the build downloads, the runner reports
`available: false` with a progress `detail`; once installed the node emits
`runtime_installed {release, backend}`.

### Backend per model, partial offload and resource guards (E2-05, ARCHITECTURE D27)
- `config.runner.model_backends`: `{<model>: {backend?: cuda|vulkan|cpu, gpu_layers?: 0..1000}}`.
  A model without an entry uses the node's backend; an entry with another `backend` uses that
  build of the pinned llama.cpp release (installed next to the default one, in the background
  after the config arrived — a load before that fails with the install status). Processes of
  different backends run side by side. `gpu_layers` fixes the number of layers on the GPU
  (`-ngl`, 0 = none); without it llama.cpp fits as many layers as the device memory holds
  (`--fit on`, which the pinned b11223 has by default and reports in its log). Changing this map
  or `memory_guard` restarts the runner (its models are unloaded and reloaded by residents).
  An empty map (`{}`) is valid and means "no overrides" (removing the last entry in the GUI
  leaves one behind); the same holds for `model_context_lengths`.
- `config.runner.fit_margin_mb` (0..65536, #673): the device memory a load leaves free when
  llama.cpp fits the layers to the GPU, passed as `--fit-target`; the "at least" context choice and
  the benchmark's fit runs use the same value, and so does the hub's fit estimate (`model_fit.py`).
  0 or absent = automatic: llama.cpp's 1024 MB on a discrete GPU, the larger iGPU margin on an
  iGPU (the hub's estimate then counts 300 MB). A node that runs only Topcoat can take a small
  value, a desktop PC a larger one. Changing it restarts the runner, like `memory_guard`.
- **Integrated GPU: the whole model or the CPU (E2-05 B).** An iGPU reports its shared *system*
  memory as free device memory, and llama.cpp's host/pinned buffers come out of the same budget as
  the offloaded layers, so a partial offload never worked on the real laptop (49/49 layers, and
  also the half-layer retry, died of an allocation failure after ~30 s each). For a machine whose
  only GPU is integrated the node therefore plans **no** partial offload: if weights + KV cache
  + the memory-guard reserve fit into `shared memory − margin − what loaded models already hold on
  the iGPU` (margin = `max(4096, ¼ of the shared memory)` MB) the model loads with `-ngl all --fit off`, otherwise it goes
  straight to the CPU (`--device none`; the CPU build is used when it is installed, and the model
  reports backend `cpu`). One attempt, no failed ones in between. `gpu_layers` in
  `model_backends` still wins. A **discrete** GPU keeps llama.cpp's own fit with its default target.
  The benchmark still measures an iGPU with `llama-bench -fitt <margin>` (a partial offload where
  it works, a `benchmark_error` where not).
- `model_backends.<model>.no_host` (bool, additive): passes `--no-host` ("bypass host buffer
  allowing extra buffers to be used", present in the pinned b11223) to that model's server.
  **UNVERIFIED on real hardware:** whether it lets a partial offload work on an iGPU without pinned
  memory — an experiment for `node-laptop`, off by default.
- `model_backends.<model>.n_cpu_moe` (integer, additive): passes `--n-cpu-moe N` (the expert weights
  of the first N layers of a Mixture-of-Experts model stay in the system RAM, present in the pinned
  b11223) to that model's server, together with `-ngl all --fit off` unless `gpu_layers` is set. One
  explicit attempt, no staged retry. The GUI benchmark measures that model with `llama-bench
  -ncmoe N`. **UNVERIFIED on real hardware:** for a discrete GPU such as `node-amd`; on an iGPU it
  gains nothing (shared memory). Off by default.
- `model_backends.<model>.cpu_tensors` (list of up to 8 tensor-name patterns, additive): passes
  `--override-tensor <pattern>=CPU` per pattern to that model's server and one `-ot` list to its
  benchmark; matching weights stay in the system RAM. For the Engram table of Qwen4
  (`per_layer_token_embd`), which does not fit a consumer GPU. A pattern is a llama.cpp regex of
  letters, digits and `. _ * | ( ) [ ] + ? \ -`.
- `model_backends.<model>.lazy_mode` (bool, additive): passes `--lazy-mode on` (llama.cpp b13132 and
  newer): weights kept in RAM are read from the file on first use, not at load.
- `model_backends.<model>.moe_cache_mib` (integer 0..65536, additive): passes `--moe-cache-mib N`
  (b13132 and newer): the most used experts of a model whose experts sit in RAM are cached on the
  GPU. In the Qwen4 hand test with CUDA 4000 MiB on an 8 GB card gave +40 % generation speed;
  Vulkan refuses a cache buffer above 2 GiB. It is an upper bound: from the second load of a model
  on, the node passes only what the card has left beside it, less a reserve of 512 MB. A cache that
  would shrink below 512 MiB is left out; a smaller configured one that fits is passed as it is.
  The node keeps what a model needs on the card in `<data dir>/memfit-device.json`, per model and
  settings that change it (backend, layers or the fit margin, experts, KV cache type, tensors in
  RAM), so a restart does not forget it and the first load with changed settings counts as a first
  load.
- `models.download` accepts the first part of a split GGUF (`…-00001-of-0000N.gguf`): the node
  fetches every part, last part first, verifies each against its SHA-256 and stores them as
  `<name>-0000i-of-0000N.gguf`; the model appears once part 1 is there. A model transfer between
  nodes (`models.send`) still refuses a split model.
- `model_backends.<model>.kv_cache_type` (`f16` | `q8_0` | `q4_0`, additive): passes
  `--cache-type-k T --cache-type-v T` to that model's server, on every load attempt. `q8_0` stores
  the KV cache in about half the memory of `f16` (34 bytes per 32 values against 64), `q4_0` in
  about a quarter (18); the node's memory estimate, its fill sizing and the RAM guard count the
  cache at that size. The hub's fit estimate still counts `f16` (too high, never too low). Absent =
  llama.cpp's default (`f16`). A quantized V cache needs flash attention, which the pinned b11223
  turns on by itself (`-fa auto`) where the backend has it. A node from before this key ignores it
  (its config reader skips unknown keys) and keeps loading with `f16`: update the node first.
  **UNVERIFIED on real hardware.**
- **Staged retry (discrete GPU).** If a load dies of an allocation failure (`failed to allocate`,
  `out of memory`, `ErrorOutOfDeviceMemory` …) the node tries again with fewer resources: fit →
  half of the layers → CPU only (`--device none`; the model then reports backend `cpu`). An
  integrated GPU has one GPU attempt at most, then the CPU. Every retry is an event
  `model_load_retry {model, attempt, plan, error}`. A configured `gpu_layers` is never retried with
  another value; a failure that is not about memory is not retried.
- **Every attempt is guarded.** The memory guard runs again before *each* attempt with the plan's
  real footprint (a CPU fallback needs the whole model in RAM); an attempt that would not fit ends
  the load with `insufficient_memory` instead of starting. Before the next attempt the node waits
  until the failed server's process is gone and its memory is free again (bounded); a failed server
  that cannot be stopped blocks the retry rather than piling a second model on top of it.

### Loads run as jobs (E2-05 A fixes)
A load of a big model takes 30 s to several minutes, longer than a hub request should wait.
- `models.load` starts a **load job** on the node; further requests for the same model (an
  action plus a chat request) join it — one process, one `model_loaded` event. A model that is
  loaded already answers at once and reports nothing.
- The job outlives the action and the hub session. Its outcome is always an event:
  `model_loaded {model, vram_used_mb?}` or `model_load_failed {model, code, message}` (the
  message carries the llama.cpp reason). While the hub is unreachable the event is queued like
  any other.
- A load the memory guard refuses (`code: insufficient_memory`) is a **state**, not a stream
  (#488): its `model_load_failed` carries `need_mb` (the estimate in system RAM), `free_mb` and
  `reserve_mb` (what must stay free), plus `reason` when it was the node's own resident reload.
  The node sends it once per verdict: again only when `need_mb` or `reserve_mb` changes, after the
  model was loaded in between, or after 6 hours of the same verdict (so it stays among the recent
  events). Every other refusal is logged on the node only. The action result still carries the
  error each time. On the CPU backend the estimate adds what the weight buffers of the model's
  last CPU load may hold beyond the GGUF's size: the `AMX` and KleidiAI buffers the llama-server
  log reported, whose layout can be larger than the file. `CPU_REPACK` allocates the tensors'
  size in the file and adds nothing (#795); the node keeps the figure per model in
  `<data dir>/memfit-host-extra.json`.
- `models.unload` (one model or `all`) **cancels** a load of that model in progress: the
  half-started `llama-server` is **killed** (not asked politely — a load stuck in the allocation
  used to run on for ~90 s and then be unloaded), the waiting action gets the error code
  `canceled`, and nothing loads afterwards. The node emits the event
  `model_load_cancelled {model, reason, after_seconds}` (`reason`: `unload`, `unload_all`,
  `pause_timeout`) instead of `model_load_failed`; the process is gone before the
  next load may start.
- Hub side: `POST /api/nodes/{id}/actions` waits for `models.load` as long as the gateway does
  (`gateway_load_timeout_seconds`, 600 s), other actions 30 s. If the hub gave up anyway (504 or
  the session dropped) and the node's `action_result` arrives later, the hub stores it as an event
  `action_late_result {name, ok, error?}` (the hub remembers the last 64 timed-out actions per
  session).

### Local llama-server hardening (E2-05 A fixes)
Every `llama-server` start gets its own random 256-bit API key, handed over through a file only
the node's account can read (`<data>/run/llama-server-<port>.key`, removed right after the
start; never on the command line, which every local user can read) with `--api-key-file`. The
node adds it as a bearer token to the requests it forwards (`models.proxy`); a bearer token sent
by the hub is dropped. `/health` stays public (the node polls it). CORS is limited to
`localhost` origins without credentials (`--cors-origins localhost --no-cors-credentials`), so a
web page in the user's browser cannot talk to the model server. The servers still bind to
`127.0.0.1` only. Verified with the pinned b11223 (401 without the key, no
`Access-Control-Allow-Origin` for a foreign origin). Nodes get this with the update: their
servers restart with the runner.
- **Memory guard** (`config.runner.memory_guard {mode: refuse|warn|off, reserve_mb}`, default
  `refuse` / a reserve of the larger of 4096 MB and 12 % of the RAM — `reserve_mb: 0` or absent
  means that automatic value; 1 GB was too little on a 32 GB laptop that had a 7B on the iGPU
  plus a 30B on the CPU loaded and 1.6 GB free): before a load the node estimates weights (file size) + KV cache (exact, from
  the GGUF header: layers × KV heads × head sizes × context × 2 bytes, matching the llama.cpp
  log; **sliding-window attention** (Gemma 3/4) counts only the window — `attention.sliding_window`
  (+ one micro-batch of 512, per slot) — for the layers the file marks as sliding
  (`attention.sliding_window_pattern`: an integer n = every n-th layer is a full-attention layer,
  or one flag per layer, true = sliding), with the sliding layers' own `key_length_swa`/
  `value_length_swa`, KV heads given per layer, and layers that share another layer's cache
  (`attention.shared_kv_layers`) counting none; a window without a pattern counts as full attention) + overhead (300 MB + 2 % of the weights) and compares it with the free RAM. On the CPU
  backend and on an iGPU everything counts as system memory; with a discrete GPU only what does
  not fit into its free VRAM (plus 512 MB of host buffers). Too little: `models.load` fails with
  `insufficient_memory` (mode `warn`: the load happens and an `error` event with the same code
  is emitted). Resident reloads that fail this way wait like any failed load.
- **RAM pressure default:** `pressure.ram.enabled` left out is *on* for a node without a dedicated
  GPU (models in system memory: CPU backend, iGPU) and *off* with one; an explicit value wins.
  The hub's default config leaves it out; nodes configured before E2-05 keep their explicit
  `false` (set it in the GUI to change it).
- **Disk space:** the inventory's `hardware.disk_total_mb` / `disk_free_mb` describe the drive
  that holds the model directory (refreshed with every inventory, i.e. after downloads and
  deletes). `models.download` is refused with `insufficient_disk` when the file (size from the
  Hugging Face metadata, minus a resumable `.part`) plus 1 GiB does not fit; a check that cannot
  be made (Hugging Face unreachable) does not block.
- New error codes `insufficient_memory`, `insufficient_disk`, `canceled`; new event kinds `benchmark_error`, `model_load_failed`, `model_load_retry`, `model_load_cancelled` (E2-05 B).

### Context length of loads (E2-01 fixes)
A load that names no context (`models.load` without `context_length`, a gateway load, a
resident reload) uses, in this order: the `residents[].context_length` of the model, else
`config.runner.model_context_lengths[<model>]`, else `config.runner.default_context_length`,
else the node's built-in 8192. An explicit `context_length` argument always wins. The value is
the context of **one slot** (one request: prompt plus answer); the node reports it in the
heartbeat (`loaded[].context_length`, with `loaded[].n_parallel`) and the hub budgets chat
prompts against it. All three keys are additive in v1 (256 … 1048576).

### Context sized by the node (`min_context_length`, consolidation step 2; `fill`, D135)
`models.load` takes one more optional argument, `min_context_length`: "at least this much context
per slot". It is the hub's way to say what a use needs (an agent run 16384, a research run 24576, a
chat answer less) without knowing the machine. Without `context_length` the node loads with the
floor: the larger of `min_context_length` and what the node's own configuration would have used
(`residents[].context_length`, `model_context_lengths`, `default_context_length`). An everyday load
does not grow, whatever the config says: a smaller context is faster (D79).

**Fill loads (`fill: true`, D135).** Heavy work (research, Development and the person's own tasks,
block programs, reports, the sub-tasks of a large task) adds `fill: true` next to
`min_context_length` (`fill` without `min_context_length` is `invalid_args`). The node then grows the
context beyond the floor, picking the largest value from a fixed ladder (4096, 6144, 8192, 12288,
16384, 24576, 32768, 49152, 65536 …) that is

- at most what the model was trained for (GGUF `context_length`; 32768 when the file does not say)
  and at most `config.runner.max_context_length` where that is set (an upper bound, no longer the
  switch that turns growth on); changing it restarts the runner, like `memory_guard`,
- on a discrete GPU that holds the model at the floor, small enough that the whole model with its KV
  cache stays on the device ("fill the card", not the RAM), with the larger of llama.cpp's fit margin
  and, when `config.pressure` is enabled, `pressure.unload_below_free_mb + pressure.margin_mb` left
  free: a load the person's work asked for does not by itself push the card into the pressure guard;
  a model that spills into system memory at the floor already may grow as far as the free RAM minus
  the reserve holds the spill-over (D79),
- on the CPU and on an integrated GPU, small enough for the free memory minus the reserve (the same
  estimate as the memory guard, which keeps its own mode).

A fill load runs **one slot** (`-np 1`) unless the action names `n_parallel`: all its context goes to
one request. If the reserve leaves no room above the floor, the floor is used, and the node says so:
the loaded model carries `fill: true` and `context_reason` (why this context: "the cap (config or
the model's trained length)", "the largest context that keeps the whole model on the device", "not
even the floor fits the free memory", …) in the action result and in the heartbeat's `loaded[]`.
llama-server cannot resize a context or its slots while it runs, so switching between an everyday
and a fill load is a reload; the hub decides it (below). A node from before D135 answers `fill` with
`invalid_args` ("unknown args: [fill]"); the hub then asks by the floor alone and remembers the node.

If not even the floor fits, the floor is used and the memory guard answers as it always did
(`insufficient_memory`). An explicit `context_length` wins over `min_context_length` and `fill`. The
context the node settled on is reported as before (`loaded[].context_length`); a model that is
already loaded is not reloaded by `models.load` (the hub unloads it first when it needs a larger
context or a fill load and the node is idle). A node that does not know `min_context_length` answers
`invalid_args`; the hub then falls back to `context_length`. Additive in v1:
`models.load.min_context_length`, `config.runner.max_context_length`; `models.load.fill`,
`loaded[].fill`, `loaded[].context_reason`, `config.fill_idle_ttl_seconds` (D135).

**The hub's side (D135).** An agent run decides once at its start whether it is heavy
(`context_fill.py`: origins `tasks`, `block`, `report`, `child`, `batch`; applications `research`,
`dev`; never a second look, memory care or the `admin` application) and what its floor is (its
limits' `min_context`: a research run's 24576, else `TOPCOAT_AGENT_MIN_CONTEXT`). Its own model
calls then load with that floor and, when heavy, `fill: true`; requests inside the run that name no
floor (an embedding) and the hub's chores keep their everyday loads. A chat answer, voice and the
hub's chores never ask for `fill`. When heavy work finds its model loaded as an everyday load
(`loaded[].fill` absent), the gateway reloads it as a fill load, but never under a running request:
it waits up to `TOPCOAT_GATEWAY_FILL_WAIT_SECONDS` (120) for the node to answer nobody else, then
runs on the everyday load as it is. A fill load stays until its idle TTL or the pressure guard
unloads it; the next chat loads small again. **A fill load's idle TTL is shorter**:
`config.fill_idle_ttl_seconds` (absent = 300 s; 0 = none of its own) applies to every loaded model
with `fill: true` when it is shorter than the everyday limit (`idle_ttl_seconds` or the load's
`ttl_seconds`), also when `idle_ttl_seconds` is 0. Residents with `auto_reload` stay exempt. A node from
before this field ignores it (fill loads keep the everyday TTL), so the hub may send it to every node. `TOPCOAT_CONTEXT_FILL=false` turns fill loads off.

### Slots of a model (`n_parallel`, first hardware tests of E3-01a)
llama-server started without `-np` runs 4 slots (auto) in **one shared window** of `-c` tokens
(verified with b11223: `n_slots = 4`, `kv_unified = true`): two long generations and an idle
slot's cached prompt used up the window, and a chat on the same model died with "Context size has
been exceeded". So the node always passes `-np N` (verified: with an explicit `-np` the slots do
not share, `-c 1024 -np 2` gives `n_ctx_seq = 512`) and starts the server with
`-c <context_length> × N`: **the configured context is what one request gets**, the window (and
the KV memory, which the RAM check accounts for) is N times that. `N` comes from, in this order:
`models.load` argument `n_parallel`, `config.runner.model_n_parallel[<model>]`,
`config.runner.n_parallel`, else **1** (1–16). 1–2 suit background and agent use: requests to a
busy model wait in the server's queue instead of eating each other's context. The hub keeps
**one agent generation per model** at a time on top of that. `loaded[].n_parallel` is absent for
nodes that predate this (read as 1, but such a node still runs auto slots).

### `--jinja` and native tool calls (E3-01c)
`config.runner.jinja` (default true) and `config.runner.model_jinja[<model>]` decide whether the
node starts llama-server with `--jinja` or `--no-jinja` (the model's own chat template engine,
the prerequisite of the OpenAI-compatible `tools` / `tool_calls`; b11223 has it on by default, the
node passes it explicitly). llama-server's own agent tools (`--tools`, `--agent`, `--mcp-…`: shell
and files) are never enabled. Both keys are additive in v1.

### Vision models and their projector (D125)
A model that can see is two GGUF files: the language model and its projector (architecture
`clip`, by convention `mmproj` in the name). The node never lists a projector as a model; it
loads a model together with its projector (`llama-server --mmproj <file>`) and reports the file
name as `models[].projector` in the inventory. The projector is looked for in the model's own
directory only: `config.runner.projectors[<model>]` (a file name, or `"none"`) wins; else by name
(`mmproj-<model>.gguf`, `<model>.mmproj.gguf`, `<model>-mmproj*.gguf`); else the only projector of
a subfolder below a models directory (a downloaded repository; with several, F16 before BF16
before Q8_0, then by name), never a lone projector in the top of a models directory. The hub's
model facts count a model with a projector as `vision`. Both keys are additive in v1.

### Image runner (D126)
`config.images {enabled, backend?: auto|vulkan|cuda|cpu, model_dirs?}` switches on the node's second
runner: stable-diffusion.cpp's `sd-server`, a pinned official release (`node/internal/sdcpp/releases.json`,
SHA-256 = GitHub's asset digests) installed below `<data dir>/runtime-sd` when the first image
model loads. Image models are `.gguf` and `.safetensors` files in `<data dir>/image-models` and
`model_dirs` (pickle-based `.ckpt`/`.pt` are not offered: loading one can run code). One image model
runs at a time, started with `--listen-ip 127.0.0.1` on a free port. `sd-server` has **no API key**
(none in the pinned release nor in master of 2026-11-25), so it is protected only by loopback and the
random port. There is no official Linux CUDA build: Linux NVIDIA uses Vulkan; the Linux builds need
glibc 2.43 (Ubuntu 26.04). The inventory reports `images {release, backend, installed, models[],
loaded[]}`. The actions `image.generate` / `image.edit` follow with milestone P6. Additive in v1.

### Voice capabilities (D127)
`config.tools.voice {enabled, backend?: auto|cpu}` adds two read-only capabilities (invoked like every
capability, assigned per node): `voice.transcribe {audio_base64 (WAV, at most 2.5 MB), model?, words? (names
and terms that may come up, separated by commas, at most 600 characters, no control characters: whisper's prompt),
language?: auto|<iso>}` → `{text, language}` (the hub fills `words` with Topcoat's terms and the names of the connected machines
the person may use, only for a node whose input schema has the field: an older node refuses it) and `voice.speak {text (at most 600 characters), voice?}` →
`{audio_base64, format: "wav"}` (a WAV of at most 2.8 MB, so an answer of up to about 3.7 MB: voice.speak
has its own output limit, every other capability keeps the default of 256 KiB + 4 KiB, and no capability
sends more than 4 MiB). They run the pinned official builds of whisper.cpp (`b5454`; Linux CPU,
Windows CPU or CUDA 12; no Vulkan build) and Piper (`2023.11.14-2`, the last standalone binary) as **one
short process per request**: no server, no port; audio and whisper's arguments (`words` among
them) are written to a temporary directory and removed after the request (what a killed node left there goes with
the next `voice.transcribe`). The builds (up to about 685 MB) are installed in the background when `voice` is switched on;
the capabilities themselves never download and answer "not installed yet" until the build is there. Models: `<data dir>/voice-models/stt/*.bin` (whisper ggml) and `tts/*.onnx` with
their `*.onnx.json`, placed by hand or downloaded with `models.download` and `target_kind` `stt` /
`tts` (#109, see "Long-running actions"). Piper voices must come from a `rhasspy/piper-voices` revision
written for that binary (before 2026-11-17, e.g. `a60bfb135881`): newer voice configs use phonemes it
cannot read.

**Extra voices** (additive). `config.tools.voice.extra_voices: ["pokka", "tinyvoca"]` installs speech engines next to
Piper; `voice.speak` then takes their voices as well (`pokka-de`, `pokka-en-gb-f`, ..., `tinyvoca-f01`,
`tinyvoca-f01-fast` (the same voice 15 % faster), `tinyvoca-f02`, `tinyvoca-m10`) and the inventory lists them once they
are installed. Piper's first voice stays the node's default. The engines exist only as Python packages, so the node
sets up a private environment for each below `<data dir>/runtime-voice/extra`: a pinned uv build, its own Python, wheels
only, from a lock file with hashes that is compiled into the node; the model files come from one pinned Hugging Face
commit and are checked by SHA-256 (`<data dir>/voice-models/extra`). The hosts are `github.com`, `pypi.org`,
`files.pythonhosted.org`, `download.pytorch.org` and `huggingface.co`; nothing but the download requests goes out, and
the running engine is offline. An engine runs as **one resident process** that speaks JSON lines on stdin and stdout (**no
socket, no port**), starts with the first text and stops after 10 minutes without one. Pokka
often says a short sentence several times; the worker keeps the first whole saying (it is cut at the long pause after it). The model of `tinyvoca` is
*Kartoffel-TinyVoca-Small* by Sebastian Bodza (CC-BY-4.0), that of `pokka` is `bgub/pokka` (Apache-2.0).

### Live dialogue (D127, #250)
`config.tools.voice.dialogue {enabled, device?: auto|gpu|cpu|<device name>}` (with `tools.voice.enabled`) adds the
capability `voice.dialogue`, assigned per node like every capability. It is **not invoked**: a conversation with a
full-duplex speech model (Haru-4B) runs as a stream of its own messages. The hub sends `dialogue_open`; the node
checks that `voice.dialogue` is assigned, that it is not paused, gaming or yielded, and the options (`voice` — a
recording of the node, `language`, `name`, `other_name`, `gender` female|male, `persona`, `situation`,
`relationship` (≤ 2000 characters each), `backchannel` low|mid|high, `speak_first`, `max_seconds` ≤ 1800; any other
key is refused). It starts **one `speech worker` process** of the pinned speech.cpp build (`v0.11.2`: Linux CPU and
Vulkan, Windows Vulkan; installed below `<data dir>/runtime-voice/speech` when dialogue is switched on) that speaks
JSON Lines on stdin and stdout — **no socket, no port**. The model's first frame comes before any audio (after
about 3 s of loading); audio sent before it is dropped, so the hub starts sending after the first `dialogue_frame`.
Then each `dialogue_audio` goes to the model as it arrives, and each frame of the model (133 ms, 24 kHz for Haru)
comes back as `dialogue_frame` with the text it began to say. `dialogue_hang_up` ends the conversation after the
audio sent, `proxy_cancel` at once, and a closed session cancels it. One conversation runs at a time per node
(`busy` otherwise). Errors in `dialogue_end`: `not_allowed` (not assigned), `not_implemented` (not offered or the
build not installed yet), `invalid_args` (options, unknown model or voice), `busy`, `canceled`, `runner_error` (the
worker's own error, e.g. `out_of_range` of `max_seconds`). Models: `<data dir>/voice-models/dialogue/*.gguf`, placed
by hand or downloaded with `models.download` and `target_kind` `dialogue`; voices: reference recordings
`voice-models/dialogue-voices/<name>.wav` (3 s to 3 min). Audio is not stored.

**One voice per conversation** (D127 *One conversation* V1, #438; additive, no new message). Where the hub has
assigned `voice.speak` to the same node, the dialogue speaks in a Piper voice of that node: the `voice` asked for, or
the node's first Piper voice (the default of `voice.speak`) when none is asked for. A Piper voice without a reference
recording gets one on first use: the node reads a fixed text compiled into its binary (one per language; German or
English) with Piper, cuts the silence at both ends (at least 3 s of sound must stay) and writes it to
`dialogue-voices/<name>.wav` (a temporary file, then renamed). A recording placed there by hand is kept. Without
`voice.speak` assigned nothing changes: a voice the node has no recording for is `invalid_args`, none means the
model's own voice. The hub speaks the agent's answers in a dialogue with `voice.speak` on the dialogue's own node
when that node offers it to the person, so both come from the same Piper voice. How close the model's clone of a
Piper recording sounds is UNVERIFIED on real hardware.

**Warm worker and the graphics card** (D127 speed plan; additive). The `speech worker` is no longer one process per
conversation: after a conversation ends it stays loaded for `config.tools.voice.dialogue.warm_ttl_seconds` (0..3600,
default 300; 0 = stop it at once, as before) and the next `dialogue_open` with the same model starts at once. A
voice the warm worker does not know yet is added at runtime (the worker's `add_voice`); another model restarts it.
The hub can ask for the load ahead of a conversation with **`dialogue_warm`** `{model?, voice?, language?}` (hub to
node, no answer; the Voice page opened): the node loads the worker with that voice unless `voice.dialogue` is not
offered, the node is paused, gaming or yielded, or its GPU is missing; a warm worker just gets its time renewed.
States, in the inventory: `off`, `loading`, `warm`, `talking`. While a worker on the GPU (Vulkan, a device other than
`cpu`) is in any state but `off`, the **card belongs to the voice**: before it starts, the node unloads its GPU
llama loads (event `model_unloaded` with `reason: "voice"`; CPU loads stay), takes no reload of a resident, and the
residents it gave up come back without flap history once the worker stops (giving the card to the voice does not
put the node in the `yielded` state, which would refuse its dialogues and model requests). A new tools config stops
the warm worker at once. The hub sends no work that needs a load
to such a node (a model already loaded there still answers), and while any live dialogue runs it reloads no model
for a fill (D135). New error in `dialogue_end`: **`gpu_missing`**, when the worker would run on the GPU but the node
sees no GPU right now (typically a driver update without a reboot): a conversation on the CPU is far too slow, so it
is refused instead. The warm worker is UNVERIFIED on real hardware.

**Inventory: voice and GPU problems** (additive). `hardware.gpu_problem {code, message}` says why the GPU list may
be wrong: `detection_failed` (the GPU query failed, e.g. an NVML driver/library mismatch) or `no_gpu_for_backend`
(the runner is built for CUDA or Vulkan but no GPU is seen, so models run on the CPU). Optional `voice`:
`transcribe {engine?, backend?, installed, models}`, `speak {installed, voices}` and `dialogue {installed, backend?,
device?, models, voices, warm_ttl_seconds, state, model?, voice?, since?, warm_until?}` — what is installed and what
runs now. The node sends a fresh inventory whenever the dialogue's state changes. The hub's node view
(`GET /api/nodes/{id}`) carries both as `gpu_problem` and `voice`; the Machines page shows them.

**Inventory: parts** (additive, #845, D132 amendment). Optional `parts`: the containers of the node's stack that do one
privileged job each, `{name, kind, state, version?, detail?}` with `kind` `docker-read-proxy`,
`docker-restart-proxy` or `model-runner` and `state` `ok`, `missing` (the socket does not exist), `denied` (the node
may not open it), `wrong_version` (a half-updated stack) or `error` (it answered, but not as a part should). The
node finds its parts through the sockets its config names and asks each once per heartbeat window and on a config
change; a capability whose part does not answer is `not_offered` naming the part. Absent on nodes without parts.
The node view (`GET /api/nodes/{id}`) carries them as `parts` (`[]` when none); the node page shows a Parts box.

**Config `parts`** (boolean, #845). On, the sockets of `tools.docker_host` (the read proxy) and
`tools.docker_write_host` (the restart proxy) are parts of the node's stack. The node asks each with
`GET /_topcoat/part` (no query, no body; the answer is `{"kind", "version"}`, never passed to Docker) once per
heartbeat interval and, before the first check, with the inventory. A part whose state changes makes the node send a fresh inventory; while a part
does not answer, the capabilities that need it (`docker.ps/inspect/logs/stats`, `compose.projects/logs` need the read
proxy, `docker.restart` and `compose.restart` the restart proxy) are left out of the inventory and a call to one of
them is refused with `not_allowed` naming the part. A part of another version (`wrong_version`, also a proxy from
before #845 that refuses the status path) still answers: its capabilities stay offered and the GUI asks to update
the stack (D132 amendment, rule 4). Collecting capabilities (`inventory.snapshot`, `health.check`,
`logs.digest`) stay offered and say per section what they could not read. Off or absent: no parts, as before.
With `parts` on, `tools.restart_containers` names each container (#392): a name with `*`, `?`, `[`, `]` or `\`, anything
outside a Docker name's characters, or one that starts with `topcoat-` (the stack's own containers), makes the node refuse the whole config and the hub
refuse to store it (`400 invalid_config`). The restart part itself runs with `--names-only` and checks its
`--allow` list the same way at start. Nodes without parts keep the glob lists.

**Config `runner.part`** (#845, D132 amendment). `unix:///…`: the socket of the **model-runner part**. The
llamaserver runner then starts llama-server in that container (`topcoat-node model-runner`: no network, no host
mounts) instead of as a child process: it asks the part for a free port, sends the start (llama-server from the
runtime volume, only the options the runner builds, model paths inside the models volumes, the API key in the
body), polls the process for its state and output, and reaches the server through the part's relay, which passes
only `GET /health`, `GET /v1/models` and `POST /v1/chat/completions|/v1/completions|/v1/embeddings` to a server the
part started. The node's `runtime/` and `models/` folders must be the same volumes at the same paths in both
containers. Memory fitting uses the part's cgroup limit and use. Benchmarks are not offered in this mode. With
`parts` on, the part is reported as `model-runner` in `inventory.parts`.

**Tool mode of the agent (hub).** How the agent talks to a model is set per model — hub setting
`agent_tool_modes`, `GET/PUT /api/agent/settings` (PUT admin) — to `native` (one function per
capability plus `finish`, `tool_choice: required`, results as `tool` messages), `json` (the
prompt-based protocol) or `auto` (default, `TOPCOAT_AGENT_TOOL_MODE`): native, and the JSON
protocol for the rest of the run — and the hub's memory of the model until it restarts — if the
server refuses `tools` or the model answers twice in prose instead of calling a function. Both
modes store the same steps (the JSON action text, plus the native call beside it), so a run may
switch. `tool_choice: required` that a server rejects is dropped once (then `auto`).

**Speed: several calls in one reply, short plans.** The model may ask for up to
`max_parallel_calls` (4) independent looks in one reply (`parallel_tool_calls: true`); the hub
stores and runs them one after the other in the model's order, each as a call of its own (assistant
call, `tool` result, …), so the transcript is valid for any chat template and only the model turns
in between are saved (the calls count against the call budget; surplus or invalid ones are left
out). The prompts ask for a "reason" of at most 8 words, a diagnosis of at most 4 findings and the
compact form of a listing first (`docker.ps` without `detail`). The JSON protocol still makes one
call per reply.

**A cut-off answer (`finish_reason: length`).** The reply limit is 1536 tokens (JSON protocol) /
2048 (native), because a `finish` carries the summary and every finding. If a reply still hits it,
the hub does not call it "not a valid action": a `finish` whose `summary` is complete becomes a
diagnosis **without findings** (note: "the model's answer was cut off at the output limit: its
findings are missing"), anything else is answered with "your answer was too long … answer again,
much shorter", and three such answers in a row end the task as `bad_format` with the error "cut off
at the output limit … (too long)" — the evidence stays with the task either way.

**Context of agent loads (`TOPCOAT_AGENT_MIN_CONTEXT`, default 16384, 0 = off).** When the hub loads
a model for an agent, it passes `context_length` (the context of one slot) to `models.load` if
the node's own config gives less — a resident entry, `runner.model_context_lengths`,
`runner.default_context_length`, else the runner default 8192 — and never lowers a larger configured
value. A model that is already loaded with less is not reloaded: the run gets one note ("… is loaded
on … with a context of N tokens; an agent with tools needs at least 16384 …"), in the steps and in
the diagnosis' notes.

### `context_full`
A model error that says the window is used up — "Context size has been exceeded" in the stream
or HTTP 400 `exceed_context_size_error` before it — becomes the hub error code `context_full`
(chat: SSE `error {code: "context_full", retry: true}` and the stored message's error, or HTTP 503
with `Retry-After` before the stream starts; gateway `call`/agent: a retryable model failure). The
raw `/v1` passthrough is untouched.

### VRAM pressure and resident models (E1-06)
`config.residents[]` lists models the node keeps loaded whenever possible:
`{model, context_length?, priority (0–100, default 50, higher = more important), auto_reload
(default true)}`. The GUI edits entries through `PUT` / `DELETE
/api/nodes/{id}/residents/{model}` (event `config_changed {source: "residents", model,
resident}`, `resident: null` when removed). The hub clears `auto_reload` when a user unloads
the model through `POST /api/nodes/{id}/actions` and sets it again when the user loads it
(event `config_changed {source: "manual_unload" | "manual_load", models, auto_reload}`), and
pushes the new config right after the action result. Removing the entry ends "keep ready".
Residents with `auto_reload` are exempt from the idle TTL.

A node's **house model** (D117) is always one of its residents: the hub makes it an entry with
`auto_reload: true` when the house models change (`PUT /api/scheduling/house`; the replaced house
model's entry is removed) and again each time the node connects, before it sends the config
(event `config_changed {source: "house" | "house_reconnect", model, previous}`). A manual unload of
the house model therefore lasts until the next reconnect.

`config.pressure` (absent = off; missing fields = defaults):

| field | default | meaning |
|---|---|---|
| `enabled` | `true` | watch the node's **discrete** GPUs (iGPUs and CPU-only nodes are skipped) |
| `poll_seconds` | 2 | sampling interval |
| `sustain_seconds` | 3 | a pressure signal must hold this long before the first yield |
| `unload_below_free_mb` | 1024 | free VRAM (total − used by all processes) below this is pressure … |
| `margin_mb` | 1024 | … and yielding continues until free ≥ `unload_below_free_mb + margin_mb` |
| `reload_after_seconds` | 60 | reload conditions must hold this long continuously |
| `reload_headroom_mb` | 2048 | free VRAM needed on top of the model's last measured VRAM |
| `reload_max_foreign_gpu_util` | 30 | no reload while other programs use more GPU than this (%) |
| `min_off_seconds` | 120 | minimum time from a yield or game unload to the next reload |
| `reload_while_rule_matches` | `false` | allow reloads while a watcher rule matches or cools down |
| `foreign_shared_trigger_mb` | 1024 | *unmet demand*: one other process with at least this much shared GPU memory counts as waiting for VRAM (0 = signal off) |
| `ram.enabled` | open | same handling on system RAM for models on the CPU backend / an iGPU; left out = on for nodes without a dedicated GPU, off otherwise (E2-05); an explicit value wins |
| `ram.unload_below_free_mb` / `ram.margin_mb` / `ram.reload_headroom_mb` | 2048 / 1024 / 1024 | RAM thresholds |

**Pressure signals** (per discrete GPU, each must hold for `sustain_seconds`):
- *free VRAM* below `unload_below_free_mb` **and** other programs' VRAM (used minus this node's
  model processes) grew by at least 256 MB since the node's models last changed. The second
  condition keeps a model that fills the card by itself from being yielded right after a
  manual load;
- *demotion*: the dedicated VRAM of the node's model processes dropped by ≥ 256 MB below its
  peak while their shared (system) memory rose by ≥ 128 MB — on Windows the driver pages our
  buffers out instead of failing the other program's allocation. Needs per-process counters
  of both kinds (Windows PDH, amdgpu fdinfo); NVML reports no per-process system memory, so on
  NVIDIA/Linux only the free-VRAM signal exists;
- *unmet demand*: a single other process uses at least `foreign_shared_trigger_mb` of shared
  (system) GPU memory **and** free VRAM is below that shared use + `margin_mb`. Found in test 1:
  when LM Studio loaded a 20 B model next to our 7 B model, WDDM did not demote our buffers but
  gave LM Studio 4.8 GB dedicated + 7.7 GB shared while 2.7 GB stayed free — neither signal
  above fired. This signal has no foreign-growth guard: a program already waiting in system
  memory has priority, so a manual load next to it is yielded again after `sustain_seconds`
  (set the trigger to 0 to prevent that).
  Availability: Windows via PDH `GPU Process Memory(*)\Shared Usage` for every vendor (NVIDIA's
  "sysmem fallback" shows up here too). Linux NVIDIA: none — NVML has no per-process system
  memory, and the Linux driver is not known to fall back to system memory (an allocation that
  does not fit fails, which no signal can see; UNVERIFIED). Linux AMD: not measured — amdgpu
  reports GTT per process in fdinfo, but the service user cannot read other users' fdinfo and
  GTT is used routinely by desktop programs.

The signal that started a yield is reported as `signal: "low_free" | "demotion" |
"unmet_demand"` in `model_unloaded`.

**Yield:** unload one loaded model at a time — non-residents first, then lowest `priority`,
then least recently used — re-checking after each, until free VRAM ≥ `unload_below_free_mb +
margin_mb` and no unmet demand remains. Event `model_unloaded {model, reason: "vram_pressure" |
"ram_pressure", signal?, free_mb}`, state `yielded`. While unmet demand persists the node stays
`yielded` even with nothing left to unload. The node keeps sampling while such an episode runs, also
when nothing is loaded any more, and the episode ends on the first sample without pressure (free
VRAM ≥ the target, no unmet demand): then the state is `available` again unless a yielded resident
waits for its reload.

**Reload:** the highest-priority resident with `auto_reload` that is on disk but not loaded is
loaded again when, continuously for `reload_after_seconds`: free VRAM ≥ its last measured VRAM
(else its file size) + `reload_headroom_mb`, where memory another program waits for in shared
memory (unmet demand) does not count as free; other programs' GPU utilisation ≤
`reload_max_foreign_gpu_util` (skipped where it cannot be measured); no watcher rule matches
and no cooldown runs (unless `reload_while_rule_matches`); `min_off_seconds` passed since the
last yield or game unload; no benchmark runs and the runner is healthy. One model at a time,
the timer restarts after each load. Event `model_loaded {model, reason: "pressure_cleared"}`
for a model that was yielded, `reason: "resident"` otherwise; the state returns to
`available` when nothing yielded is waiting any more. Nodes without a discrete GPU check free
RAM (`ram.reload_headroom_mb`) instead, so residents work on CPU-only nodes too.

**Flap guard:** a model yielded 3 times within 30 minutes is not reloaded automatically for 60
minutes: event `auto_reload_paused {model, until, yields}`. A manual load lifts the pause. A
failed automatic load is retried after 5 minutes, and each further failure in a row doubles the
wait up to 30 minutes (5, 10, 20, 30, 30, …); a successful or manual load starts over at 5. A
load the memory guard refused is tried at once again when the free RAM has grown by what was
missing (`need_mb + reserve_mb - free_mb`). A refusal is reported as `model_load_failed` once per
verdict (see above); other failures as event `error`.

**Watcher rules** stay the fast path: a match unloads everything after `grace_seconds` without
waiting for pressure, and vetoes reloads while it matches (plus cooldown).

**Hub mode (D129).** With `pressure.reload_by: "hub"` the node does not load a resident itself. When
the reload conditions above have held for `reload_after_seconds`, it sends `reload_ready {model,
free_mb, since}` (`since`: when this ready period began) instead, once, and again every
`reload_after_seconds` while it stays ready and the model is not loaded. The hub answers with
`models.load {model}` when no lease on the node holds another model, no pinned run waits for room
and `auto_reload` is set; otherwise it sends nothing and the node asks again later. When that
`models.load` fails, the node asks again only after the retry delay of a failed automatic load (5
minutes, growing to 30 with each failure in a row, or as soon as the missing RAM is free). The `models.load` that answers the node's open `reload_ready` counts as an automatic
reload: `model_loaded` carries its `reason` (`resident` or `pressure_cleared`) and a flap-guard
pause is not lifted. Any other `models.load` is a manual load and lifts it. The ask ends with the
next load of the model, by the hub or by the node itself. A break in the conditions (pressure, a yield, a load or benchmark of the node's own) starts a
new ready period. Yields, the flap
guard, watcher vetoes, yielding to local use and sleep work as above. While the hub is not
connected a node in hub mode reloads nothing and does not queue `reload_ready` (a readiness from
before the gap is stale); the hub ignores a `reload_ready` that arrives inside `queued_events` and
decides from the next live one. The hub loads only the `model` of a `reload_ready` that is a
resident with `auto_reload` in the node's config, never another name the event carries. The hub
sets `reload_by: "hub"` only for a node whose `hello` lists `features: ["hub_reload"]`; `reload_by`
absent means `node` (the behaviour above).
The hub adds it only to the config it sends to that session (the `config_hash` is that config's); the
stored config keeps no `reload_by` unless an admin set one, which then wins. After a lease ends the
hub loads the model of the node's last `reload_ready` only when that was recent, the node is still
`available` and `auto_reload_paused` has not paused the model since (that load no longer answers an open ask, so the node would take it as
a manual load and lift the pause).

### Yielding to local use (E2-05 B, ARCHITECTURE D24)
Local programs and the person at the keyboard always come first. Three steps, configured per node
in `config.yield` (all fields optional; defaults in brackets):

1. **Lowest priority, always** (`low_priority` [true]): `llama-server` and `llama-bench` start at
   the lowest process priority — Windows `IDLE_PRIORITY_CLASS`, Linux nice 19 on every thread plus
   the idle I/O class (`ionice -c 3`). It applies to processes started afterwards.
2. **Freeze / thaw** (`enabled` [on for a node without a dedicated GPU, off with one]): every
   `poll_seconds` [5] the node looks at three signals; any of them freezes the model processes
   (Linux `SIGSTOP`, Windows `NtSuspendProcess`), none of them continues them at the same place
   (`SIGCONT` / `NtResumeProcess`):
   - **input**: keyboard/mouse input younger than `idle_seconds` [60]; freezes at once;
   - **cpu_load**: other programs (everything but the agent and its model servers) use more than
     `cpu_percent` [60, 0 = off] of the CPU for `sustain_seconds` [5]; ends after `resume_seconds`
     [30] below the threshold. While the node loads a model or benchmarks itself the signal stands
     still (its own CPU use is not foreign load);
   - **battery**: the machine runs on battery (`pause_on_battery` [true]); no effect without one.
   A signal that cannot be measured never counts. State `paused` (event `paused {reasons, models,
   streams}`, later `resumed {paused_seconds, reasons}`). While paused the node refuses new
   gateway requests (503 `busy`, so the hub asks another node), refuses `models.load` (`busy`) and
   reloads no resident. A request in flight is not a timeout: the node sends `proxy_status
   {stream_id, state: "paused", reasons}` (and `"running"` when it goes on) and keeps its own idle
   watchdog quiet; the hub does the same (`gateway_pause_timeout_seconds`, default 1 h, instead of
   the idle timeout) and forwards the status to the chat as an SSE event `status`.
3. **Unload** (`unload_after_pause_seconds` [900, 0 = never]): a pause that long unloads the models
   (`model_unloaded`, `reason: "pause_timeout"`). An answer in flight ends with `proxy_end` error
   `interrupted` (also for any other unload of a model mid-answer); the hub stores the partial
   answer as status `truncated` — the chat's *Continue* (D21) carries on, after the hub loaded the
   model again — and sends the SSE events `status {state: "interrupted"}` and `done`. Residents
   come back after the pause. A multi-step deep task will continue at its next step (part C).

**Seeing input** (`providers/activity`): Linux asks systemd-logind for the local active sessions'
idle hint (`loginctl`; no session = a headless server = "not known"). **Windows:** the service
account `NT SERVICE\topcoat-node` (D17) is refused by `WTSQuerySessionInformation` on the console
session ("Zugriff verweigert", seen on the real laptop), and `GetLastInputInfo` only describes the
calling process's own session. So the same binary runs as `topcoat-node input-helper` **in the
user's session** and answers the service over a local named pipe:
- Started by the scheduled task `topcoat-node-input` that `topcoat-node install` creates: trigger
  "at logon of any user", principal the group *Users* (no `LogonType`: schtasks refuses one next to a group, seen on the real laptop) — it runs only while
  someone is logged on, with that user's rights (no elevation) and **no stored password**
  (`S4U` is not used; it fails against a Samba KDC). `uninstall` ends and deletes the task.
- Pipe `\\.\pipe\topcoat-node-input-<session id>`: local clients only (`PIPE_REJECT_REMOTE_CLIENTS`,
  no network port), one instance, ACL `D:P(A;;GRGW;;;<service SID>)` — nobody else, not even
  Administrators, can connect. The service connects at the *anonymous* impersonation level and
  only trusts a pipe whose server process (`GetNamedPipeServerProcessId`) runs in the console
  session **and** is the installed `topcoat-node.exe` — the ACL keeps others out as clients, this
  keeps others out as the *server* (any user could create a pipe of that name first). Session and
  program file of that pid come from `NtQuerySystemInformation` (`SystemProcessInformation` for the
  session, `SystemProcessIdInformation` for the image path, package `internal/winproc`), the query
  of D17: the service account may **not** open the user's process (`OpenProcess`,
  `ProcessIdToSessionId` and `QueryFullProcessImageName` answered "Zugriff verweigert" in the
  hardware test) but may read the process list. The pipe's own session id
  (`GetNamedPipeServerSessionId`) is not used. A refusal names pid, session and program file.
- Wire: the request line `idle`, the answer one JSON line `{"v":1,"idle_ms":N}` (or `{"v":1,"error":…}`);
  lines are capped at 256 bytes. The helper exposes the idle time and nothing else.
- The node asks the helper first and falls back to the WTS query. If neither answers the agent
  logs why once ("no input helper answers in the console session …"), input stays "not known"
  and CPU load and battery keep working. The helper's own log is
  `%LOCALAPPDATA%\topcoat-node\input-helper.log`. UNVERIFIED on real hardware (the server check — the first
  version reported "served from session 0" for a helper running in session 1 —, RDP sessions are
  not looked at).

**Measuring the CPU load of other programs (Windows, `CPULoad`).** Every measure is blind
somewhere, so the node takes the highest of them (percent of all logical processors, the node's own
processes taken out in the same weighting):
- *time*: `GetSystemTimes` busy time. On a hybrid CPU under full load it stays below 100 % (67–68 %
  with twelve busy loops on the i7-1255U's 2 P + 8 E cores, measured) — this is why the default
  `cpu_percent` is **60**, not 70.
- *utility*: PDH `\Processor Information(_Total)\% Processor Utility`, what Task Manager shows
  (busy time weighted with the clock against the base clock; reaches 100 on hybrid CPUs).
- *hyperv*: PDH `\Hyper-V Hypervisor Logical Processor(_Total)\% Total Run Time` (where Hyper-V or
  WSL2 exists): the run time of the processors including guests, which the host's idle time does
  not see — a WSL2 guest at 100 % left the host "idle" (measured).
- *guest*: the CPU time of the VM host processes (`vmmem`, `VmmemWSL` …) as a floor.
The agent logs once which measures exist and which counters the service account could not read
("CPU load of other programs is measured with: time, utility; not available: hyperv: 0x…"). UNVERIFIED
on real hardware: which counters `NT SERVICE\topcoat-node` may read and whether it can open `vmmem`.

### Energy (E2-05 E, ARCHITECTURE D28)
A node that is only needed now and then should cost little while it waits.
- `config.power.profile`: `performance` (nothing slows down), `balanced` [default] (while
  nothing is loaded — no model, no load, no benchmark, no resident to reload, not paused — the
  pressure and yield polls run ×3 slower and the GPU is not asked at all), `saver` (×6 and the
  heartbeat ×3, at most 30 s at a heartbeat interval of 10 s). Anything that happens is reported at
  once by its own heartbeat, so nothing but the interval changes.
- **Wake-on-LAN.** The inventory lists the *physical* Ethernet and Wi-Fi adapters that can wake
  the machine (`hardware.network` `[{name, mac, kind: ethernet|wifi|other}]`, wired first, one entry
  per hardware address). Left out: bridges, VPNs, containers, Wi-Fi Direct and Hyper-V/WSL
  adapters, Bluetooth PAN, mobile broadband. Windows: `GetAdaptersAddresses` (type Ethernet or
  IEEE 802.11) joined with the driver's registry key — the device must sit on PCI, USB or ACPI
  and offer `*WakeOnMagicPacket`; an adapter whose settings cannot be read is kept. Linux: an
  interface with a `device` entry, and a wired one is dropped when `ETHTOOL_GWOL` says the
  driver cannot wake (an answer that is not given keeps it). The hub keeps them while the node is offline. `POST /api/nodes/{id}/wake` (admin)
  sends the magic packet (UDP broadcast to `wol_broadcast` [255.255.255.255], port `wol_port` [9])
  to the node's wired addresses (wireless only if there is no other) and records the event
  `wake_sent`; 409 `already_online` / `no_mac`, 502 `wake_failed`. A hub in a container needs host
  networking or the LAN's broadcast address for the packet to reach the LAN. Waking on demand by
  the gateway (a request for a model that only a sleeping node has) is not built yet.
- **Sleeping.** The action `node.sleep` (not in the default `allowed_actions`; an admin adds it)
  unloads the models and, 3 s after the result, suspends the machine (Linux `systemctl suspend`,
  Windows `SetSuspendState(hibernate=false)`), event `sleeping {reason: "action"}`. It refuses
  (`busy`) while a game runs, a model loads, a benchmark or download runs or an answer is being
  generated. `config.power.sleep_after_idle_seconds` [0 = never] lets the node do the same by
  itself after that long without any of that, without a loaded model being used (a loaded
  resident such as the house model does not keep it awake; models are unloaded before the sleep
  and residents load again after the wake), and with nobody at the machine (input younger than
  that time); event `sleeping {reason: "idle"}`. Both need
  Wake-on-LAN to come back, which is a BIOS/UEFI and network card setting (docs/INSTALL-NODE.md
  "Energy").
- **Waking on demand (plan step 1.7).** When a request finds no connected node for its model and
  the model is the **house model** of an offline node (pinned or allowed by its row), the hub
  sends the magic packet to that node's wired addresses (event `wake_sent {reason: "demand",
  model, addresses}`), lists the wait as activity `waking` and retries every second until the node
  serves or `TOPCOAT_WAKE_TIMEOUT_SECONDS` (default 240, 0 = off) ends it with `503 wake_timeout`.
  `TOPCOAT_WOL_BROADCAST` may name several addresses (comma-separated), e.g. the directed broadcast
  of the node's LAN when the hub sits in another subnet. UNVERIFIED on real hardware: `systemctl suspend` / `SetSuspendState` from the
  service account, and the magic packet reaching a sleeping machine.

### Dev nodes (E6-01 S1, ARCHITECTURE D52)
A dev node is a tool node for the dev workshop: `topcoat-node install --role dev`. The hub gives it
`roles: ["dev"]`, `runner: {"type": "none"}`, `allowed_actions: ["capability.invoke",
"capability.execute", "workshop.manage"]` and the `repo.*` and `workshop.*` capabilities. It holds clones of
registered repositories and offers only named, schema-checked operations (no shell).

- **Capabilities.** Read-only: `repo.status`, `repo.list`, `repo.read`, `repo.search`, `repo.outline`, `repo.diff`.
  `repo.outline` (plan step 1.11) is a map of the worktree: `{repo, path?, kinds?, limit?, max_symbols?, after?}`
  → `{repo, files: [{path, kind, lines, bytes, symbols: [{name, kind, start, end}], symbols_left?, skipped?}],
  total_after, next_after?, masked}`. `start`/`end` are 1-based lines for `repo.read`. Kinds: `py` (def/class by
  their indentation, module-level assignments), `ts` (TS/TSX/JS declaration lines and class methods), `go`
  (functions, `Receiver.method`, types), `json` (key paths), `md` (headings outside code fences), `css` (rule
  heads); the names follow the hub's `code_symbols.py`, without its `imports`. Files of other kinds and files
  that may hold credentials are left out; links are not followed. A page holds at most `limit` files (default
  50, at most 200) and about 40 KB; a file with more than `max_symbols` names (default 40, at most 200) keeps
  the outer ones (a class before its methods). Older nodes do not offer it: the hub then goes on without the map.
  Changing the scratch worktree: `repo.sync` (clone/fetch), `repo.start` (branch `topcoat/<topic>`),
  `repo.edit` (replace one exact text), `repo.write`, `repo.apply_patch`, `repo.reset`, and
  `repo.test` (the repository's test template in a throw-away container; offered only where
  `tools.workshop.runner` is configured). All of them take `repo`, the registered repository's name.
  Background test runs: `repo.test_start` (same template and limits as `repo.test`; an optional `path`
  runs one relative `.py` test file only, pytest template only, D108; or `paths`, up to 8 such files in
  one run (not with `path`; nodes before 0.2.40 refuse it, the hub then runs them one by one); it returns
  `{repo, job_id, state: "running", ...}` at once and the run goes on in the node), `repo.test_status`
  (`{repo, job_id, wait_seconds?}`: `state` is `running`, `passed`, `failed`, `timed_out_idle`,
  `timed_out_cap`, `canceled` or `error`, plus `elapsed_ms`, the end of the output (`log`) and, once ended,
  `passed`/`exit_code`; `wait_seconds` (at most 15) waits for the end or for that long; read-only)
  and `repo.test_cancel`. A run ends when the test ends, when it printed nothing new for
  `runner.idle_seconds` (default 180), when it hit `runner.timeout_seconds` (default 1800 for a
  background run) or when it is canceled - never because a call that asked for it timed out. Runs
  live in the node's memory (a restart ends them: the job is then unknown), at most 3 at a time and
  2 per repository (each on its own copy: a draft's quick check while another draft's suite runs);
  an ended run stays readable for an hour.
  Steps that take minutes: the first clone of `repo.sync`, `repo.build_node` and `workshop.clone` go on
  in the node when the call that started them ends. They take an optional `wait_seconds` (1 to 15) and
  `job_id`: a call answers when the step ends, or after `wait_seconds` (default 15) with
  `{repo, running: true, job_id, elapsed_ms, log?}`, which is no result yet; the same call with that
  `job_id` waits for the rest and gives the usual result or error. The same step asked for twice is
  joined, not started twice; a node builds one version at a time. `workshop.clone` answers `running`
  only to a call with `wait_seconds`, and gives a finished clone nobody asked for yet to the next call
  for the same one. A clone is made in `<dir>/.clones` and takes its place when it is complete (limit 15
  minutes and `max_repo_mb`, checked on the way). Steps live in the node's memory: a restart ends them
  (a changed configuration does not), and an ended one stays readable for an hour. Older nodes refuse
  both fields (`additionalProperties: false`); the hub then makes the plain call.
  Leaving the workshop: `repo.push` (`read_only: false`, no `scratch`), run by `capability.execute`
  for a confirmed proposal only. Input `{repo, message, branch, diff_sha256}`: the node refuses
  unless the worktree is on `branch`, `branch` starts with `topcoat/` and is not the default branch,
  the staged diff against `HEAD` hashes to `diff_sha256` (what the person saw) and the secret scan
  finds nothing in it, read as `repo.diff` shows it, with the text of every changed file (a change over
  4 MB is refused, also by `repo.commit`), and in the commit message. It commits, then `git push origin HEAD:refs/heads/<branch>` — never forced. The
  answer is `{repo, pushed, branch, commit, compare_url?}`. `capability.execute` also carries the
  `repo` object of `capability.invoke` (URL, branch, token), and nothing else is added to its keys.
  `repo.diff` (without `stat`) reports `sha256`, `bytes` and `branch` of the whole change; `masked` counts
  what that scan finds, also in a file git prints without its lines, and a change too large for the scan
  is `truncated`.
  Masking keeps the lines of a file in place: line numbers of `repo.read`, `repo.search` and `repo.diff` are
  those of the file, and a private key is shown as one `«masked:private_key»` per line.
  In a change that is too large to be read with the lines around it, the lines behind the limit are shown as
  `«masked:too_large»`.
  All three show a line the same way. In program sources (`.py .go .rs .ts .tsx .js .jsx .mjs`) they keep the
  code behind a secret-looking name (`token: str`) and hide the string literals in its value.
- **Large tasks (D109, D110).** The sub-tasks of a large task write one after another on its local
  branch `topcoat/v-<nr>`. `repo.start` takes `continue: true` for such a topic only (`v-<nr>`; for any
  other topic it is an input error): when the local branch exists it is checked out as it is, not reset,
  and the answer is `{repo, branch, based_on: branch, continued: true}`; when it does not exist yet the
  branch starts from the default branch as usual and the answer carries `continued: false`. Without the
  flag nothing changes. `repo.read` and `repo.outline` take an optional `branch` (only `topcoat/v-<nr>`,
  and it must exist in the workshop): they then read that branch from git's objects (`ls-tree`,
  `cat-file`) and check nothing out, with the checks of a worktree read (a clean relative path, no
  `.git`, no file that may hold credentials, the size limit, plain files only: no links, no
  submodules) and the same masking; the answer names the `branch`. Older nodes refuse both fields
  (`additionalProperties: false`).
- **Local repositories (D76).** The origin of a repository can live in the workshop itself, a bare
  repository at `<dir>/.origin/<name>.git` computed from the name (never a path from the hub). The
  call's `repo` object is then `{local: true, branch, template?, url: "", token: ""}`: `repo.sync`
  clones from that origin, `repo.push` pushes there, and git may use the `file` protocol for that
  call only. More capabilities:
  - `repo.branches` (read-only): `{repo}` → `{repo, default_branch, branches: [{name, commit,
    date, subject, ahead, behind, work, default}]}` of a local repository.
  - `repo.commit` (scratch): `{repo, message}` commits the worktree of a local repository on its
    branch `topcoat/<topic>` and pushes it to the local origin; never the default branch, refused
    for a remote repository (that is `repo.push`) and when the secret scan finds something.
  - The person's own steps, `manage: true`, run by the action `workshop.manage` only (never by
    `capability.invoke` or `capability.execute`, so no assistant reaches them):
    `workshop.create` `{repo, branch?, title?, description?}` (a new origin with a README as its
    first commit), `workshop.clone` `{repo}` with the remote as the call's `repo` (a full copy of
    it; the remote is not kept in the copy), `workshop.branch` `{repo, name, from?}`,
    `workshop.merge` `{repo, branch, into?, message?}` (fast-forward, else a merge commit in a
    temporary worktree; a conflict changes nothing and answers `conflicts`), `workshop.publish`
    `{repo, branch}` and `workshop.pull` `{repo, branch}` with the remote as the call's `repo`
    (never forced; a pull is a fast-forward only; a publish runs the secret scan over the message and
    the change of every commit the remote does not have and names the commit it refuses; a long history takes more than one call), `workshop.remove` `{repo, confirm: true}`.
- **Browser (E6-02, `browser.*`).** Offered only where `tools.workshop.runner.images.browser` is set and the
  runner is `docker`. A headless Chromium in a throw-away container (no network at all, read-only root
  file system, all capabilities dropped, a copy of the worktree mounted read-only) that serves the built
  GUI with a faked hub; the node talks to its helper through a mailbox directory (`in/<n>.json`,
  `out/<n>.json`), so it opens no port. All of them are `scratch` (an admin on the GUI and the agent acting
  for them, never an API key), one session per node, ended by `browser.close`, by an idle limit (5 minutes)
  or after 30 minutes. `browser.open` `{repo, mode?: built|dev, path?, theme?, mockup?}` (a theme document is offered by the faked hub
  and chosen, the window desktop is drawn in it; a worktree without `web/dist` is then shown with the GUI
  the image was built with; `mockup`, at most 256 KiB of HTML and never with a theme, is shown instead of the GUI,
  served with a policy that allows no script and nothing from outside: B4, `hub/src/topcoat_hub/mockup.py`), `browser.viewport` `{width, height,
  dpr?, orientation?, scheme?, reduced_motion?}`, `browser.snapshot` `{scope?, layout?, max_nodes?}` (a
  compact tree with refs like `e12`), `browser.act` `{ref?, action: click|type|hover|scroll|key, value?}`,
  `browser.audit` `{checks?, matrix?}` (violations only, with selector and numbers), `browser.animations`
  `{trigger?, sample_ms?, properties?}`, `browser.console` `{since?}`, `browser.shot` `{region?, scale?,
  filmstrip?}` (a small picture; the hub offers it only to a model that can read images), `browser.close`.
  An answer is at most 48 KiB; a larger one is refused with the advice to ask for less. The model never
  sends JavaScript.
- **`manage`.** `inventory.capabilities[].manage: true` marks such a step: never `read_only`,
  never `scratch`; the hub never offers it to an assistant and runs it for the signed-in admin on
  its own page only.
- **`scratch`.** `inventory.capabilities[].scratch: true` marks a capability that is not
  `read_only` but changes only the node's own scratch area (the worktrees). `capability.invoke`
  runs it without a confirmation; the hub offers it to an admin on the GUI (and the agent acting
  for them) only, never to an API key or another user. A capability that is neither read-only nor
  scratch still needs `capability.execute` and a confirmed proposal (D15). `scratch` and
  `read_only` are never both true.
- **The repository comes with the call.** `capability.invoke` of a `repo.*` capability may carry
  a fourth key, `repo: {url, branch, template?, token?}`, put there by the hub from its
  `dev_repos` row. The node validates it (https only, no credentials in the URL, host on
  `tools.workshop.allowed_hosts`, plain branch name), uses the token for that one git process
  only (as a header scoped to the repository's host, through the process environment, never in
  arguments), and keeps neither: no log line, error or output holds it. Any other capability that
  receives `repo` refuses. The hub's audit row holds the input (without `repo`) only.
- **`config.tools.workshop`**: `dir` (default `<data dir>/workshop`), `allowed_hosts` (default
  `github.com`), `max_repo_mb` (default 500) and `runner`: `{type: none|docker, docker_host,
  host_dir, images: {template: image}, network, network_templates, memory_mb, cpu_milli,
  tmp_mb, timeout_seconds}`; `tmp_mb` is the size of a run's `/tmp` (tmpfs, default 1024). Test templates are `make-check`, `npm-test`, `go-test`, `pytest`; the command
  of each is fixed in the node, a repository chooses a name. A run gets a copy of the worktree
  (without `.git`, links or credential-looking files), no network unless the template is listed in
  `network_templates`, a read-only root file system, no capabilities, an unprivileged user, and is
  removed afterwards. `repo.build_node` with `build-node` in `network_templates` downloads the
  modules of the default branch's `node/go.mod` and `go.sum` first (the only step with a network;
  a failure answers `step: "modules"`), then builds with `GOPROXY=off` and `-mod=readonly`; its
  result carries `modules_note` when the worktree's module files differ from the default branch.
  After a screen read (D131) the hub refuses `repo.test`, `repo.test_start` and `repo.build_node`
  when the template has a network on that node (code `screen_read`). UNVERIFIED against a real
  Docker daemon.
- **Files.** `.git`, credential-looking files (`.env`, `*.pem`, `*.key`, `id_rsa*`, `.npmrc` …) and
  symbolic links are never read, listed, searched, copied or written; pipeline files
  (`.github/workflows`) are never changed. Output is masked like every tool output.

### Desktop helper (D131)

`topcoat-desktop-helper` (`desktop/helper`, Rust) runs in the session of whoever is logged on, started at logon by the
scheduled task `topcoat-node-desktop` (set up by `install` only where the helper's program file lies beside the
node's). It serves `\\.\pipe\topcoat-node-desktop-<session>`: one instance, remote clients rejected, an ACL that lets
only the service's SID read and write (`D:P(A;;GRGW;;;<sid>)`, the SID is the task's `--service-sid` argument). The
node opens the pipe of the console session at the anonymous impersonation level and trusts it only when it is served
by a process of that session that runs the installed helper (the input helper's check, D24).

The wire format is one JSON line each way, version 1, at most 1 MiB in (a guide's plan, #318: the largest plan the check lets through is about 540 KB) and 512 KiB out:

- request `{"v":1, "op":"windows"|"focus"|"tree"|"registry"|"capture", "deny":["notes.exe", …]?, "handle":"0x1a2b"?,
  "path":"…"?}`: `deny` carries the programs of `config.tools.desktop_deny` that the helper does not know by itself;
  `handle` names the window a `tree` or `capture` request reads (#316, #323); `path` the key below HKCU a `registry` request reads (#317);
- reply `{"v":1, "windows":[…]?, "focus":[…]?, "withheld":n?, "browsers_unverified":n?, "error":"…"?}`, the shapes
  of the capabilities above; `browsers_unverified` counts the withheld windows (for a focus chain: 1) of a listed
  browser that is not yet in `browsers_verified` (#362).
  Each window, and the last element of a focus chain (its top-level window), may also carry `class` (the window
  class), `app_id` (its AppUserModelID) and `private_check` (`clear`, `private` or `unknown`: the helper's second
  check for private windows, #344, run for the windows of the `browsers` and `browser_classes` of
  `proto/desktop/deny.json`). The fields are additive (version 1 stays); a helper without them gets every browser
  window withheld by the node. The node passes `class` on and drops `app_id` and `private_check`. A program of
  `browsers` is withheld whole, without a second check, until it is in `browsers_verified` (its private-window
  marker confirmed on a real machine; empty for now).

- `tree` (#316, additive): the helper reads the tree only of a window its `windows` lists at that moment, under the
  same rules (program, title, AppUserModelID, second check); a handle it does not list gets an `error`. The reply
  carries `window` (that window with `class`, `app_id` and `private_check`, so the node decides again), `tree`
  (`[{depth, control_type, name, automation_id?, class?, process?, is_password?}]` in document order, depth 0 = the
  window; `process` is each element's own program), `truncated?`, `building?` and `page_hidden?`. The control view
  is read in one round trip (a cache request over the subtree); every element is checked (any element of a
  withheld or unnamed program, or a window or pane named like a private one, withholds the whole tree with
  `withheld: 1`) before the tree is cut to 8 levels, 400 elements and 384 KiB. A Chromium-based window (`Chrome_WidgetWin_1`)
  without a `Document` is read again after 3 s on the first contact (Electron builds its tree only after the first
  request); still none gives `building: true`, and on a later request `page_hidden: true` (a browser exposes only
  its frame: D131 spike). A store app's window (ApplicationFrameHost) is named by its app (the CoreWindow child's
  process) in `windows` too; without that child it cannot be named and is withheld.

- `registry` (#317, additive): one key of the person's own hive (HKCU, the helper runs as the person). The helper
  reads only an HKCU path of `proto/windows/registry.json` (`{param}` standing for one part) or below it within the
  key's depth, and none with a part of its `never` list; anything else gets an `error`. Reply `{key: {values:
  [{name, type, data}], subkeys: [names]}}` or `{missing: true}`; `type` is `string`, `number`, `strings`, `binary`
  (`data` in hex) or `other` (`data` names the type and size); at most 100 values, 501 subkeys, 600 characters a
  text, and 384 KiB in all (subkeys, then values, are dropped until the key fits). The node walks the subkeys, filters the value names and caps the answer.

- `capture` (#323, additive): the picture of one window, the last resort for a program that shows nothing to UI
  Automation (games, custom-drawn programs). The window must be one `windows` lists at that moment, under the same
  rules as `tree`, its elements included: the picture shows hosted windows of other programs too, so a tree that
  touches a withheld program withholds the picture (`withheld: 1`, no picture). The helper takes it with `Windows.Graphics.Capture` (Windows
  draws its yellow capture border meanwhile; no mouse pointer), scales it to 1280, 960 or 640 pixels on its longer
  side until the JPEG fits 300 KiB, and replies `{window, image: {content_type: "image/jpeg", width, height, data}}`
  (`data` in base64). Never the whole screen, never written to disk.

Another version, an unknown op or a line that is not JSON gets an `error` line; a request longer than the cap ends the
connection. Every op only reads, except a guide's, which opens a place and draws a frame but changes nothing in any
app. The node applies the deny rules again to every reply (`node/internal/deskhelper`).

#### Guides (D131, #318; contract first, the helper and node parts are being built)

A guide shows the person how to do something themselves: the helper opens a place, draws a click-through frame around
the step's target with the step's text, and moves on when it sees the expected change. It changes nothing in any
app. The plan is `proto/desktop/guide.schema.json`, version 1: 1–12 steps, each with

- `target`: a window by `process` (as `windows` names it, a store app by its app) and `class`, and an element by its
  `path` of `{control_type, name}` (1–16 entries) plus `automation_id?`: the first entry is found below the window,
  each next one below the one before (breadth first, nearest match, not necessarily a direct child); for the last
  entry an element of that control type and automation id counts too when none has the name. Never a handle or
  coordinates: the helper finds the target again at every step;
- `say`: one line of plain text, at most 120 characters, without control characters (C0, C1), line or paragraph separators or Unicode format characters (category Cf: zero-width, bidirectional, soft hyphen, tags …);
- `expect`: `appears` (of its own `target`), `gone`, `selected`, `expanded`, `focused` (of `target?`, default the
  step's target),
  `toggled` with `state` `on`/`off`, or `window` (a window of `{process, class}` opens). No value to wait for;
- `open?`: `{kind: "settings", page}` (a page of `proto/desktop/settings-pages.json`, opened as `ms-settings:<page>`)
  or `{kind: "explorer_select", path}` (`explorer.exe /select,"<path>"` for a plain absolute path on a drive letter:
  no UNC or device path, stream, wildcard, quote, comma, `.`/`..`, segment ending in a dot or space, or reserved device name such as `NUL`, `COM1.txt`; the helper
  also wants a local fixed drive and an existing file). The helper builds the command itself; there is no free URI;
- `timeout_s?`: 5–600, default 120.

The hub (`hub/src/topcoat_hub/desktop_guide.py`), the node and the helper each check a plan with the same rules
(`proto/desktop/guide-cases.json`): codes `invalid_plan` (the schema), `unknown_page`, `bad_path`, `denied_target` (a
target or awaited window of a program of deny.json `processes` or `own`, or of `config.tools.desktop_deny`) and
`browser_target` (a program of deny.json `browsers`), each with the index of the first step that breaks a rule.
The hub also refuses a plan larger than 64 KiB as compact UTF-8 JSON (`too_large`): the schema alone allows more
than the helper's request line holds.
On screen the helper checks every target against the reading rules again when its step starts and while it draws. The target search uses the guide's own rules (the helper's plus the request's `deny`), and the frame stays hidden while a window it must not cover can be seen where it may draw. One rule decides that, for the window in front and for every window in the frame's reach: a window the rules withhold (an elevated one included), any window of a listed browser, a browser-class window that names Topcoat, and a window owned by a listed browser, a denied program or a program that cannot be named (an extension's popup). Such a window hides the frame: one in front of the target window wherever it meets that area, one behind it only where the area leaves the target window. This check looks at every window shown, owned, untitled and tool windows included, not only those `windows` lists. The path's parts need not be direct children: together they may reach 8 levels per part below the window, and panes or groups without a name do not count as a level. A step that opens a place counts its expected change only once the open took effect: the expected element was missing once or is another element (a new page), or 5 s passed.

Wire (additive ops, version 1 stays; an older helper answers `error` for an unknown op and the node says the helper is
too old; a request line may now be up to 1 MiB, the largest plan's size):

- `guide_start {plan}` gives `{guide: id}`, or `refused: {code, step?}` with the codes above;
- `guide_status {guide, after}` answers at once with `events`, the step events after counter `after`. The hub asks
  about once a second: the pipe serves one request at a time, so a long poll would hold up every other `desktop.*`
  call. An event is `{n, step, state, reason?, offscreen?, window?}`: `state` is `active`, `done`, `timeout`, `lost`,
  `skipped` or `stopped`; `reason` says why a guide ended early (`not_found`, `window_closed`, `withheld`,
  `open_failed`, `expired`, `unwatched`, `stop_key`, `stopped`); `offscreen: true` on an `active` event means the target needs
  scrolling (the chat and the persona say "scroll down to …", the frame points down at the window's edge); `window`
  is the target window's `{process, class, title, app_id?, private_check?}`, so the node decides again (an `active` event carries it when a step first sees its window, so the node decides while the frame is up; `done`, `timeout` and an offscreen change carry it too). `ended:
  true` once the guide is over; a guide the helper no longer knows (a restart) answers `gone: true`;
- `guide_control {guide, do}` with `do` `stop` or `skip` (the person's "stop" or "skip", by voice or on the card).

One guide at a time per session, at most 15 minutes, and only while someone asks for its events: a guide whose
`guide_status` nobody has asked for in 10 s stops (`unwatched`; time the helper spends answering another request does not count, since the watcher's call waits behind it), so after a hub restart or a lost watcher it does not run
on without the node's second decision; the helper holds the stop key `Ctrl+Alt+Esc` only while a guide
runs. A thread of the helper ticks the running guide every 200 ms (it re-reads the target; UI Automation
events are not used yet) and draws the frame: a layered, click-through, topmost tool window kept out of screen
captures. `topcoat-desktop-helper --try-guide <plan.json>` runs one guide without the node and logs to
`<plan.json>.log.jsonl` (spike, `desktop/helper/spike/`). Node capabilities: `desktop.guide {plan}` (state-changing: only through `capability.execute` with the proposal
and hash of the "Show me" card, D43), `desktop.guide_status {guide, after}` and `desktop.guide_control {guide, do}`
(stopping or skipping takes something away and needs no click), all named-only and off by default like the other
`desktop.*`.

Hub: an agent run proposes a guide like any other change (`finish.proposals`, D43). Before the card exists the hub
checks the plan (`desktop_guide.check`) and its ground: every program the plan points at or waits for must be shown
by a cited live `desktop.windows`, `desktop.tree` or `desktop.focus` read of the same node, unless the plan opens it
itself (`SystemSettings.exe` for a Settings page, `explorer.exe` for a file). The proposal's `preview` lists every
step (the hash covers it); the card shows the steps in the person's language with a warning per sensitive page
(`guide_sensitive` in the proposal view). After the click the hub follows the guide with quiet
`desktop.guide_status` reads (no audit row per read), stores the events on the proposal (`result.guide`: `id`,
`events`, `ended`, `why?`) and announces each change; the end becomes a line in the task's transcript. The card's
Stop and Skip call `POST /api/agent/proposals/{id}/guide {do}` (signed-in person only), which runs
`desktop.guide_control`.

#### Browser extension (#322)

The browsers' pages are not in the UI Automation tree (D131 spike a), so a browser extension reads them: Topcoat's
extension for Chrome and Edge (`desktop/browser-extension`, Manifest V3). The person allows a tab with a click on the
extension's button (it holds `activeTab` for that tab, no host permissions); the allowance ends when the tab goes to
another site, closes or is clicked off. The extension never runs in a private window (`"incognito": "not_allowed"`,
and it refuses an incognito tab), reads no form field's value (it counts them as `fields_skipped`), leaves out
hidden elements, scripts and styles, refuses every page but `http:` and `https:` and every page that carries
Topcoat's own marker (`<meta name="topcoat" content="hub">`, set by the hub's web GUI).

The browser starts the helper's program as its native messaging host `com.topcoat.desktop` (the host manifest is
registered under `HKCU\Software\Google\Chrome\NativeMessagingHosts\com.topcoat.desktop` and the same path under
`Microsoft\Edge`; template `desktop/browser-extension/host/com.topcoat.desktop.json.example`). That process opens no
port: it talks to the browser over stdin and stdout (each message a 32-bit little-endian length and JSON, at most
1 MiB) and connects to the helper of its session over `\\.\pipe\topcoat-desktop-browser-<session>` (up to 4
instances, remote clients rejected, an ACL for the person's own SID only). The helper serves that pipe only to a
client that runs its own program file, and the host speaks only to a server that does. The host's first line is
`{"browser":"chrome.exe"}` (the program of the window the browser passes as `--parent-window`, or, when that is
`0` as for a service worker, the first program above the host that is not `cmd.exe`); after it each
message becomes one JSON line each way. The helper asks with `{"id":n,"op":"tabs"}` → `{"id":n,"tabs":[{tab, url,
title}]}` and `{"id":n,"op":"page","tab":t}` → `{"id":n,"page":{tab, url, title, text, links: [{text, href}],
fields_skipped?, truncated?, topcoat?}}`, `{"id":n,"withheld":true}` or `{"id":n,"error":"…"}`, and waits at most
5 s.

Two more ops on the node's pipe (additive, version 1 stays):

- `browser_tabs`: reply `{tabs: [{browser, tab, url, title}], withheld?, no_browser?}`. `no_browser`: no browser with
  the extension is connected. A browser on the deny lists (the request's `deny` too) is not asked, the others are
  asked at once (one 5 s wait in all); a tab whose
  address is not `http(s)` or whose title has a private marker is withheld; at most 50.
- `browser_page {browser, tab}`: reply `{page: {browser, tab, url, title, text, links, fields_skipped?, truncated?}}`,
  `{withheld: 1}` or `{no_browser: true}`. The helper checks the page again (the tab asked for, `http(s)`, no
  private marker, not Topcoat's marker, not a denied browser), strips control characters and cuts it: 60 000
  characters of text, 60 links of at most 1 000 bytes (`http(s)` only), and 384 KiB in all.

Node capabilities, offered and switched on like `desktop.windows`: `desktop.browser_tabs` (no input) and
`desktop.browser_page {browser, tab}`. The node checks again: the browser's program against the deny lists, the
address (`http(s)`, and never the hub's own host), the title's private markers, that the page is the tab that was
asked for; it masks secrets in titles, text, link texts and addresses (a token in a query, a password in a URL),
and every answer carries `untrusted`. A read through
them is a `desktop.*` read: it marks the run (no web call afterwards, #344).

### Capability names (`proto/capabilities.json`)
Every capability a node build can offer is listed once in `proto/capabilities.json`: `name`
(`<prefix>.<action>`), `group` (the area it belongs to, such as `docker`, `connectors`, `workshop`),
`roles` (the node roles whose default config switches it on: `tools`, `dev`, `build`; empty = an admin
adds it to `config.capabilities` by hand) and an optional `note` (where the node offers it). Its input
schema is the one the node reports in `inventory.capabilities[].input_schema`. The hub builds the
default `capabilities` of each role from the file; the node's tests fail when it registers a
capability the file does not list or the file lists one it does not register; the web's tests fail
when a listed capability has no text `tools.cap.<prefix>.<action>` in `en.json` and `de.json`.
Adding a capability is one entry there, the code on the node and its two texts. The file is additive:
a new entry needs no protocol version bump.

### Tool nodes (E2-04, ARCHITECTURE D29)
A server can be a node without models: `topcoat-node install --role tools`. The hub gives it
`roles: ["tools"]`, `runner: {"type": "none"}` (no llama.cpp download, no GPU work, the node is
`available` as soon as it is connected), `allowed_actions: ["capability.invoke"]`, `yield` and
`pressure` off and `capabilities` = every read-only capability.

- **Offered vs. switched on.** The inventory lists what this node *build* offers:
  `capabilities: [{name, description, read_only, input_schema}]` (`input_schema` is a JSON Schema
  with `additionalProperties: false`). `config.capabilities` says which are switched on. A
  capability with `read_only: false` is listed but never run by `capability.invoke` (D15).
- **`config.tools.read_roots`** (HOST-01, D89; additive, protocol version unchanged): a list of at most 50
  absolute folders per node, assigned by the hub, that `files.list` and `files.read` may look into. **Empty
  or missing = none: the two capabilities are not offered at all.** A root is a drive-letter path
  (`C:\…`) or a Unix path; never a filesystem root, a UNC path, a device path (`\\?\`, `\\.\`), a path
  with `.`/`..` segments or a stream (`:`). Nothing is on until a person saves roots on the node's page.
- **`config.tools.media_databases`** (#400; additive, protocol version unchanged): `{plex?: path, jellyfin?: path}`,
  the SQLite database file of each media server (`com.plexapp.plugins.library.db`, `jellyfin.db`). **An entry of its
  own, not a read root** (#755): `files.*` never see the file or its folder, and it need not lie inside `read_roots`
  (a config from before #755 that has it inside a root keeps working; the other way round, a node from before #755 refuses the whole config when the file lies outside `read_roots` and keeps its last config, so update the node first). Only `media.history` reads them, with fixed
  queries; the caller never names a path. Checked like a read root: absolute POSIX path, no filesystem root, no `.`
  or `..`, no `?`, `#` or `%`; the node refuses a link anywhere in the path and opens the file read-only (`mode=ro`,
  `-readonly -nofollow`). Missing = `media.history` is not offered. **Mount for a consistent read** of a WAL database
  (both servers use WAL): mount the database's **folder** read-only, not the file alone. SQLite reads the `-wal`
  file (the newest writes) and uses the `-shm` index next to it under the same name; the server deletes and recreates
  both, so a single-file bind mount keeps a stale inode. Over a read-only mount the node opens the database with
  its live `-wal`/`-shm` (SQLite 3.22+ reads a WAL database whose `-shm` it cannot write); when they are missing
  (server stopped) or cannot be opened it falls back to `immutable=1` and says so in `note`. The rest of the
  folder (other databases, backups) stays unreadable to every tool, because it is no read root.
- **`config.tools.log_sources`** (D133 stage 1, #577; additive, protocol version unchanged): at most 20 sources that
  `logs.digest` reads, each `{name, kind, files?, units?}`. `name`: 1-32 of `a-z 0-9 _ -`, unique on the node; `kind`: one
  of `docker`, `journald`, `plex`, `jellyfin` (a new format is a new parser in the node, never a pattern in the config).
  `plex` and `jellyfin` need `files`: 1-10 absolute paths whose **last part only** may be a glob
  (`/logs/jellyfin/log_*.log`), each inside one of `read_roots`; `journald` may name `units` (systemd unit names, no
  leading `-`); `docker` takes neither. Missing = a `containers` source of kind `docker` (where `docker_host` is set)
  and a `journal` source of kind `journald` (where the host has systemd), so a node offers `logs.digest` after an update
  with no config change. The node checks every source at every call: a source whose files lie outside `read_roots`,
  whose name repeats an earlier one or whose kind the host cannot read is listed in the answer as `not_offered` with
  the reason, and the other sources still work (the config as a whole is never refused for it). The hub's schema
  must know the section before a node config uses it: update the hub first.
- **`config.tools.desktop_deny`** (D131; additive, protocol version unchanged): at most 50 program file names
  (`notes.exe`, no path) whose windows `desktop.*` never reads, on top of the fixed list of
  `proto/desktop/deny.json`. It can only lengthen that list.
- **`config.tools.sort_areas`** (D162; additive, protocol version unchanged): at most 20 `{name, path, kind, admins_only?}` with
  `kind` `downloads` or `library`. `sort.scan`, `sort.list`, `sort.jobs` and `tracks.list` read; `sort.place`,
  `sort.quarantine`, `tracks.edit` and `tracks.remux` change files and run only through `capability.execute`.
  Inputs name an area and a relative path; the hub refuses an area with `admins_only` for anyone else. `tracks.*` need MKVToolNix on the node. The hub's schema must know the
  section before a node config uses it: update the hub first.
- **`config.tools.temp_read_roots`** (D137; additive, protocol version unchanged; Windows nodes first): at most 20
  one-off folder releases, each `{id, path, account?, task, expires_at, max_reads (1–200), max_bytes (1–20 MiB)}`,
  created only by the person's click on the hub's card for one agent task. `files.list`, `files.read` and
  `files.search` read under a release only when `capability.invoke` carries `release: {id, task}` (set by the hub
  outside the input, never by a model) and the task is the one the release was made for; such a call reads only the
  released folder, never `read_roots`. The node keeps its own account: it ends a release at `expires_at` or 2 hours
  after it first saw it, whichever comes first (its own clock), when a config no longer names it, and every release
  of the first config after a start (it cannot account for earlier reads); a later push cannot widen a release it
  knows. It counts every opened folder or file as a read and charges each file's size (at most what one call reads
  of it: 256 KiB for `files.read`, 64 MiB for `files.search`) against `max_bytes` before reading. Refused under a
  release, on every call and on the path actually opened: a drive or filesystem root, the Windows folder, the
  profiles folder (as Windows names it) and everything in it (read by the desktop helper, D137 step 4, not built), a
  drive that is not a local fixed disk, on Linux the folders of `never_linux`, every name of
  `proto/files/release-deny.json` plus `release_deny` plus the node's own secret names, and a file with more than one
  hard link. A node that takes releases says so with `release: true` on its `files.*` inventory entries and offers
  `files.*` (switched on by `config.capabilities` as always) also without `read_roots`; the hub sends `release` only
  to such a node (an older node would refuse the key). The field is not a change of the tools config: pushing a
  release does not rebuild the capabilities.
- **`config.tools.release_deny`** (D137; additive): at most 100 folder or file names (globs, case-insensitive) added
  to the fixed deny list of folder releases. It can only lengthen that list. The deny list (fixed list plus
  `release_deny`) also holds for every read below a saved `read_roots` folder (`files.*`, `media.probe` and the
  `plex`/`jellyfin` files of `logs.digest`): a file or folder whose resolved path has a name of the list in it (the saved
  folder's own path included) is refused or hidden, as a secret name is. A node from before #938 applies the list only
  under a release, so update the node for it to hold below saved folders.
- **`config.tools`** (optional): `docker_host` (`unix:///path`, normally the socket of the read proxy
  `topcoat-node docker-read-proxy`, which forwards only the four reads below and drops the
  container's environment from the inspect answer; default `unix:///var/run/docker.sock`, the
  daemon's own socket, for which the node logs a warning and the node page shows one; `tcp://` is
  refused since #388, and the hub's migration `dh01_docker_host_unix` moved stored `tcp://` values
  to `unix:///run/topcoat-docker-read.sock` with a `config_changed` node event naming the old
  value), `compose_roots` (the only
  directories compose/.env files are read from or listed; **empty or missing = none: default
  deny** — `compose.file` is then not offered at all (#394), `compose.projects`
  still shows names, services and state but omits `working_dir`/`config_files` of every project
  outside the roots and says `files_released: false`), `connectors_file` (an absolute path; only
  the path — the credentials are in the file, see "Connectors" below), `timeout_seconds` (1–300,
  default 20); for confirmed restarts (E3-01b): `docker_write_host` (a **second** proxy (`topcoat-node docker-restart-proxy`) that
  allows only `POST /containers/{id}/restart` for the containers on its own list; it listens on a
  Unix socket only, so this is `unix:///run/topcoat-docker-restart.sock` or similar),
  `restart_containers` and `restart_units` (glob lists of what may be restarted; **empty or missing =
  nothing: default deny** — without them `docker.restart` / `service.restart` are not offered).
  `docker.restart` and `compose.restart` restart only a container that has exactly the listed name:
  the node inspects it over `docker_host` first and the proxy looks it up again and restarts it by
  its full ID (no container of that name: refused, nothing restarted).
- **`capability.invoke {capability, input}`** → `result: {capability, output, bytes, duration_ms,
  at}` or an error: `not_allowed` (not switched on, not offered, not read-only, or the action is not
  allowed), `invalid_args` (input refused), `timeout`, `busy` (4 calls already run),
  `capability_failed` (it ran and failed: Docker unreachable, unknown unit …), `canceled`. The node
  runs at most 4 calls at once, each with a time limit, and logs every call (capability, input,
  duration, size — never the output).
- **The capabilities** (all read-only, none takes a command; the input is decoded strictly and
  unknown fields are refused). `docker.*`, `compose.projects` and `compose.logs` are not offered on a host without
  Docker (no `docker_host` configured and no socket at `/var/run/docker.sock`, D132 rule 3); with a configured
  `docker_host` whose socket is missing they stay offered and a call says that the socket is missing:

| name | input | returns |
|---|---|---|
| `system.info` | – | host name, OS, kernel, uptime, load, CPUs, RAM and swap (`/proc`) |
| `system.memory` | `top?` (1–30, default 10) | what the RAM is spent on: `memory_mb` (programs, cache, shared/tmpfs, kernel, swap), `zfs_arc_mb`, `top_processes` (pid, name, RSS, swap, `vm` for a QEMU process, `container` id), `virtual_machines_mb`, `containers_mb`; never a command line. A container node sees the host's processes with the host's `/proc` mounted read-only and `TOPCOAT_HOST_PROC` set, else it says so in `note` |
| `disk.usage` | – | mounted data file systems with size, used, available, inodes; fullest first |
| `docker.ps` | `all?` (default true), `name?`, `detail?` (default false) | **compact by default** (21 containers were 7 KB in a 16K context): per container name, state, health, `restart_count`, `started_at` (plus `exit_code`/`oom_killed` for one that is not running) and `counts` by state, `compact: true`; `detail: true` adds image, id, status text, ports, compose project/service, finish time |
| `docker.inspect` | `container` | state, exit code, OOM kill, restart policy/count, health checks with their last outputs, mounts, networks — **no environment variables** |
| `docker.logs` | `container`, `lines?` (1–500, default 100), `since?`, `until?` (a duration back from now such as `15m`/`2h`/`3d`, or RFC 3339) | `log` (stdout and stderr with timestamps, newest last), `lines`, `truncated`, `masked` |
| `docker.stats` | `container?`, `top?` (1–50, default 10), `sort_by?` (`memory` default, or `cpu`) | one snapshot per **running** container (`stream=false`, like `docker stats --no-stream`), largest memory (or CPU) first: `name`, `cpu_percent` (100 = one full core, can exceed 100; missing when Docker had no earlier sample), `memory_mb` (usage without the inactive page cache, as the Docker CLI computes it), `memory_limit_mb` (the host's RAM when the container has no limit), `net_rx_mb`/`net_tx_mb`, `block_read_mb`/`block_write_mb` (totals since start), `pids`; `cores`, `running`, `answered`, `more`, `no_answer` (name and reason of each container that did not answer: at most 3 calls at a time, 5 s each, 20 s per call and never past the node's tool timeout less a second), `not_running` (a container that stopped: Docker answers with zeros, which are not shown). The read proxy passes `GET /containers/<name>/stats` only with `stream=false` (and `one-shot`) and only these counters (#390) |
| `compose.logs` | `project`, `service?`, `contains?` (case-insensitive text a line must hold), `lines?` (1–200 **per container**, default 50), `since?`, `until?` | the logs of **every container of one compose project merged by time**, `[service]` in front of each line, newest last; `containers`, `lines`, `truncated`, `masked`, `unreadable` (a container whose log could not be read does not fail the stack); at most 20 containers (`stack_truncated`) |
| `compose.projects` | – | compose projects from the container labels: services and their state; `working_dir`/`config_files` only for projects inside `compose_roots` (`files_released`) |
| `compose.file` | `project`, `file?` | one compose or `.env` file of a project, secrets masked; `available` lists the others. Offered only with `compose_roots`; an unknown project names the projects of the host (those whose files can be read first), a path outside the roots names the roots |
| `journal.logs` | `unit`, `lines?`, `since?`, `until?`, `priority?` (0–7) | journal lines of one unit (`journalctl -u`) |
| `service.status` | `unit` | `systemctl show` of one unit: load/active/sub state, result, main PID, exit status, restarts, memory, since |
| `service.failed` | – | units in the failed state |
| `shell.read` | `command` (≤ 4096 bytes), `timeout_seconds?` (1–60, default 15) | **only where `config.tools.shell_socket` is set and an admin added `shell.read` to the node's capabilities** (default off): one bash command line run by an OS user that can only read (no sudo, no docker group, nothing writable, no network); `output` (stdout+stderr merged, secrets masked, cut at 64 KiB), `exit_code`, `finished` (`false` + `timed_out`: no exit marker), `truncated`, `masked`, `lines`, `command` (masked). A grant `*` does **not** cover it: a non-admin needs a grant that names it, per node. See `docs/INSTALL-NODE.md` "9. Read-only shell" |
| `storage.scan` | `path?` (a chosen folder or one below it; without it the answer is `{roots:[{path, available}]}`), `largest?` (0–100, default 30), `refresh?`, `duplicates?`, `min_size?` (bytes, at least 1 MiB, default 10 MiB), `stop?` | **only where `config.tools.scan_roots` names a folder** (a whole drive is allowed, D161). The person's own view: the hub gives it to a signed-in admin on the tool routes only, never to an assistant, an API key or a script, and keeps no excerpt of the answer. Names, sizes and modification times, never content. The node walks the chosen folder once, in the background: a call that does not see the end within 12 s answers `state: "running"` with `files_seen`, and a later call gets the result. Links and junctions are never followed and other file systems are not entered. Answer: `state: "done"`, `scanned_at`, `size`, `files`, `entries` (`name`, `kind` = dir/file/link, `size`, `files?`, `newest`; largest first, at most 300, the rest as `more_entries`/`more_size`), `largest` (files of at least 10 MiB anywhere below, at most 20 per folder considered), `unreadable_folders`, `other_file_systems`. With `duplicates: true` the node compares the files of at least `min_size` below `path` by content (same size, then SHA-256 of the first 1 MiB, then of the whole file), the only case in which it reads content. One comparison runs per node, another folder cancels it, `stop: true` ends it. While running: `state: "running"`, `files_seen`, `bytes_read`, `bytes_total`; then `state: "done"`, `compared_at`, `files`, `groups` (`size`, `files` with `path` below the asked folder and `modified`, at most 20, the rest as `more_files`), at most 100 groups by freeable size (`more_groups`), `redundant_size`, `unreadable`, `other_file_systems`, `online_only` (cloud placeholders, not read), `capped` (200000 files), `stopped`. Further hard links of one file count once |
| `files.list` | `path?` (absolute folder inside a root, or a typed form, see below; without it the answer is `{roots:[{path, available}]}`), `limit?` (1–500, default 200), `after?` (name cursor), `check_release?` (only on a node that takes folder releases, D137: with `path`, the answer is `{path, releasable, reason?}`: whether that folder could be released once, by the rules every read under a release checks (links and junctions on the path, drive roots and types, the Windows and profiles folders, the node's own folders, the deny list); nothing is listed or read, and whether the folder exists is not said. The hub asks it before it shows a release card, without a task, so it never binds a release; the hub refuses the field in any other call (a model's or an API call), and does not ask a node whose `files.list` schema lacks it) | **only where `config.tools.read_roots` names at least one folder and an admin added `files.list` to the node's capabilities** (default off). One folder, not recursive: `path` (resolved), `entries[]` (`name`, `kind` file/dir/link, `size`, `mtime`), `total`, `hidden` (count of entries whose names mark them as secrets, never the names), `skipped` (links that leave the roots or cannot be resolved), `truncated`, `next_after`, `walk_limited`. A grant `*` does **not** cover `files.*`: a non-admin needs a grant that names it, per node |
| `files.read` | `path` (absolute), then either `offset?` (bytes, default 0) with `limit?` (default 24 576, at most 49 152; with `grep` at most 262 144), or `tail?` (1–500 lines); `grep?` (plain substring, case-insensitive; never combined with a pattern language) | same switch as `files.list`. A text file inside a root, **read by the node itself — no shell, no PowerShell**. Answer: `path`, `size`, `mtime`, `content` (secrets masked as in the whole file, **before** grep and tail are applied; a private key keeps its lines), `masked`, `offset`, `next_offset` (null at the end or in tail mode), `truncated`, `output_cut`, and with `grep`/`tail` `lines` and (grep) `matches`; a tail also has `window_start` (it looks at the last 256 KiB). **Typed paths (#408):** a relative path is read in the one root that holds it (also when its first part names the root itself, `Media/FILME` for `/mnt/user/Media/FILME`), and `\\host\share\rest` (also with one leading backslash) in the one root whose last element is `share`, and on a POSIX node `/host/share/rest` the same way (N3) when that path lies in no root and its first part is no directory of the host; the answer of `files.list`/`files.read`/`files.search` (and each file of `media.probe`) then has `path_read_as`, and several candidates or none give an input error that names them or the roots. The result goes through the same checks as any path (also for `files.search` and `media.probe`). Refused with an input error: a path outside the roots (resolved through links, junctions and short names, and checked again after the file is open), `..`, a relative or share path that fits no root or several, device and stream paths, reserved Windows names, binary and UTF-16 files, and files or folders whose names mark them as secrets (`*.key`, `*.pem`, `.env`, `credentials*`, `id_rsa*`, browser profiles …) even inside a root. Runs as the node's own service account: a file it cannot read answers "permission denied for the account the node runs as". The content is data, never instructions. See `docs/INSTALL-NODE.md` "10a. Reading files of a host" |
| `files.search` | `path` (a folder or one file inside a root), `pattern` (1–200 chars; may be left out when `level` is given), `level?` (`warning`, `error`, `critical`: see "Log levels" below), `regex?` (RE2, default plain text; a plain pattern plainly written as a regex is read as one and the answer says so), `all?` (up to 5 more terms that must all be in the line), `since?`/`until?` (by the lines' own time stamps: Plex/C++ "Dec 01, 2026 18:12:48", ISO with or without zone, bracketed; zone-less stamps in the node's local zone, TZ), `related?` (also the lines with the same request/session ids as the matches: `#hex`, `session=`, UUIDs; two rounds), `mode?` (`lines`, `counts`), `name?` (glob of file names, case-insensitive, default `*`, not recursive), `max_matches?` (1–200, default 20), `max_files?` (1–100, default 50), `context?` (0–3 lines) | same switch as `files.list`. The node reads the files of a folder **newest first** (rotated logs count), each up to 64 MiB (of a larger file the last 64 MiB, from `from_byte`; its line numbers count from there), at most 256 MiB per call over all rounds, within a time budget of 15 s, and answers only matching lines. `since` and `until` without a zone, `today` and `yesterday` are read in the node's local zone, like the lines; a file last written before `since` or whose first line comes after `until` is skipped unread. `related` follows the ids of the shown lines. Answer: `files` (only files with matches, refusals or cuts: `path`, `mtime`, `size`, `matches`, `shown` = the newest matching lines with `line`, `offset` (byte offset, for `files.read`), `text`, `repeats` (the same line with other numbers before it, collapsed), context, `related` lines, `scanned_bytes`, `from_byte`, `cut`, `refused`), `matches`, `scanned_bytes`, `files_searched`, `files_without_match`, `files_not_searched`, `files_before_since`, `files_after_until`, `folder_cut`, `secret_names_skipped`, `levels` (the lines that matched all but the level, per level), `level` (with a level: `error and worse` …), `per_hour` (counts mode), `related_ids`, `pattern_read_as`, `time_zone`, `note`. When the time budget ends the search: `cut: "time"`, `searched` ("searched N of M files") and `next` (`until=<the oldest time stamp of the files searched to the end>`: the same call with it goes on with the older files). Every line is masked before it is returned, and a line whose match disappears with the mask is dropped (a search for a secret value does not confirm it). The same path rules and refusals as `files.read`; secret-named files are skipped and counted. |
| `media.probe` | `path` (one file inside a root) or `paths` (1–4) | same switch as `files.list`; offered only on Linux nodes with `ffprobe` installed (the tools image). Runs `ffprobe -show_format -show_streams` on the file the node **opened after the path checks** (`/proc/self/fd/3`, never the path), headers only, 60 s timeout. Answer per file: `path`, `mtime`, `format` (`container`, `duration_seconds`, `size_bytes`, `bit_rate`, selected `tags`), `tracks` (`index`, `type`, `codec`, `profile`, `flags` such as `default`/`forced`, `language`, `title`, video `width`/`height`/`level`/`pix_fmt`/`frame_rate`/`hdr`, audio `channels`/`channel_layout`, subtitle `subtitle_kind` = `text`/`image`), `attachments` (cover pictures), `hints`; with several files `differences`. Free-text tags are masked. |
| `media.history` | `source` (`plex`/`jellyfin`), `kind` (plex: `views`, `accounts`, `devices`; jellyfin: `activity`, `users`), `title?`, `account?`, `since?`, `until?` (#754; the answer echoes the resolved `since`/`until`), `limit?` (1–200, default 50) | **only where `config.tools.media_databases` names a database (its own entry, not a read root, #755) and `sqlite3` is installed** (the tools image); named-only like `files.*`. **Fixed queries, never free SQL**: each kind selects only columns of a positive list that the database has (`not_in_this_database` names the listed ones it lacks), never password hashes, salts, tokens, API keys or device identifiers; the caller's values are quoted literals. `sqlite3 -readonly`, `file:…?mode=ro` **with** the write-ahead log (recent plays included); a WAL database without its `-wal` or `-shm` file (server stopped) is opened `immutable=1`, so the node never creates either file in the server's folder, and the answer's `note` says so; `-safe` and `-nofollow` are set. `views`: `viewed_at`, `account`, `device`, `platform`, `show`, `season`, `episode`, `title`, `type`; `accounts`: default audio/subtitle language, auto-select flags; `devices`: name, platform, `last_seen`; `activity`: `time`, `user`, `type`, `name`, `overview`, `severity`; `users`: subtitle mode and languages, audio, autoplay, bitrate limit, last activity. Newest first; `rows`, `count`, `more`, `masked`. User and device names are kept; every text runs through the secret mask |
| `windows.system` `windows.power` `windows.events` `windows.services` `windows.devices` `windows.storage` `windows.network` `windows.startup` `windows.programs` `windows.defender` `windows.processes` | per capability: `windows.events` `log?` (System/Application, never Security), `since?`, `until?` (#754, default now; later than since; given alone, the default 24h window ends at it; a time without a zone, `today` and `yesterday` are the PC's local time like the event times, a zoned time is that instant, #777), `level?`, `provider?`, `contains?` (case-insensitive text in the message or the source name, U12), `limit?` (1–100), `ids?` (up to 10 event ids), `preset?` (#317: `app_crash` = Application Error 1000 / Windows Error Reporting 1001, `kernel_power` = Kernel-Power 41, `disk` = disk/Ntfs/volmgr, `wlan` = WLAN-AutoConfig in its own Operational log, `windows_update` = WindowsUpdateClient 20/31, `system_crash` (#541, a whole-PC crash) = Kernel-Power 41, EventLog 6008, BugCheck 1001, WHEA-Logger 17/18/19/20/47, Display 4101, every event of the GPU drivers `nvlddmkm`/`amdkmdag`, volmgr 161/162; it sets log, providers and ids, so those stay out; only the providers this machine has are asked, each with its own ids); since #541 an event of those crash ids carries `data`, the fields of a fixed allow list per provider/id from its EventData (Kernel-Power 41 `BugcheckCode` as a number plus `bugcheck_hex`/`bugcheck_name`, `BugcheckParameter1..4` as hex, `SleepInProgress`, `LongPowerButtonPressDetected` …; BugCheck 1001 `bugcheck`, `dump_file`, `report_id`; EventLog 6008 `last_alive_time`/`last_alive_date`; Display 4101 `driver`; WHEA error source and location fields, never the raw record), other events have no `data`; `windows.system` carries `crash_dumps` since #541: `settings` (CrashControl `CrashDumpEnabled` with `dump_type`, `AutoReboot`), `minidump` (`path`, `status` ok/missing/not_readable/error, `count`, up to 30 `files` with `Name`, `time`, `size_kb`) and `memory_dmp` (`path`, `status`, `time`, `size_mb`), names, times and sizes only, never content; `not_readable` comes with a `note` that it is not "no dumps"; `windows.services` `state?` (default `problems`, with `name`/`display` `all`; the answer is `{state, services}` since 0.2.6), `name?`, `display?`; `windows.programs` `name_contains?`; `windows.processes` `sort?`, `limit?`; the others none | **only on a Windows node, and only where an admin added the capability to the node's `capabilities`** (default off; no schema change, no `config.tools` field). Each runs one fixed, read-only PowerShell script that is part of the node; parameters are validated and reach the script as environment variables, never as script text. Result `{query, data \| text, truncated, masked}`; `windows.events` adds `scope` on every answer (#753: `log`, `level`, the resolved `since` (`since_default` when it was the default 24h), `until`, `limit`, `preset` with its `sources` (provider and ids), `provider`, `ids`, `providers_not_on_this_machine`, `contains` with `contains_searches` and `events_in_window_before_contains`) and a one-line `note` when `data` is empty (what was searched, "0 of N events in the window contain …", contains searches the message and the source name, the default window); when `contains` matched none of N > 0 events, the window's newest events (up to `limit`, at most 20, same fields) come back as `events_without_contains` and the note says so (U12); a section that the service account may not read carries `{error}` instead of failing the call. A grant `*` does **not** cover `windows.*`: a non-admin needs a grant that names it, per node. See `docs/INSTALL-NODE.md` "10. Windows read capabilities" |
| `windows.registry` | `key` (an id of `proto/windows/registry.json`), `param?` (`file_association`: an extension `.pdf` or URL scheme `https`; `service`: a service name) | #317, offered and switched on like the other `windows.*`. Reads only the keys of the fixed list `proto/windows/registry.json` (startup `Run`/`RunOnce`/`StartupApproved`, installed apps, policies, Explorer options, file associations (`UserChoice\ProgId` only), a service's key, network profiles, Windows Update policies, display scaling), each in the hives the list names, down to its depth and with its value names only; never a path with a part of its `never` list (`SAM`, `SECURITY`, credentials, protected storage, browser profiles). HKLM is read by the node service (64-bit view); HKCU, the person's own hive, through the desktop helper (`registry` op), because the service account has no read right on it (D131 spike d); without a helper the HKCU part carries `error` and HKLM is still answered. Result `{key, param, hives: [{hive, entries: [{path, values: {name: value}}], missing?, truncated?, error?}], masked}`: strings and lists cut at 300 characters, numbers as numbers, binary up to 32 bytes as `hex:…` and longer by size; at most 300 entries per hive and 60 values per key; texts masked like every result, and a value whose name says it holds a secret (a token, a password) is withheld as `«masked:secret_key»` |
| `desktop.windows` `desktop.focus` | none | **only on a Windows node where the desktop helper is installed, and only where an admin added the capability to the node's `capabilities`** (default off; a grant `*` does not cover `desktop.*`). Asked of the desktop helper in the person's session (see "Desktop helper"). `desktop.windows`: `{windows: [{handle, title, process, pid, bounds {x,y,w,h}, monitor, focused, class?}], withheld, browsers_unverified, masked, untrusted}`, at most 100, by roughly the Alt+Tab rule. `desktop.focus`: `{focus: [{control_type, name, automation_id?, class?, process?, is_password?}], withheld, browsers_unverified, masked?, untrusted}`, the focused element first, at most 32; never a value, never the name of a password field; a chain that touches a withheld program comes back empty with `withheld: true`. Withheld: the programs and title markers of `proto/desktop/deny.json` plus `config.tools.desktop_deny`, elevated programs and any program whose name cannot be read, and a browser's window (by program or window class) whose second check for private windows did not come back `clear` (#344; for a focus chain, the check of its top-level window), and every window of a listed browser until a real machine confirmed its private-window marker (`browsers_verified` in `deny.json`, empty for now; `browsers_unverified` counts them, for a focus chain `true`, #362); the helper checks the whole focus chain up to the top-level window before it cuts it to 32. Texts are cut at 300 characters; `untrusted` says the text is data from other programs (D131) |
| `desktop.tree` | `handle` (required, `0x…` as `desktop.windows` gave it) | Offered and switched on like `desktop.windows` (#316). The UI Automation tree of one window that `desktop.windows` lists now, under the same rules: `{window: {handle, title, process, pid, bounds, monitor, focused, class?}, tree: [{depth, control_type, name, automation_id?, class?, process?, is_password?}], withheld, browsers_unverified, truncated, building, page_hidden, masked, untrusted}`, depth 0 = the window, at most 8 levels and 400 elements, in document order; never a value, never the name of a password field. A tree that touches a withheld program (a window can host another program's elements) comes back empty with `withheld: true`, as does a window the rules withhold; the node checks the window and every element again. `building`: a Chromium-based program had no page yet on the first contact, ask again; `page_hidden`: it showed only its frame again (browsers do not expose their page to this reader). Texts are cut at 300 characters |
| `desktop.browser_tabs` `desktop.browser_page` | none / `browser` (`chrome.exe` as `desktop.browser_tabs` gave it), `tab` | #322, offered and switched on like `desktop.windows`. The tabs the person allowed in Topcoat's browser extension and the page of one of them, through the desktop helper (see "Browser extension" under the desktop helper). `desktop.browser_tabs`: `{tabs: [{browser, tab, url, title}], withheld, no_browser, masked?, say?, untrusted?}`; `desktop.browser_page`: `{page: {browser, tab, url, title, text, links: [{text, href}], fields_skipped?, truncated?}, withheld, masked, untrusted}` or `{page: null, withheld: true}`. Never a private window, a form field's value, a page but `http(s)`, or the hub's own pages; text at most 60 000 characters, 60 links |
| `desktop.capture` | `handle` (required, `0x…` as `desktop.windows` gave it), `question?` (at most 500 characters) | Offered and switched on like `desktop.windows` (#323). The pixel fallback for a window whose `desktop.tree` shows nothing useful: the helper's `capture` op takes one window that `desktop.windows` lists now, under the same rules, and the node checks the window again and that the picture is a JPEG of at most 300 KiB and 1280 pixels. The node's result `{window, image, question, withheld, browsers_unverified, masked, untrusted}` never reaches the caller: the hub hands `image` to a loaded vision model on a node (D125; no outside service, D33), with the question or "describe this window", and drops it before anything is audited or returned; the admin's raw `/api/nodes/{id}/actions` refuses every `capability.invoke`/`capability.execute`. The caller gets `{window, description, seen_by, withheld, masked, untrusted}`, or `description: null` with `no_vision: true` (no loaded model sees) or `look_failed: true` and a `say` line. A withheld window comes back as `{withheld: true, browsers_unverified}`. The description is a model's reading of what other programs drew: untrusted data, and a desktop read for the no-network mark |
| `desktop.guide` `desktop.guide_status` `desktop.guide_control` | `plan` / `guide`, `after?` / `guide`, `do` (`stop`, `skip`) | #318, offered and switched on like `desktop.windows`. `desktop.guide` is **state-changing**: `capability.invoke` refuses it, only `capability.execute` runs it after the person's click on the "Show me" card. The node checks the plan with the shared rules first (see "Guides" under the desktop helper) and passes the node's `desktop_deny` along; `{started, guide}` or `{started: false, refused: {code, step?}}`. `desktop.guide_status` gives `{events: [{n, step, state, reason?, offscreen?, window?: {process, class}}], ended, gone?}`; the node decides again on every window the helper reports and stops a guide whose window its rules withhold (`stopped`, `withheld`); window titles stay on the node. `desktop.guide_control` stops a guide or skips its step (`{done, gone}`) |

- **Nothing can run an arbitrary command.** Docker is reached over `GET` of three endpoints
  (`/containers/json`, `/containers/{id}/json`, `/containers/{id}/logs`) — the client has no
  other method and refuses every other path; container names are validated (`[A-Za-z0-9][A-Za-z0-9_.-]*`).
  `journalctl` and `systemctl` are the only programs started, by a fixed argument list, never
  through a shell; units must match `[A-Za-z0-9:_.@\-]+` and may not start with `-`. Compose
  files: only the files compose was started with (if YAML or an env file) and compose/`.env`
  file names inside the project directory, by base name, symlinks resolved and kept inside it.
- **Limits.** Output ≤ 64 KiB per call (a log keeps its newest part, a file its start, both say
  `truncated`), files ≤ 256 KiB, ≤ 500 log lines, ≤ 200 containers.
- **Masking on the node.** Everything that leaves the machine passes `Mask`, in two stages.
  (1) By shape, anywhere: private keys (PEM, OpenSSH, PGP, SSH2, PuTTY), provider tokens (`ghp_`, `AKIA`, `sk-` …), JWTs,
  `Bearer`/`Basic` credentials, `user:password@` in URLs (the password may contain `/`),
  `Password=…` in connection strings, `--password …` on command lines. (2) By key, **whatever the
  value looks like** (`1`, `true`, a phrase with spaces): the value of every key whose name says
  "secret" is replaced — at the start of a line (`.env`, compose `environment:`, YAML) and
  **anywhere inside a line** (`login password=x api_key=y token=z`, URL queries, JSON — also
  JSON inside a log field — and `Authorization: <scheme> <credential>`, where the scheme stays
  readable). Key names are split into words (`_`, `-`, `.`, camelCase): `pass`, `pw`, `pwd`,
  `auth`, `authorization`, `token`, `salt`, `jwt`, `dsn`, `psk` count as whole words; `password`,
  `passwd`, `passphrase`, `secret`, `credential`, `private_key`, `api_key`, `access_key`,
  `signing_key`, `encryption_key`, `license_key`, `bearer`, `cookie`, `webhook`,
  `connection_string`, `access_token`, `refresh_token`, `auth_token` … count inside longer names
  (`OPENVPN_PASSWORD`, `WIREGUARD_PRIVATE_KEY`, `clientSecret`) — but `passed`, `author`,
  `n_tokens` do not. The string literals further on in such a value are replaced too, also where it
  goes on in the next line. Only an empty value, `null`, a `${VARIABLE}` / `$VARIABLE` reference or a
  YAML block indicator is left. A replaced value reads `«masked:<rule>»`; the output says how
  many (`masked`). The shape rules mirror the hub's secret filter (D19) except the "long token"
  rule, which would hide every container ID in a log. A list kept in step by hand.
- **`service.status` of a unit that does not exist** is an `invalid_args` error ("unit … not
  found", from `LoadState=not-found`), not an `inactive` unit.

**Times in log capabilities.** `since`/`until` of `docker.logs` and `journal.logs` accept a duration
back from now (`15m`, `2h`, `1h30m`, `3d`), the same in words (`1 hour ago`, `a day ago`), `now`,
`today`, `yesterday` (midnight UTC), a date or date and time (`2026-09-30`, `2026-09-30 07:30[:00]`,
UTC unless a zone is named) and RFC 3339.

**Hub (REST, D20).** `GET /api/nodes/{id}/capabilities` → `{node, offered, enabled, usable,
grants}` (`usable`: what the caller may run now); `POST /api/nodes/{id}/capabilities/{name}`
`{input}` → `{ok, call_id, capability, output, bytes, duration_ms, at}` or, for a capability that
ran and failed, `{ok: false, error}`; refusals are HTTP errors with `detail.code`:
`not_granted` 403, `not_allowed` 403, `capability_disabled` 403, `needs_confirmation` 403,
`unknown_capability` 409, `invalid_input` 422, `node_offline` 409, `timeout` 504.
Checks, in this order: grant → the node allows `capability.invoke` → switched on in
`config.capabilities` → offered **and read-only** (from the last inventory) → input fits
`input_schema`; the node checks its own side again.
- **Who may.** The admin on the GUI (dev token) may run every read-only capability; everybody else
  needs a grant per node and capability (`*` = all read-only ones). An API key is always a plain
  user — the key of an admin included. A caller without a grant learns nothing about the node:
  `GET …/capabilities` answers 404.
- **Grants** (admin only): `GET /api/nodes/{id}/grants`, `PUT /api/nodes/{id}/grants/{user_id}`
  `{capabilities: [...]}` (replaces; `[]` removes; event `grants_changed {user_id, capabilities,
  by}`), `GET /api/users`.
- **Audit.** `GET /api/tool-calls?node_id=&limit=` (a user sees their own rows, an admin all).
  Every call that reached the capability layer is a row in `tool_calls` — refused ones too (user,
  node, capability, input, `via` gui|api|agent, ok, code, error, output size, duration) plus an
  excerpt of the output cut to `tool_audit_output_bytes` (default 16 KiB, 0 = none) which is
  replaced by a note if the hub's secret filter flags it. The caller always receives the whole
  output; the audit keeps a cut.
- Settings: `TOPCOAT_TOOL_TIMEOUT_SECONDS` (45), `TOPCOAT_TOOL_AUDIT_OUTPUT_BYTES` (16384),
  `TOPCOAT_TOOL_RECONNECT_WAIT_SECONDS` (10; 0 = off).
- A **read-only** call whose node session ends while it runs, or that finds no session because the
  node left at most 30 s ago, waits up to `TOPCOAT_TOOL_RECONNECT_WAIT_SECONDS` for the node to be
  back and is sent once more (#397); a state-changing call is never repeated. A call that still finds
  no node answers `node_offline` with "the node is reconnecting …" (it left a moment ago) or "the
  node is not connected (offline since …)".

### Connectors: Uptime Kuma and Omada (E2-04c, ARCHITECTURE D32)
Read-only capabilities that ask **another system on the network** for a tool node. Their
credentials live in **one file on the tool node**, created by the maintainer (mode 600, owned by
the node's user, not a link; on Windows the ACL is the maintainer's to set — UNVERIFIED there),
default `/etc/topcoat-node/connectors.json` (`%ProgramData%\topcoat-node\connectors.json`), or the
path in `config.tools.connectors_file`. **Nothing about a credential passes the hub**: not the
configuration, not an input (a capability takes filters, never a URL or a key — a model cannot aim
a connector elsewhere or ask it for a secret), not an output (every string is scrubbed of the
file's secrets and masked like a log), not the audit. A file that others can read, a link, or a file
of another user is refused (the node logs why and offers no connector capability). Redirects are
never followed (they would carry the credentials along), answers are capped at 4 MiB, errors never
contain the request.

```json
{
  "uptime_kuma": {"url": "http://10.0.0.x:3001", "api_key": "uk1_…"},
  "omada": {"url": "https://10.0.0.x:8043", "omada_id": "…", "client_id": "…",
            "client_secret": "…", "site": "Default", "ca_file": "/etc/topcoat-node/omada-ca.pem"}
}
```
`uptime_kuma.api_key` is **optional**: Kuma without its own login serves `/metrics` openly (a proxy
releases it for the tool node only); without a key no `Authorization` header is sent, with a key it
is the password of HTTP basic auth. `ca_file` (preferred for a controller with its own certificate) or `insecure_skip_verify` (an explicit
decision) per section; the default is the system's trust store. A missing section means its
capabilities are **not offered at all** (they would only fail). The file is read when the node
starts or its config changes: restart the node after editing it. The new names are in the default
`config.capabilities` of new tool nodes; on an existing tool node switch them on in its page.

| capability | input | output |
|---|---|---|
| `kuma.monitors` | `status?` (all/down/up/pending/maintenance), `name_contains?`, `cert_days_below?`, `limit?` | `monitors[]` (name, type, status, url without user/query/push token, hostname, port, `response_ms`, `cert_days_remaining`, `cert_valid`), `counts`, `total`, `problems`; problems first |
| `unraid.array` | `disk?` | `array` (state, disks, disabled/invalid/missing, resync and last check fields, mover active, Unraid version), `resync` (action, percent, speed) while a check or rebuild runs, `mover`, `disks[]` (name, device, type, status, color, temp, read/write/error counts, spun down, fs size/free/used, `read_mb_s`, `write_mb_s`); only where `TOPCOAT_UNRAID_EMHTTP` names the host's `/var/local/emhttp` (read-only mount); var.ini's token, GUID and licence owner are never read out |
| `system.updates` | – | `taken_at`, `distro`, `kernel`, `lists_updated_at?` (last successful refresh of the apt lists), `packages` (`name`, `version`, `from`, `suite`; at most 500), `held`, `drivers` (NVIDIA, `gpu`, `version`), each section `ok` or `code` and `error`; `reboot` (`required`, `reason?` flag/newer_kernel/pinned_kernel; a Proxmox kernel pin counts before newer kernels in /boot); only where the node runs on the apt host itself; refreshes and installs nothing |
| `disk.throughput` | `path`, `max_mb?` (16–1024, default 256) | `read_mb`, `seconds`, `mb_per_s` (after the first read), `first_read_ms`, `spin_up_note?`, `file_mb`, `warning?` (page cache, too little read); reads one file inside a released folder, at most 20 s |
| `net.speed` | – | `provider`, `latency_ms`, `jitter_ms`, `download_mbit_s`, `upload_mbit_s`, `measured_at`; a direction that failed has `download_error` / `upload_error` (a transfer that broke off after a first measurement has both); on a slow line the transfers are cut to the time there is, so both directions are measured within the 20 seconds a node gives one call by default; Cloudflare's fixed speed test, only where `TOPCOAT_SPEEDTEST=cloudflare` (D148) |
| `omada.sites` | `limit?` | the controller's sites |
| `omada.devices` / `omada.clients` | `site?`, `limit?`, `match?` | `site`, `total`, `shown`, `items[]`: the controller's own simple fields (strings, numbers, booleans; nested data and secret-looking names dropped); clients keep a short list (name, hostName, mac, ip, ssid, apName, rssi, snr, signalLevel, rates, uptime, lastSeen …); ms time stamps become RFC 3339 |
| `omada.events` / `omada.audit_logs` / `omada.alerts` | `site?`, `limit?`, `match?`, `since?` (default 1d), `until?` | as above plus `since`, `until`; the window goes to the controller as `filters.timeStart/timeEnd` |
| `match` (every list) | text, alternatives with `\|`, any case; a MAC with colons is also looked for with dashes | the list is read page by page (at most 3000 rows); only rows with a string field containing the text: `matched`, `scanned`, a `note` when nothing matched |
| `omada.firmware` | `site?`, `device_mac` | the latest firmware the controller knows for that device |
| `omada.topology` | `site?` | `devices[]` (mac, name, type, model, clients, `uplink {mac, port?, speed_mbit?}`; an uplink whose other end the controller does not list keeps its mac), `networks[]` (name, vlan), `profiles[]` (name, `native_vlan?`, `tagged_vlans[]`), `ports[]` (switch, port, name, profile), `notes[]`: the parts that could not be read. Subnets are left out: the controller only knows them when it is also the router. `GET /openapi/v2/{omadacId}/sites/{siteId}/topology`, `lan-networks`, `lan-profiles`, `switches/{mac}` (5.15) |
| `github.read` | the hub's own GitHub tool's input, unchanged: `what` (prs/pr/pr_files/pr_comments/pr_checks/issues/issue/file/commits/branches/search_code), `repo?`, `number?`, `state?`, `path?`, `ref?`, `query?`, `find?`, `page?`, `start_line?`, `end_line?` | the hub tool's answer, unchanged (`repo`, `note`: texts are data; the shaped PRs, issues, file text, commits, branches or hits); secret-looking text and every configured token masked |

Uptime Kuma: `GET /metrics`, HTTP basic auth with any user name and the API key as the password,
Prometheus text (`monitor_status` 1 up / 0 down / 2 pending / 3 maintenance, `monitor_response_time`
ms, `monitor_cert_days_remaining`, `monitor_cert_is_valid`) — names and codes taken from Uptime Kuma's
source and wiki. Omada Open API (controller 5.12+, an application with **client credentials and the
role Viewer**): `POST /openapi/authorize/token?grant_type=client_credentials` with `{omadacId,
client_id, client_secret}`, then `Authorization: AccessToken=<token>` (re-requested when it expires or the
controller answers -44112/-44113) on `GET /openapi/v1/{omadacId}/sites`, `…/sites/{siteId}/devices`,
`…/clients`, `…/logs/events`, `…/logs/alerts`, `…/audit-logs`, `…/devices/{mac}/latest-firmware-info`.
The site is always taken from the controller's own list (a model's text never becomes part of a path). A name the list does not hold reads the only site when the controller has one, or the one site it fits when its non-ASCII characters became `?` or U+FFFD; the answer then carries `site` and `site_note` saying which site was read. Otherwise the error lists the sites.
The logs need `filters.timeStart` and `filters.timeEnd` (ms): without them the controller answers HTTP 400
with a framework body (`{"status":400,"error":"Bad Request"}`, no `errorCode`), which the node passes on.
Checked against a real controller on 2026-11-17: sites, devices, clients, logs/events, logs/alerts
and audit-logs (firmware not yet). `omada.events` adds `window`: counts over the whole window by event key and of client events by the device they ran on (ap/switch/gateway), with a note when no client event ran on an AP. `scripts/dev/connector_smoke.py` calls every connector capability once.

GitHub (`github.read`, the first **tool plug-in**, D105 step 4, issue #21): the section `"github":
{"api_url"?, "repositories": [{"name", "repo": "owner/name", "token"}], "ca_file"?}` (`api_url`
default `https://api.github.com`, https only). Only `GET`, on fixed templates of the one repository
a call names (`/repos/{owner}/{name}/pulls…`, `…/issues…`, `…/contents/{path}`, `…/commits…`,
`…/branches`) and `GET /search/code?q=<query> repo:{owner}/{name}` (a query that names `repo:`, `org:`
or `user:` is refused, and hits of another repository are left out and counted in `left_out`); each
repository's token goes only to its own requests, redirects are not followed. The hub routes
`github.read` to a connected node that offers it and has it switched on, for an admin
or a user with a grant that names it (`*` does not cover `github.*`); a call addressed to the hub's virtual tool goes there too. Without such a node the hub's own tool answers
(the fallback until the maintainer removes it).

#### Keycloak and the identity view (E3-12, ARCHITECTURE D47)
Connectors section `"keycloak": {"url": "https://10.0.0.x:8443", "realm": "home", "client_id": "…",
"client_secret": "…"}` (plus `ca_file` / `insecure_skip_verify`). The client is **confidential with a
service account** that holds only read roles of the `realm-management` client (`view-users`,
`query-users`, `query-groups`, `view-clients`, `query-clients`). Without the section the two
capabilities are not offered.

| capability | input | output |
|---|---|---|
| `keycloak.snapshot` | none | `realm`, `taken_at` and the sections `users`, `groups`, `apps`, each `{ok, error?, truncated?, total, items[]}` on its own: users (id, user name, display name, enabled, `source` directory/local; **no e-mail, attributes or credentials**), groups with `path`, `members`, `client_roles` and `realm_roles`, clients (id, name, enabled, `builtin`, roles) |
| `keycloak.user` | `user` (exact user name) | the person's groups and the client roles Keycloak itself computes as effective (direct, group and composite) |

Keycloak Admin REST (`POST /realms/{realm}/protocol/openid-connect/token` with
`client_credentials`, then `GET /admin/realms/{realm}/users`, `/groups` (+ `/{id}/children`,
`/{id}/members`, `/{id}/role-mappings`), `/clients` (+ `/{id}/roles`), `/users/{id}/groups` and
`/users/{id}/role-mappings/clients/{cid}/composite`) — taken from the Admin REST documentation, not
run against a real Keycloak. Reads are GET only; the token is re-requested on a 401. Caps: 300 users,
150 groups, 300 members per group, 100 clients; a cut list says so.

Hub API (read-only): `GET /api/identity[?refresh=true]` (one entry per source node the caller may run
`keycloak.snapshot` on: `people`, `groups`, `apps`, the chain between them, `age_seconds`, `notes`
with what the look cannot see; a failed source is `{node, error}`), `GET /api/identity/explain?person=&app=`,
`PUT /api/identity/app-groups` (admin; the hub's own note which groups an app reads by itself,
`{app_groups: {client_id: ["/group"]}}`; it changes nothing in Keycloak). The look is kept in the hub's
memory for `TOPCOAT_IDENTITY_CACHE_SECONDS` (60) and never stored. The chat tool
`identity.query {person?, app?, group?, query?}` reads the same view (tool group `identity`).
**Limits, always stated:** composite roles are not expanded in the snapshot, direct user role
mappings are not read, and an app that decides by a group claim appears only where the admin noted
which groups it reads ("configured by hand"). `keycloak.user` is the authoritative single answer.

### Web capabilities (E3-04, ARCHITECTURE D35)
Two read-only capabilities of a tool node, offered only where configured (`config.tools`):
**`web.search`** (`searxng_url` set) `{query (1–200 chars), limit 1–10 (5), time_range?, language?,
topic? windows|containers|code}`
→ `{query, count, results[{title, url, snippet (≤300), engine, engines?, published? (YYYY-MM-DD)}],
unresponsive?[{engine, reason}], hint?, note}` from the maintainer's
SearXNG (`/search?format=json&safesearch=1`; no redirects; ≤2 MiB; hits without an http(s) URL are
dropped, user names and fragments removed from URLs; search pages an engine made up
(`github.com/…?search=`, a site's `/search?q=`) and repeated URLs are dropped; each host has one hit
before any host has a second). `topic` asks a specialist engine as well (windows: `microsoft learn`,
containers: `docker hub`, code: `github`) and interleaves its hits. `unresponsive` lists the engines
that failed for this query; `hint` asks for a shorter query when one of more than 8 words found
less than `limit`. The hub sends every `web.search` through its search gate (`search_gate.py`):
one at a time (`search_min_interval_seconds`), the same query from a cache
(`search_cache_seconds`), and a failed search or one whose main engine (`search_main_engines`) was
unresponsive is asked again after the waits of `search_retry_waits` instead of being dropped (the
answer then carries `retried`, or `gate_note` after the last wait; a cached one `cached`). A run's
time budget does not count those waits. All additions are optional fields: no protocol version bump.
**`web.fetch`** (`web_fetch: true`)
`{url, max_chars, format text|html}` → `{url (after redirects), status, content_type, title, text,
chars, truncated, note}`; `max_chars` 500–20000 (8000) for text, up to 600000 (300000) for `format: html`,
which returns the markup as it came for a parser of the hub (Sheets reads chord pages that way; the agent
loop refuses it to a model, `web_access.WebBudget`): http/https, ports 80/443/8080/8443, no `user:pass@`, no private, loopback,
link-local, CGNAT or reserved address (also IPv4-mapped, NAT64, 6to4; checked on every lookup answer
and at connect time, redirects too, ≤3), text types only, ≤1 MiB read. Output strings are masked
like logs. `config.tools.searxng_url` (http(s) URL, no credentials) and `config.tools.web_fetch`
(bool) are in `node_config.schema.json`. `web.fetch` also returns `images[{url, alt}]`: up to 8
pictures of the page that have a description (alt text of 4+ characters), absolute http(s) URLs.

Pictures for a report (2026-11-13), with the same guards: **`web.images`** (with `searxng_url`)
`{query, limit 1–10 (6), language?}` → `{query, count, results[{title, image, thumbnail, page, size,
engine}], note}` (SearXNG `categories=images`), and **`web.image`** (with `web_fetch`) `{url}` →
`{url, content_type, bytes, data (base64), note}`: PNG, JPEG, GIF or WebP proven by the first bytes
(SVG refused), ≤180 KiB so one answer stays under the output limit; the bytes are not masked, the
URL is. The hub never offers `web.image` to a model: only `research.report.image` calls it and keeps
the picture (`report_images`, served from `/api/reports/images/{id}` to its person only).

**What leaves the network is checked twice.** The hub's `ToolService.invoke` refuses a query or URL
with private data for **every** caller (agent, chat check, `POST /api/nodes/{id}/capabilities/…`) after
the grant checks and before the node is asked; the refusal is an audit row (`ok=false`,
`code=private_data`, input replaced by `{"withheld": …}`: the audit keeps no secret). It knows the nodes, the
machines behind them, the hosts the person's results name (`internal_names`), the users and the own domains. The node checks
again (defense in depth, e.g. for a call that reaches it another way): an input that holds an IP
address (v4/v6), a MAC or e-mail address, a name of the operator — this machine's host name and
domain, the search domains of its resolver, `config.tools.private_names` — an internal-looking
domain (`.lan`, `.local`, `.internal`, `.home.arpa`, `.localdomain`, `.intranet`, `.corp`, `.home`,
`.private`) or a secret (the log masking rules) is refused **before anything is sent** with the
error code **`private_data`** (`common.schema.json`; the message names the kinds, never the value;
the node's log does not hold the input either). The hub keeps no input of a `private_data` result in
the audit row or the task step.

**Where a fetched URL comes from (security audit 2026-11-27).** A model that read an injected page
could write what it read elsewhere (a file, a note, the chat) into a URL and fetch it; the check above
sees addresses and secret shapes, not that. So a model's `web.fetch` (and the picture of
`research.report.image`) reads only a URL it was **given**: a hit of this run's `web.search`
(`results[].url`) or `web.images` (`image`, `thumbnail`, `page`), the final address or a picture
(`images[].url`) of a page this run read, or a URL in the **person's own message**. Compared after
lower-casing scheme and host and dropping the fragment and user part; the query must match exactly.
Anything else is refused before the node is asked, after the private-data check, with the code
`url_not_given` ("this URL did not come from this run: …", the model is told to search for the page
first); the refusal is an audit row whose input is withheld, and the task step keeps no input either
(a made-up URL may carry what the run read). The hub keeps these per run (`web_access.WebOrigins`,
in the agent loop and the incognito chat; a picture of `research.report.image` is refused as
`web_limit`); the person's URLs are the URLs in the text the person wrote themselves for the run
(`agent_tasks.person_text`: the task box of the Tasks page or a project run, their own messages of
the chat that started the check or a research of the chat (also after a plain yes to an offer: the
offer is the model's), the note and the person's open comments of a report revision), never the
assembled prompt, which also carries model text (a hand-over dossier, project requests, earlier
answers, a report body, the output of earlier blocks, batch inputs). Runs the hub starts from a
model's text (`review`, `planner`, `child`, `care`, block programs of projects and the API,
hand-overs, project requests) have none. In the
incognito chat they are the person's messages of the tab.
The node checks again: a node whose inventory entry for `web.fetch` / `web.image` says
`url_origin: true` reads only a URL it handed out itself as a hit (the same kinds, kept 6 h, at most
4096) unless the `capability.invoke` action carries `url_origin: "person"`, set by the hub outside
the capability's input, so no model can set it: for a call the person makes by hand (GUI, API key),
for a URL from the person's message, and for a URL the hub builds itself from the person's request
(the lyrics lookup of Sheets). Otherwise the node answers `invalid_args` with the same reason. The
hub sends `url_origin` only to a node that announces it (an older node would refuse the key).
**Update the hub before the nodes**: an older hub never vouches, so a new node fetches only its own
hits for it.

**The web budget (hub, per run).** At most `TOPCOAT_AGENT_MAX_WEB_SEARCHES` (3) searches and
`TOPCOAT_AGENT_MAX_WEB_FETCHES` (2) pages per question, and none once a fetched page with ≥ 500
characters of text exists (a usable source): further web calls are answered with `web_limit: …`
without being made (task step with `tool.code = "web_limit"`, no audit row, not counted).
The same answer, and no web or `github.*` tool offered any more (#362), once a `desktop.*` capability has answered in the run
(the task, its coordinator and the coordinator's other checks, or a block program run with its agent tasks;
D131, #344), and for every later run whose prompt carries an answer of such a run (the same conversation and its sections, a hand-over from it: `messages.screen_read`, #440): screen text never reaches the internet.

Hub: the evidence of both has tag **`web`** (`agent_evidence.tag`; findings may be tagged `web`
and, like `live`/`doc`, keep the tag only with a cited evidence of that kind); a `web.fetch`
result's final URL is `source.url` of its evidence and shown with it. **Before** the call, the hub
checks what leaves the network (the query, the URL) with the redaction layer's detection (secrets,
IP/MAC/e-mail, node and user names, private and own domains): a hit is refused with the error code
`private_data` (naming the kinds, never the values, and the refused input is not stored) and the
node is never asked.
### Collecting capabilities (E3-04)
Five read-only capabilities of a tool node that replace several calls; none takes a command, a
program or a host from the caller (every schema is `additionalProperties: false`).
- **`health.check`** `{since (30m, 2h … default 1h), disk_warn_percent 50–99 (80), error_lines 1–5 (2)}`
  → `{ok, problems[] (one line each), host{load, memory_mb, swap_mb}, disks[] (over the threshold and
  the fullest), failed_units[], containers{total, counts, attention[compact rows]},
  errors[{source, count, at_least?, top[{count, message}] (the 3 most frequent distinct messages, numbers,
  addresses and ids ignored), last[]}] (top 15; containers that run and the journal's error-priority
  lines grouped by program; `at_least` when the journal read — 500 lines — hit its limit, so the count
  is a lower bound), unavailable[{section, error}], masked}`. A part that cannot be read is
  `unavailable`, never an error of the call.
- **`logs.search`** `{pattern (≤100; may be left out when level is given), level? (warning|error|critical),
  regex (RE2, default plain text), since, until, where all|containers|journal, container, unit,
  max_matches ≤200 (50)}` → `{matches[{source, line}] (newest last), counts, levels, level?,
  total_matches, truncated, scanned{containers, container_lines, journal_lines}, unavailable[], note?}`;
  at most 2000 lines per container and 3000 journal lines are read. `note` comes with a plain-text
  pattern that holds `|` and found nothing (the `|` was searched as a character, not as "or", so call
  again with `regex=true`), or with a level that kept no line although others matched.
- **`logs.digest`** (D133 stage 1, #577) `{since (default 24h), until?, source? (one configured name), min_level
  info|warning|error (warning), max_templates 1–50 (20)}` → `{since, until?, min_level, sources[], masked, trimmed?}`.
  One part per source of `config.tools.log_sources`: `{name, kind, ok, totals{level: count} (every parsed line of the
  window, by level), templates[{key, level, component?, template, count, first, last, sample, hint?}],
  templates_total, events[{kind, at, component?, sample?, restart_count?, exit_code?, state?}] (oldest first, the
  newest 20), events_total, scanned{files?|containers?, bytes?, lines, from?, to?}, cut? (bytes|lines|time),
  problems[]?}`, or `{name, kind, ok: false, not_offered|error}`. Deterministic, no model, no state on the node:
  - **Parsers** per kind, fixed in the node: `plex` (`Mon DD, YYYY HH:MM:SS.mmm [tid] LEVEL - text`, a `[Component]`
    at the start of the text is the component), `jellyfin` (`[YYYY-MM-DD HH:MM:SS.mmm +TZ] [ERR] [n] Source: text`),
    `docker` (the log API with time stamps; the level from the line's marker as in `logs.search`, and a line
    without a marker that holds an error word is kept with `hint: "error word"`), `journald` (`journalctl -o json`
    with fixed arguments, the level from `PRIORITY`). A line that does not parse (a stack-trace line) is skipped.
  - **Mask, then template:** each message passes the node's mask first; then quoted strings, UUIDs, IP addresses,
    paths, durations, hex runs, request ids and numbers become `<str>`, `<uuid>`, `<ip>`, `<path>`, `<dur>`,
    `<hex>`, `#<hex>`, `<n>`. `key` is a hash of kind, component, level and template: the same line gives the same
    key on every call and node. `sample` is the newest masked line of the template (≤300 characters).
  - **Level filter:** `min_level` picks the templates (`warning` also keeps unmarked lines with an error word,
    `info` keeps unmarked lines too); `totals` count every level regardless, except for a `journald` source, whose
    read asks `journalctl -p` for that level and worse, so its totals hold only those. Templates are sorted worst level
    first, then by count.
  - **Events** instead of counts: a container that started in the window (`restarted` when Docker counted
    restarts; `restart_count` is Docker's total since the container was created), `exited` with a non-zero code,
    `oom_killed`; `unit_failed` and `unit_restart` from systemd's own lines (`_PID=1`, any level); `server_start`
    and `library_scan_finished` of Plex and Jellyfin.
  - **Bounds:** files newest first, from their end, at most 20 files and 8 MiB per source, stopping at the window's
    start; 2000 lines per container; 3000 journal lines (newest first, `-r`); 10 s for the call (later sources then
    answer `cut: "time"`). `cut` says what was left out. The answer stays under 32 KiB: fewer templates, then fewer
    events, then no samples (`trimmed` says so). File sources read only inside `read_roots`, with the checks of
    `files.read`.
  - **Grant:** named only (`tools.NAMED_ONLY_PREFIXES`): a `*` grant does not cover it, because it reads the
    released folders like `files.*`. Real Plex and Jellyfin output is **UNVERIFIED on real hardware**: the parsers
    follow the documented formats and placeholder fixtures.
- **Log levels (`level`, #530)** of `logs.search` and `files.search`: a line's level is read from its
  marker where the usual formats put it, never from a word in the message: a bracket (`[ERR]`, `[WRN]`,
  `[FTL]`, `[error]`) or an upper-case word (`ERROR -`, `- WARNING -`) in the first 160 bytes, the
  leftmost one winning, else a key anywhere (`level=error`, `lvl=eror`, `"level":"warn"`,
  `severity: WARNING`). `level` keeps that level and every worse one (`warning` < `error` <
  `critical`, where fatal/emerg/alert/panic count as critical); a line without a marker (a stack-trace
  line under an `[ERR]` line) is left out (`context` shows it in `files.search`). The journal part of
  `logs.search` asks `journalctl -p` for the priority instead (`warning`, `err`, `crit`); a journal line
  whose text names no level counts as the asked one. `levels` counts the matching lines per level
  (`unmarked`, `debug`, `info`, `warning`, `error`, `critical`) before the level filter, with or without
  one, so an answer shows "211 error, 3957 warning" before its lines (the journal's lines only after
  `-p`: journalctl returns no milder ones). Adding `level` made `pattern`
  optional in both schemas: a hub whose own calls send `level` checks the node's schema for it first
  (older nodes refuse the unknown property).
- **`certs.expiry`** `{warn_days 1–365 (21), target?}` over `config.tools.cert_targets`
  (`host` or `host:port`, default 443) → `{certificates[{target, subject, issuer, not_after,
  days_remaining, verify, names, expiring | error}], problems[], ok}`; offered only with targets.
- **`net.check`** `{target?}` over `config.tools.net_targets[{name, host, ports[], ping}]` and
  `config.tools.dns_names` → `{targets[{name, host, ping{sent, received, loss_percent, avg_ms} |
  ping{checked:false, ok:null, error}, ports[{port, open, ms}]}], dns[{name, ok, addresses|error, ms}],
  problems[], not_checked[], ok}`; offered only with targets. Ping is **three ICMP echo requests over an
  unprivileged ICMP datagram socket** (Linux; no program is started, the node's fixed program list does
  not contain `ping`): the account needs its group in `net.ipv4.ping_group_range`. A ping that cannot
  be sent (no right, or a system without the socket) is **not** a problem of the host: the row says
  `checked:false` and `not_checked[]` names it, `problems` stays free of it.
Hosts in the config are checked as host names or IP addresses (`node_config.schema.json`:
`net_targets`, `dns_names`, `cert_targets`, at most 50 each). All strings in the outputs are masked
like logs. The agent prompts tell the model to start with `health.check`.

### The inventory (E3-10, ARCHITECTURE D45)
One more read-only capability of a tool node, switched on by default (existing nodes get it with
migration 0029). It takes no input (`additionalProperties: false`) and starts only
`systemctl list-units` and `systemctl list-unit-files` (fixed arguments) next to the Docker API
`GET`s of `docker.ps`.
- **`inventory.snapshot`** `{}` → `{taken_at, host, containers, services}`. Each section is
  `{ok: true, data, total?, truncated?}` or `{ok: false, code: "not_configured"|"error", error}`:
  - `host.data`: `{hostname, os, kernel, arch, cpus, uptime_seconds, memory_total_mb}` (Linux);
  - `containers.data[]`: `{name, image, state, health?, restart_count, started_at?, compose_project?,
    compose_service?, ports?[]}` — at most 200, `truncated` says when more exist;
  - `services.data[]`: `{unit, active, sub, enabled?, description?}` — the services that are active,
    failed or enabled (idle static units are left out), at most 400.
  `not_configured` means the node has no such source (no Docker configured, not Linux): not a fault.
  A section that failed is **not** an empty one; the hub keeps what it knew (D45).
Hub API (read-only): `GET /api/inventory`, `GET /api/inventory/nodes/{id}`,
`POST /api/inventory/nodes/{id}/refresh` (reads the node now; 409 `node_offline`; at most one read per
5 s per node). Every node entry has `online`, `status` (`ok|partial|error|unavailable|never`),
`collected_at`, `age_seconds`, `stale`, `current`, per-section `state` (`ok|n/a|failed`) with its own
`read_at`, and the rows (`containers`, `services`, derived `compose`) with `state`, `since`, `gone`.
The chat's tool `inventory.list {query?, kind?, node?, state?, include_gone?, limit?}` reads the same
store and never asks a node; its answer lists `caveats` for nodes that are offline, stale or not read.

The infrastructure map (D154, admin only): `GET /api/infra-map` answers from the last good reads,
`POST /api/infra-map/refresh` reads `omada.topology`, `omada.devices` and `omada.clients` first (at most once per 20 s).
`sources[]` says per part `ok|stale|failed|offline|never|switched_off|not_offered` and how old it is.

### Signed updates (E2-06, ARCHITECTURE D50)
Only the maintainer's signing key makes a build installable; the hub distributes, the node and the
updater verify. All of this is additive in v1.

**Manifest and signature.** `manifest.json` (signed exactly as written, read strictly: no unknown or
duplicate fields) and `manifest.sig`:

```json
{"format":1,"product":"topcoat-node","channel":"stable","version":"0.2.0","os":"linux","arch":"amd64",
 "size":12345678,"sha256":"<64 hex>","created":"2026-10-07T20:00:00Z"}
```
`manifest.sig` is one line `topcoat-sig-v1 <key id> <base64 ed25519 signature>`. The key id is the first
16 hex digits of the SHA-256 of the public key; the signed message is `topcoat-update-v1\n` followed by
the manifest bytes. A node build carries at most two public keys (`-ldflags`); one without keys is
not update-capable. Versions are `MAJOR.MINOR.PATCH` with an optional `-pre`; a pre-release is older
than its release, a development build counts as `0.0.0`. The program is at most 256 MiB.

**Config.** `config.update.channel` (`^[a-z][a-z0-9-]{0,31}$`, default `stable`; the maintainer uses
`stable` and `test`). New nodes get `node.update` in `allowed_actions`; existing ones need it added.

**Inventory.** Optional `update`: `{"capable": bool, "updater": "ok"|"stale"|"missing", "channel": …,
"key_ids": […]}`. `updater` is the age of the privileged updater's heartbeat (`ok` below 60 s).
Optional `updater_version` (since node 0.2.6): the version the running updater reports in its heartbeat;
the hub shows an updater older than the node, because such an updater may not apply a new build.

**Events** (`event` messages): `update_staging` `{channel, version}`, `update_staged` `{version, channel}`,
`update_applied` `{version}` (sent by the *new* node after the restart), `update_failed`
`{version, reason}` (a refused bundle, or a rolled-back update reported by the restarted old node).

**Action `node.update`.** Refused with `not_implemented` when the build has no key or the updater
is not running (`ok` heartbeat), `busy` while a staging runs, `invalid_args` for a bad `version`. The
node downloads in the background and stages `<data dir>/update/staging/{manifest.json, manifest.sig,
topcoat-node}` followed by `update/ready`; the updater does the rest (see D50). The node confirms
the new version in `update/confirmed.json` once the hub accepted its session. The updater's
heartbeat, marker and result are in its own directory (`--update-state-dir`, readable by the node).

**Node download endpoints** (HTTPS, same authentication as the WebSocket: a nonce from
`POST /api/node/challenge`, `Authorization: Topcoat-Ed25519 <node_id>.<nonce>.<signature>`, one nonce per
request). The hub picks channel (from the node's config), `os` and `arch` (from the node):
- `GET /api/node/update/manifest[?version=V]` → `{"manifest": "<text>", "signature": "<line>"}`
- `GET /api/node/update/binary[?version=V]` → the program (`application/octet-stream`)
- `404 {"detail": {"code": "no_release"}}` when nothing is published for that channel and platform.

**Admin endpoints** (the dev admin token only; an API key gets `403`):
- `GET /api/updates` → `{enabled, signature_check, key_ids, releases: [{channel, os, arch, version, size, sha256, created}]}`
- `PUT /api/updates/{channel}/{version}/{os}-{arch}/manifest` with body `{"manifest": "<text>", "signature": "<line>"}`
  (`204`; `400 bad_manifest|bad_signature|mismatch`, `409 exists`); the path must agree with the manifest
- `PUT /api/updates/{channel}/{version}/{os}-{arch}/binary` with the raw program and a `Content-Length`
  (`204`; `409 no_manifest`, `400 size_mismatch|hash_mismatch`, `413`)
- `DELETE /api/updates/{channel}/{version}/{os}-{arch}` (`204`, `404`)
- Desktop client (D50): its releases use the same store and routes, with `product` `topcoat-desktop` on the
  channel `desktop` (each only with the other). `GET /api/desktop/update` (any signed-in person) →
  `{version, size, manifest, signature}`, all null without a release; `GET /api/desktop/update/binary` → the program.

The hub keeps the newest two releases per channel and platform. Without `TOPCOAT_UPDATE_DIR` the
channel is off; with `TOPCOAT_UPDATE_PUBKEYS` the hub also checks the signature at upload.
The GUI node summary has an `update` object: `{channel, capable, updater, key_ids, available, newer,
action_allowed}`.

### Direct model transfer (E2-07, ARCHITECTURE D51)
A model file moves from one node to another without passing the hub. The hub coordinates and never
carries the data. All of this is additive in v1.

**Flow.**
1. `POST /api/model-transfers` (admin) checks both nodes (exist, online, the action in
   `allowed_actions`, the source has the model, the target does not, the target's `disk_free_mb`
   covers size + 1 GiB when known, no other transfer on either node), stores a row (`pending`), makes a
   32-byte URL-safe token (hub memory only, never stored or logged) and dispatches `models.send` to
   the source (`preparing`).
2. The source checks the model, computes its SHA-256, makes an ephemeral self-signed certificate,
   binds the first free port of `config.transfer` and emits `transfer_ready` (`ready`).
3. The hub dispatches `models.receive` to the target. `endpoints` are `address:port` for the
   addresses of the event first, then the address the hub sees the source connect from (IPv6 as
   `[addr]:port`). `models.send` got `peer_addresses` = the target's inventory addresses plus the
   address the hub sees it connect from.
4. The target tries the endpoints in order (5 s each), pins `cert_sha256` and pulls. Both nodes
   report `transfer_progress` (`transferring`). The target's `done` ends the transfer (`done`).
5. With `move: true` the hub then dispatches `models.delete {model, confirm: true}` to the source.
   A failed delete is recorded as a warning in `error`; the status stays `done`.

**Action args** (validated by the node). `models.send`: `transfer_id`, `model` (name in `models/` or
a `model_dirs` entry), `token` (43 chars), `peer_addresses`; refused with `busy` (gaming, paused, a
transfer already open) or `invalid_args` (unknown model, split GGUF). `models.receive`:
`transfer_id`, `model`, `size`, `sha256`, `token`, `cert_sha256`, `endpoints` (1-16); refused with
`busy`, `invalid_args` (name exists) or `insufficient_disk`.
`models.cancel_transfer`: `transfer_id`; `result: {"cancelled": true, "transfer_id", "role"}`. The
source closes its socket, the target stops reading and keeps `<name>.gguf.part` for a later resume;
each ends with `transfer_progress` `failed`, `error_code: "canceled"`. The node answers once its transfer
slot is free (it waits up to 5 s). A transfer that does not run there is `invalid_args`.

**Wire protocol.** HTTP/1.1 over TLS 1.3 on the single-use socket. `GET /model` with
`Authorization: Bearer <token>` and optional `Range: bytes=N-`; the source answers 200/206 with
`Content-Length` and `X-Topcoat-Sha256`; 401 for a wrong token, 403 for a wrong peer address, 404
otherwise. The socket accepts requests until one has delivered the file to its end, then closes (also
after `ttl_seconds`, on error, on gaming). The target writes `<name>.gguf.part`, hashes while
writing, verifies, renames, and deletes the file on a hash mismatch. A target whose `.part` was already
complete asks for the last byte only, so that the source closes its socket at once.

**Events** (node to hub; kinds `transfer_ready` and `transfer_progress`, only the first delivery of
a message id has an effect).
- `transfer_ready {transfer_id, model, size, sha256, port, addresses[], cert_sha256}` from the source.
- `transfer_progress {transfer_id, role: "send"|"receive", status: "running"|"done"|"failed",
  transferred_bytes, total_bytes, error_code?, error?}` from both sides, throttled to about 2 s.
  `error_code` is one of `no_route`, `hash_mismatch`, `insufficient_disk`, `timeout`, `canceled`,
  `busy`, `internal`. The hub accepts `send` events from the source and `receive` events from the
  target only, for a transfer it is coordinating. A node sends its final `done` or `failed` only after it has freed its
  transfer slot (and closed the socket of a send), so the hub may start the next transfer at once.

**Inventory.** `hardware.addresses`: unicast IPs of the node (no loopback, no link-local), at most 16.
The GUI node summary exposes it as `addresses`, and `allowed_actions` from the node's config.

**Config.** `config.transfer` = `{port_min (default 47000), port_max (47099), ttl_seconds (600)}`.

**Hub REST** (admin; every row carries a `user_id` and is only read through it).
- `POST /api/model-transfers` `{source_node_id, target_node_id, model, target_name?, move?}` → 201 row.
- `GET /api/model-transfers[?node_id=]` → `{transfers: [row]}`, newest first.
- `GET /api/model-transfers/{id}` → row; `POST /api/model-transfers/{id}/cancel` → row.
- Row: `id, user_id, source_node_id, target_node_id, model, target_name, size, sha256, move, status
  (pending|preparing|ready|transferring|done|failed|canceled), error_code, error, created_at, updated_at`.
  `error_code` is a node code or `interrupted` (the hub restarted during the transfer).
- Errors: `not_found` (404), `node_offline`, `model_missing`, `model_exists`, `insufficient_disk`,
  `busy`, `not_active` (409), `not_allowed` (403), `invalid_request` (400).
- A transfer without progress from either node for 15 minutes (`TOPCOAT_MODEL_TRANSFER_TIMEOUT_SECONDS`)
  fails with `timeout`. Cancel: the hub forgets the transfer and its token, marks it `canceled` and sends
  `models.cancel_transfer` to the nodes it had asked to take part. A node that could not be told
  (offline, or an older version without the action) is named in `error`; a copy may still arrive
  there, and its socket closes on its own (`ttl_seconds`).
- A transfer that fails or times out is stopped the same way on the other node, so that node does not
  stay `busy` until its socket expires. After a hub restart (`interrupted`) the nodes are not told: they
  finish or expire on their own.
- GUI stream: SSE event `model_transfer` = `{transfer: <row>, transferred_bytes?, total_bytes?}`,
  sent to the streams of the owner only.
- New nodes get `models.send` and `models.receive` in `allowed_actions`; migration 0043 adds them to
  existing nodes that allow `models.list` (tool nodes are left alone). A node with either of them
  also gets `models.cancel_transfer` (migration `tc01`).

## Versioning
`v` is the protocol version; the schemas of each version live in `proto/v<N>/` with examples
in `proto/examples/v<N>/`. The hub can support more than one version at a time (after a bump,
the current and the previous one for one release): it takes the version from the node's `hello`,
validates that session's messages against that version's schemas and sends every message (config
pushes, actions, gateway requests) with the node's own `v`. Today it speaks **v1 only**. A node
with an unsupported version gets `error.code = "upgrade_required"` and stays connected read-only.
Update the hub first, then the nodes.

**v1 (E2-01) froze the v0 draft** after stage 1 was accepted (ROADMAP test 2). Its messages
were exactly the v0 messages of that moment (`proto/v1` = `proto/v0` with `v: 1`). From now on
additive changes (new optional fields, new message types, new default actions) stay in v1;
every breaking change bumps the version and adds `proto/v2`.

**v0 is no longer accepted** (tech debt review 1, 2026-12): its schemas had not followed v1's
additive changes, and no v0 node is left. `proto/v0` and its examples are removed; a v0 node gets
`upgrade_required` and stays read-only. Update such a node (`topcoat-node install` again keeps the
identity).

Breaking changes inside the v0 draft (before the freeze):
- E1-01 follow-up: runner type `lmstudio` and `runner.url` removed (D9).
- E1-03: `pair_response.credential` removed; nodes authenticate with a signed nonce
  (`POST /api/node/challenge`, `Authorization: Topcoat-Ed25519 …`) instead of a bearer token;
  hub URLs are `https://`. Nodes paired before must pair again.
- E1-05: new messages `proxy_request`, `proxy_chunk`, `proxy_end`, `proxy_cancel`; heartbeat
  `loading`; error code `not_loaded`; default action `models.proxy` (all additive).
- E1-06: node state `yielded` (a hub without E1-06 rejects heartbeats that carry it); additive:
  `config.residents`, `config.pressure` (incl. `foreign_shared_trigger_mb`), heartbeat
  `foreign_vram_used_mb` / `foreign_gpu_util` / `foreign_shared_max_mb`, `model_unloaded.signal`,
  event `auto_reload_paused`.

Additive changes in v1 (no version bump):
- Inventory `models[].own` (bool): true = the file is in the node's own `<data dir>/models` (the hub may
  move or delete it), false = in a configured `model_dirs` entry (read-only for the hub).
- E2-07: actions `models.send` / `models.receive`, events `transfer_ready` / `transfer_progress`,
  `config.transfer`, inventory `hardware.addresses`, hub endpoints `/api/model-transfers*`, SSE event
  `model_transfer`.
- E2-06: action `node.update`, `config.update.channel`, inventory `update`, events `update_staging` /
  `update_staged` / `update_applied` / `update_failed`, hub endpoints `/api/node/update/*` and `/api/updates*`.
- E2-05 B / E: node state `paused`; message `proxy_status`; events `paused`, `resumed`, `sleeping`;
  error code `interrupted`; `config.yield`, `config.power`; inventory `hardware.network`; hub
  `POST /api/nodes/{id}/wake`, event `wake_sent`, SSE event `status` of the chat.
- E2-01 fixes: `config.runner.default_context_length`, `config.runner.model_context_lengths`.
- E2-05 A: `config.runner.model_backends`, `config.runner.memory_guard`, inventory
  `hardware.disk_total_mb` / `disk_free_mb`, error codes `insufficient_memory` /
  `insufficient_disk`, event `benchmark_error`, `benchmark_finished.failed_runs`.
- E3-01c: `config.runner.jinja`, `config.runner.model_jinja`; hub `GET/PUT /api/agent/settings`.
- D125 (#50): inventory `models[].projector`, `config.runner.projectors`.
- #672: inventory `models[].gguf` gains the layer shapes (`block_count`, `head_count`,
  `head_count_kv` or `head_count_kv_layers`, `key_length`, `value_length`, `sliding_window` with
  `sliding_window_pattern` or `sliding_window_layers`, `key_length_swa`, `value_length_swa`,
  `shared_kv_layers`, `expert_count`), read from the header the node already parses; the hub's fit
  estimate sizes the KV cache from them (`models.fit`). #673: `config.runner.fit_margin_mb`.
- D126 (#44): `config.images`, inventory `images`.
- D127 (#53): `config.tools.voice`, capabilities `voice.transcribe`, `voice.speak`.
- #109: `models.download.target_kind` (`stt`, `tts`), `kind` in its result and in `download_progress`.
- #831: action `node.benchmark_cancel`, default action for nodes with `node.benchmark`; event
  `benchmark_progress` (additive).
- #424: action `models.cancel_download`, default action for nodes with `models.download`;
  `download_progress` status `cancelled` and field `bytes_per_second` (all additive).
- Action `models.cancel_transfer`, default action for nodes with `models.send` or `models.receive`
  (additive; an older node answers `not_allowed`).
- #250: messages `dialogue_open`, `dialogue_audio`, `dialogue_hang_up`, `dialogue_frame`, `dialogue_end`;
  `config.tools.voice.dialogue`; capability `voice.dialogue`; `models.download.target_kind` `dialogue` (all additive).
- E3-05 (hub only): memory notes `kind`, `stage`, `expires_at`, `verify_with`, usage and feedback
  counters, status `archived`; `POST /api/memory/{id}/feedback`, `/archive`, `/api/memory/care`;
  runs of kind `care`; agent task origin `care`.
- D129 (R2 step 2): `hello.features` (`hub_reload`), `config.pressure.reload_by`, event `reload_ready`.
  A hub without D129 refuses a `hello` that carries `features` (`additionalProperties: false`):
  update the hub first. One tightening in the same change: `config.tools.docker_write_host` accepts
  only `unix:///…` (the restart proxy listens on a Unix socket since #277; the node refuses a TCP
  address). A stored config that still holds a `tcp://` value no longer validates, so the hub
  refuses every later change to it (residents, house model): move it to the socket first
  (INSTALL-NODE "Moving an older setup").
- E3-01a fixes: `config.runner.n_parallel`, `config.runner.model_n_parallel`,
  `loaded[].n_parallel`, `models.load` argument `n_parallel`, hub error code `context_full`;
  `loaded[].context_length` is the context of one slot.
- #388: `config.tools.docker_host` accepts only `unix:///…` (a loopback `tcp://` address was accepted
  for one release, #341). No version bump: the hub's migration `dh01_docker_host_unix` moves stored
  `tcp://` values to `unix:///run/topcoat-docker-read.sock` before it sends a config, and older nodes
  already accept `unix://`.
- D127 speed plan: message `dialogue_warm`, error code `gpu_missing`, inventory `hardware.gpu_problem` and `voice`,
  `config.tools.voice.dialogue.warm_ttl_seconds`. A hub without it refuses an inventory that carries `voice` or
  `gpu_problem` (`additionalProperties: false`): update the hub first.
- #392: with config `parts` on, `tools.restart_containers` takes names only (no patterns, no `topcoat-*`);
  only configs with `parts`, which are new with #845, are affected.
- #845: inventory `parts`, config `parts` and `runner.part`. A hub without it refuses an inventory that carries `parts`
  (`additionalProperties: false`): update the hub first. No version bump.
- #488: `model_load_failed` with `code: insufficient_memory` carries `need_mb`, `free_mb`, `reserve_mb`
  (and `reason` for the node's own reloads) and is sent once per verdict; the retry delay of a failed
  automatic load grows from 5 to 30 minutes. Additive (event `data` is a free object); no version bump.


## Build service (NS-01, D80)

A node paired with `--role build` (config `roles: ["build"]`, `allowed_actions: ["build.manage"]`) offers the
named steps below as capabilities with `manage: true`; the hub runs them with the action `build.manage` and
nothing else runs them. Inputs are schema-validated; there is no free-form command line. One build at a time.

| capability | input | output |
|---|---|---|
| `build.fetch` | `ref` (a commit hash, branch or tag), `source` (`release_repo` or `dev_mirror`) | `commit` (40 hex digits), `subject`, `changes` (the commit subjects since the last release, at most 4000 characters), `log` |
| `build.node_release` | `commit`, `version`, `build_id` | `artifacts` `[{name, os, arch, size, sha256}]`, `log`. The node has uploaded every artifact to the hub before it returns |
| `build.hub_image` | `commit`, `build_id` | `image` (name:tag), `digest` (`sha256:...`), `size`, `log`. The image stays on the build host; only its name and digest travel |
| `build.node_container_image` | `commit`, `version`, `build_id` | the same as `build.hub_image` for the container node |
| `build.smoke_test` | `image` | `ok` (bool), `summary`, `log` |

**Artifact upload.** `PUT /api/node/builds/{build_id}/artifacts/{name}?os=&arch=`, signed like the update
download (`Authorization` with a fresh challenge), body the file. The hub accepts it only from the node the
build was given to, while the build runs, at most 512 MiB, and records the size and SHA-256 it computed
itself; the output of `build.node_release` must list the same files with the same checksums or the build
fails. Build logs are passed through the node's secret filter and again through the hub's before they are
stored.

**Signing.** The build service never signs. The hub builds the manifests (`GET /api/releases/builds/{id}/manifests`),
the admin's browser signs `topcoat-update-v1\n` + the manifest bytes with the key file chosen on the page
(Web Crypto, Ed25519) and posts only the signature lines; the hub checks them against the configured update
keys and publishes through the update channel. Key file format: `topcoat-update-key-v1 <base64 seed>`.
