"""The committed OpenAPI document matches the app (issue #207)."""

from __future__ import annotations

import json

from topcoat_hub.openapi_contract import (
    CONTRACT,
    REGENERATE,
    SHRINK,
    UNTYPED,
    WEBSOCKETS_KEY,
    build_app,
    main,
    read_untyped,
    render,
    untyped_operations,
)


def test_committed_openapi_matches_the_app() -> None:
    committed = CONTRACT.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert committed == render(build_app()), (
        f"the hub's API changed: regenerate {CONTRACT.name} with `{REGENERATE}` and commit it"
    )


def test_contract_lists_websockets_beside_the_http_paths() -> None:
    doc = json.loads(CONTRACT.read_text(encoding="utf-8"))
    assert "/api/node/ws" in doc[WEBSOCKETS_KEY]
    assert "/api/node/ws" not in doc["paths"]
    assert "get" in doc["paths"]["/api/me"]


def test_check_fails_on_a_stale_file_and_write_fixes_it(tmp_path, capsys) -> None:
    out = tmp_path / "openapi.json"
    assert main(["--check", "--out", str(out)]) == 1  # missing
    out.write_text("{}\n", encoding="utf-8")
    assert main(["--check", "--out", str(out)]) == 1  # stale
    assert REGENERATE in capsys.readouterr().err
    assert main(["--out", str(out)]) == 0
    assert main(["--check", "--out", str(out)]) == 0
    # a CRLF checkout of the same content still counts as current
    out.write_bytes(out.read_bytes().replace(b"\n", b"\r\n"))
    assert main(["--check", "--out", str(out)]) == 0


# --- the typed-API ratchet (tech debt review 2, finding 04) -------------------------------------


def test_untyped_operations_may_only_go_down() -> None:
    doc = json.loads(CONTRACT.read_text(encoding="utf-8"))
    now = set(untyped_operations(doc))
    listed = read_untyped()
    assert len(listed) == len(set(listed)), "untyped-operations.txt names an operation twice"
    new = sorted(now - set(listed))
    assert not new, f"new operations without a typed answer (give them a response_model): {new}"
    gone = sorted(set(listed) - now)
    assert not gone, f"typed or removed now, drop them from {UNTYPED.name} with `{SHRINK}`: {gone}"


def test_what_counts_as_a_typed_answer() -> None:
    comps = {
        "Me": {"type": "object", "properties": {"name": {"type": "string"}}},
        "Loose": {"type": "object", "additionalProperties": True},
        "Tree": {"type": "object", "properties": {"kids": {"$ref": "#/components/schemas/Tree"}}},
    }

    def op(schema: object | None, code: str = "200") -> dict[str, object]:
        answer = {"content": {"application/json": {"schema": schema}}} if schema is not None else {}
        return {"get": {"responses": {code: answer, "422": {"content": {}}}}}

    doc = {
        "components": {"schemas": comps},
        "paths": {
            "/model": op({"$ref": "#/components/schemas/Me"}),
            "/tree": op({"$ref": "#/components/schemas/Tree"}),
            "/list": op({"type": "array", "items": {"$ref": "#/components/schemas/Me"}}),
            "/map": op({"type": "object", "additionalProperties": {"type": "integer"}}),
            "/maybe": op({"anyOf": [{"$ref": "#/components/schemas/Me"}, {"type": "null"}]}),
            "/none": op(None, "204"),
            "/any": op({}),
            "/titled": op({"title": "Response X"}),
            "/dict": op({"$ref": "#/components/schemas/Loose"}),
            "/dicts": op(
                {"type": "array", "items": {"type": "object", "additionalProperties": True}}
            ),
            "/half": op({"anyOf": [{"$ref": "#/components/schemas/Me"}, {}]}),
        },
    }
    assert untyped_operations(doc) == [
        "GET /any", "GET /dict", "GET /dicts", "GET /half", "GET /titled"
    ]  # fmt: skip


def test_shrink_drops_typed_lines_and_never_adds_one(tmp_path, monkeypatch, capsys) -> None:
    import topcoat_hub.openapi_contract as oc

    listed = tmp_path / "untyped.txt"
    monkeypatch.setattr(oc, "UNTYPED", listed)
    monkeypatch.setattr(oc, "build_app", lambda: None)
    monkeypatch.setattr(oc, "document", lambda app: {})
    monkeypatch.setattr(oc, "untyped_operations", lambda doc: ["GET /a"])
    oc.write_untyped(["GET /a", "GET /typed-now"], listed)
    assert oc.main(["--shrink"]) == 0
    assert oc.read_untyped(listed) == ["GET /a"]
    monkeypatch.setattr(oc, "untyped_operations", lambda doc: ["GET /a", "GET /new"])
    assert oc.main(["--shrink"]) == 1  # a new untyped operation is never written to the list
    assert oc.read_untyped(listed) == ["GET /a"]
    assert "GET /new" in capsys.readouterr().err
    # a CRLF checkout reads the same
    listed.write_bytes(listed.read_bytes().replace(b"\n", b"\r\n"))
    assert oc.read_untyped(listed) == ["GET /a"]
