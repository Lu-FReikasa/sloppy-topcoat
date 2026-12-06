"""The committed OpenAPI document: the contract between the hub's routes and the web client.

``proto/api/openapi.json`` is FastAPI's schema of the app, written in a stable form. A hub test
fails when the app's schema differs from the committed file, and a web test checks that every path
the web client calls is in it. Regenerate after an API change::

    cd hub && uv run python -m topcoat_hub.openapi_contract

``--check`` only compares and exits 1 on a difference.

The API is being typed step by step (tech debt review 2, finding 04):
``proto/api/untyped-operations.txt`` lists the operations whose success answer has no typed body
yet. A test fails when an operation is untyped and not on that list (give it a ``response_model``),
and when the list names an operation that is typed or gone (``--shrink`` rewrites the list then;
it never adds a line).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.routing import APIWebSocketRoute, iter_route_contexts

from topcoat_hub.config import REPO_ROOT, Settings

CONTRACT = REPO_ROOT / "proto" / "api" / "openapi.json"
REGENERATE = "cd hub && uv run python -m topcoat_hub.openapi_contract"

UNTYPED = REPO_ROOT / "proto" / "api" / "untyped-operations.txt"
SHRINK = "cd hub && uv run python -m topcoat_hub.openapi_contract --shrink"
_METHODS = ("get", "put", "post", "delete", "patch")

# not part of OpenAPI, so listed beside it: the web client may open these as WebSockets
WEBSOCKETS_KEY = "x-topcoat-websockets"


def document(app: FastAPI) -> dict[str, Any]:
    """The app's OpenAPI document plus the paths of its WebSocket routes."""
    doc = dict(app.openapi())
    doc[WEBSOCKETS_KEY] = sorted(
        {
            c.path or c.original_route.path  # type: ignore[attr-defined]
            for c in iter_route_contexts(app.router.routes)
            if isinstance(c.original_route, APIWebSocketRoute)
        }
    )
    return doc


def render(app: FastAPI) -> str:
    """The document as the committed file holds it: sorted keys, so a diff shows only the change."""
    return json.dumps(document(app), indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def _typed(schema: Any, components: dict[str, Any], seen: frozenset[str] = frozenset()) -> bool:
    """Whether a JSON schema says what the body holds: named fields, scalars or a list or map of
    typed values. ``{}``, a bare title and an object of anything (``dict[str, Any]``) are not."""
    if not isinstance(schema, dict):
        return False
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        if name in seen:
            return True  # a recursive model is typed where it is defined
        return _typed(components.get(name), components, seen | {name})
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            return all(_typed(s, components, seen) for s in schema[key])
    if "enum" in schema or "const" in schema:
        return True
    kind = schema.get("type")
    if kind in ("string", "integer", "number", "boolean", "null"):
        return True
    if kind == "array":
        return _typed(schema.get("items"), components, seen)
    if kind == "object" or "properties" in schema or "additionalProperties" in schema:
        if schema.get("properties"):
            return True
        extra = schema.get("additionalProperties")
        return isinstance(extra, dict) and _typed(extra, components, seen)
    return False


def untyped_operations(doc: dict[str, Any]) -> list[str]:
    """``METHOD path`` of every operation with a success answer whose JSON body is not typed
    (an answer without a body, such as 204, counts as typed)."""
    components = doc.get("components", {}).get("schemas", {})
    out: list[str] = []
    for path, item in doc.get("paths", {}).items():
        for method in _METHODS:
            op = item.get(method)
            if op is None:
                continue
            for code, answer in op.get("responses", {}).items():
                if not code.startswith("2"):
                    continue
                body = answer.get("content", {}).get("application/json")
                if body is not None and not _typed(body.get("schema"), components):
                    out.append(f"{method.upper()} {path}")
                    break
    return sorted(out)


def read_untyped(path: Path | None = None) -> list[str]:
    path = path or UNTYPED
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").replace("\r\n", "\n").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def write_untyped(ops: list[str], path: Path | None = None) -> None:
    path = path or UNTYPED
    head = (
        "# Operations whose success answer has no typed body yet (openapi_contract.py).\n"
        "# The list may only shrink: type an operation, then run the --shrink command.\n"
    )
    path.write_text(head + "".join(f"{op}\n" for op in ops), encoding="utf-8", newline="\n")


def build_app() -> FastAPI:
    """The app with default settings; its routes do not depend on the configuration."""
    from topcoat_hub.main import create_app

    return create_app(Settings(_env_file=None))  # type: ignore[call-arg]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="compare only, exit 1 on a difference")
    parser.add_argument("--out", type=Path, default=CONTRACT, help="file to write or compare")
    parser.add_argument(
        "--shrink", action="store_true", help="drop typed or gone operations from the untyped list"
    )
    args = parser.parse_args(argv)
    if args.shrink:
        listed = read_untyped()
        now = set(untyped_operations(document(build_app())))
        new = sorted(now - set(listed))
        if new:
            print(
                "untyped and not listed (give them a response_model):",
                *new,
                sep="\n  ",
                file=sys.stderr,
            )
            return 1
        write_untyped([op for op in listed if op in now])
        print(f"wrote {UNTYPED}: {len(now)} untyped operations")
        return 0
    text = render(build_app())
    current = args.out.read_text(encoding="utf-8") if args.out.exists() else None
    if args.check:
        if current is not None and current.replace("\r\n", "\n") == text:
            return 0
        print(f"{args.out} is out of date; regenerate it: {REGENERATE}", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
