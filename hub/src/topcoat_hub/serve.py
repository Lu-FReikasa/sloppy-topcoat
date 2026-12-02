"""Start the hub: run migrations, prepare TLS, serve with uvicorn.

    python -m topcoat_hub.serve [--no-migrate]

Settings come from the ``TOPCOAT_*`` environment (config.py); TLS modes are described in
tls.py.
"""

import argparse
import contextlib
import logging
import sys
from types import FrameType
from typing import Any

import uvicorn
from alembic import command
from alembic.config import Config

from topcoat_hub import stopping, tls
from topcoat_hub.auth import dev_token_problem
from topcoat_hub.config import REPO_ROOT, get_settings
from topcoat_hub.dbrevision import UnknownRevisionError, check_known
from topcoat_hub.oidc import issuer_of

log = logging.getLogger("topcoat_hub.serve")

# Transport limits for every WebSocket (node session, voice). uvicorn buffers a whole message
# before the route sees it, also before sign-in, so these are the bound for an unauthenticated
# client; a route's own checks come after. The largest legitimate message is a node's answer
# to voice.speak (2.8 MB WAV, base64 in one action_result: about 3.7 MB); the node itself reads
# at most 4 MiB (node/internal/agent/session.go). 8 MiB leaves twice that margin; uvicorn's
# default is 16 MiB. The queue (websockets' legacy implementation only; the default sans-I/O
# one pauses reading after each message) holds a few messages instead of 32.
WS_MAX_SIZE = 8 * 1024 * 1024
WS_MAX_QUEUE = 8
WS_LIMITS = {"ws_max_size": WS_MAX_SIZE, "ws_max_queue": WS_MAX_QUEUE}
# uvicorn's exit code when the server could not start (uvicorn.main.STARTUP_FAILURE)
STARTUP_FAILURE = 3


class _Server(uvicorn.Server):
    """uvicorn's server, telling the hub as soon as a stop signal arrives (stopping.py): the GUI's
    live streams end then, instead of holding the stop up for the whole grace time."""

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        super().handle_exit(sig, frame)
        stopping.begin()


def serve_app(**options: Any) -> None:
    """Serve the hub's app factory with these uvicorn options (what ``uvicorn.run`` does for a
    single process, with the server above)."""
    server = _Server(uvicorn.Config("topcoat_hub.main:app", factory=True, **options))
    # uvicorn raises a captured Ctrl+C again after a clean stop; uvicorn.run swallows it too
    with contextlib.suppress(KeyboardInterrupt):
        server.run()
    if not server.started:
        sys.exit(STARTUP_FAILURE)


def alembic_config() -> Config:
    hub_dir = REPO_ROOT / "hub"
    cfg = Config(str(hub_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(hub_dir / "migrations"))
    return cfg


def migrate() -> None:
    command.upgrade(alembic_config(), "head")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m topcoat_hub.serve")
    parser.add_argument("--no-migrate", action="store_true", help="skip `alembic upgrade head`")
    args = parser.parse_args(argv)
    settings = get_settings()
    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", force=True
    )
    if problem := dev_token_problem(settings.dev_admin_token):
        # the admin login (with OIDC the scripts' one; auth.py)
        log.error("%s; the hub does not start. Make one with: openssl rand -base64 32", problem)
        raise SystemExit(1)
    try:  # an OIDC setting that cannot work stops the start with a line that names it (D130)
        issuer_of(settings)
    except (ValueError, OSError) as exc:
        log.error("%s; the hub does not start", exc)
        raise SystemExit(1) from exc
    try:
        # also with --no-migrate: a build must not run against a database that is ahead of it
        check_known(alembic_config(), settings.database_url)
    except UnknownRevisionError as exc:
        log.error("%s", exc)
        raise SystemExit(1) from None
    if not args.no_migrate:
        migrate()
    # After the migrations: alembic.ini's logging setup would otherwise silence our INFO logs.
    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", force=True
    )
    material = tls.prepare(settings)
    scheme = "https" if material.enabled else "http"
    log.info(
        "hub listening on %s://%s:%d (TLS mode %s)",
        scheme,
        settings.host,
        settings.port,
        material.mode,
    )
    if material.ca_fingerprint:
        log.info("hub CA fingerprint %s", material.ca_fingerprint)
    serve_app(
        host=settings.host,
        port=settings.port,
        ssl_certfile=str(material.cert_file) if material.cert_file else None,
        ssl_keyfile=str(material.key_file) if material.key_file else None,
        # Behind a reverse proxy (mode off) the client address comes from X-Forwarded-For.
        proxy_headers=not material.enabled,
        # The GUI's live streams end at the stop signal (_Server); any other connection still
        # open (a chat answer streaming) gets this long before it is cut.
        timeout_graceful_shutdown=3,
        log_config=None,
        **WS_LIMITS,
    )


if __name__ == "__main__":
    main()
