"""The infrastructure knowledge base (D145, kb_store + /api/kb): one page format, changes like
commits with diffs and restore, secrets refused by name, aliases that lead to one page."""

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub.kb_store import KbError, parse, secret_in


def page(
    name: str,
    body: str = "Current state.",
    *,
    kind: str = "profile",
    aliases: str = "",
    depends: str = "",
    verified: str = "2026-12-17 live",
    title: str | None = None,
) -> str:
    header = f"name: {name} · kind: {kind}"
    if aliases:
        header += f" · aliases: {aliases}"
    if depends:
        header += f" · depends on: {depends}"
    header += f" · verified: {verified}"
    return f"# {title or name.title()}\n{header}\ncheck: `uptime`\n\n{body}\n"


def change(client: TestClient, pages: list[dict], reason: str = "test", kind: str = "edit"):
    return client.post(
        "/api/kb/changes", json={"reason": reason, "kind": kind, "pages": pages}, headers=AUTH
    )


def test_the_header_is_read_and_checked() -> None:
    p = parse(page("node-a", aliases="Alpha, a1", depends="router-x", verified="2026-12-01 live"))
    assert (p.name, p.kind, p.aliases, p.depends_on) == (
        "node-a",
        "profile",
        ("alpha", "a1"),
        ("router-x",),
    )
    assert (p.verified_on, p.verified_how, p.scope) == ("2026-12-01", "live", "open")
    assert parse(page("node-b", verified="doc")).verified_on is None
    for bad, code in [
        ("no title\nname: x · kind: profile", "bad_header"),
        ("# T\nname: Not Valid · kind: profile", "bad_name"),
        ("# T\nname: x · kind: wish", "bad_header"),
        ("# T\nname: x · kind: rule · verified: live", "bad_header"),  # live needs its day
        ("# T\nname: x · kind: rule · colour: red", "bad_header"),
    ]:
        with pytest.raises(KbError) as err:
            parse(bad)
        assert err.value.code == code, bad


def test_a_secret_is_found_with_its_line() -> None:
    assert secret_in("# T\nname: x · kind: rule\n\nThe admin password is in the safe.") is None
    found = secret_in("# T\nname: x · kind: rule\n\nPasswort: hunter2-Xy9!q")
    assert found is not None and found[0] == 4
    # a long path is no key; a long key stays one, also next to a path
    assert secret_in("rsync to `/mnt/disk4/admin/node-a-backup/2026-12-16`") is None
    key = "AbCdEf0123456789GhIjKl0123456789MnOpQr"
    assert secret_in(f"token {key}") == (1, "long_token")
    assert secret_in(f"`/mnt/disk4/admin/node-a-backup/` and {key}") == (1, "long_token")
    assert secret_in("x Ab0123456789abcdefghijklmnop/Qr0123456789abcdefghijklmnop") is not None


def test_pages_are_written_as_one_change_and_listed(client: TestClient) -> None:
    r = change(
        client,
        [{"text": page("router-x")}, {"text": page("node-a", aliases="alpha", depends="router-x")}],
        reason="first import",
        kind="import",
    )
    assert r.status_code == 200, r.text
    entry = r.json()["change"]
    assert entry["kind"] == "import" and entry["reason"] == "first import"
    assert sorted(p["name"] for p in entry["pages"]) == ["node-a", "router-x"]
    assert all(p["created"] for p in entry["pages"])
    listed = client.get("/api/kb/pages", headers=AUTH).json()["pages"]
    assert [p["name"] for p in listed] == ["node-a", "router-x"]
    # by alias, with what depends on it
    view = client.get("/api/kb/pages/ALPHA", headers=AUTH).json()
    assert view["name"] == "node-a" and view["text"].startswith("# Node-A")
    assert client.get("/api/kb/pages/router-x", headers=AUTH).json()["dependents"] == ["node-a"]
    assert client.get("/api/kb/pages/nothing", headers=AUTH).status_code == 404


def test_an_edit_keeps_history_with_a_diff_and_can_be_restored(client: TestClient) -> None:
    assert change(client, [{"text": page("node-a", "Runs version 1.")}]).status_code == 200
    r = change(client, [{"text": page("node-a", "Runs version 2.")}], reason="updated live")
    assert r.status_code == 200
    # the same text again changes nothing
    same = change(client, [{"text": page("node-a", "Runs version 2.")}])
    assert same.json()["change"] is None
    history = client.get("/api/kb/history?page=node-a", headers=AUTH).json()["changes"]
    assert [c["reason"] for c in history] == ["updated live", "test"]
    assert "-Runs version 1." in history[0]["pages"][0]["diff"]
    assert "+Runs version 2." in history[0]["pages"][0]["diff"]
    first = history[1]["id"]
    restored = client.post(f"/api/kb/changes/{first}/restore", headers=AUTH)
    assert restored.status_code == 200, restored.text
    assert restored.json()["change"]["kind"] == "restore"
    assert "Runs version 1." in client.get("/api/kb/pages/node-a", headers=AUTH).json()["text"]
    assert client.post("/api/kb/changes/999999/restore", headers=AUTH).status_code == 404


def test_a_deletion_is_a_change_and_comes_back_by_restore(client: TestClient) -> None:
    created = change(client, [{"text": page("node-a")}]).json()["change"]["id"]
    assert change(client, [{"name": "node-a", "delete": True}], reason="gone").status_code == 200
    assert client.get("/api/kb/pages/node-a", headers=AUTH).status_code == 404
    assert client.post(f"/api/kb/changes/{created}/restore", headers=AUTH).status_code == 200
    assert client.get("/api/kb/pages/node-a", headers=AUTH).json()["version"] == 3


def test_a_refused_change_writes_nothing_and_names_the_page(client: TestClient) -> None:
    r = change(
        client,
        [{"text": page("node-a")}, {"text": page("node-b", "Passwort: hunter2-Xy9!q")}],
    )
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "secret" and r.json()["detail"]["page"] == "node-b"
    assert client.get("/api/kb/pages", headers=AUTH).json()["pages"] == []
    # an alias must lead to one page only
    assert change(client, [{"text": page("node-a", aliases="alpha")}]).status_code == 200
    clash = change(client, [{"text": page("node-b", aliases="alpha")}])
    assert clash.json()["detail"]["code"] == "alias_taken"
    named = change(client, [{"text": page("alpha")}])
    assert named.json()["detail"]["code"] == "alias_taken"
    # the name in the request must be the header's
    assert change(client, [{"name": "other", "text": page("node-c")}]).status_code == 422


def test_the_core_is_built_from_the_pages(client: TestClient) -> None:
    pages = [
        {"text": page("router-x", title="router-x — the firewall")},
        {"text": page("node-a", aliases="alpha", depends="router-x")},
        {
            "text": page(
                "dns-points-to-proxy",
                "Internal records point to the proxy, never to a backend.\n\nWhy: ...",
                kind="rule",
                title="DNS records point to the proxy",
            )
        },
        {"text": page("new-user", kind="procedure", verified="doc")},
    ]
    r = change(client, pages, reason="core", kind="import")
    assert r.status_code == 200, r.text
    core = client.get("/api/kb/core", headers=AUTH).json()
    assert core["pages"] == 4
    text = core["text"]
    assert "- node-a: Node-A (also: alpha); depends on router-x; verified 2026-12-17 live" in text
    assert "- DNS records point to the proxy: Internal records point to the proxy" in text
    assert "- router-x: the firewall;" in text  # the name is not said twice
    assert "Why" not in text  # only the first paragraph of a rule
    assert "new-user" in text
    files = client.get("/api/kb/export", headers=AUTH).json()["files"]
    assert set(files) == {
        "profile/router-x.md",
        "profile/node-a.md",
        "rule/dns-points-to-proxy.md",
        "procedure/new-user.md",
    }


def test_a_dependency_without_a_page_is_a_warning_not_a_refusal(client: TestClient) -> None:
    r = change(client, [{"text": page("node-a", depends="somewhere")}])
    assert r.status_code == 200
    assert r.json()["warnings"] == ["node-a: depends on 'somewhere', which has no page yet"]
