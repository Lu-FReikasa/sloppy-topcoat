"""The GUI's entry page is never used from the cache unasked."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from topcoat_hub.gui_files import GuiFiles


def test_only_the_entry_page_is_revalidated(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<p>gui</p>", encoding="utf-8")
    (tmp_path / "app.js").write_text("1", encoding="utf-8")
    app = FastAPI()
    app.mount("/", GuiFiles(directory=tmp_path, html=True))
    with TestClient(app) as c:
        for path in ("/", "/index.html"):
            first = c.get(path)
            assert first.headers["cache-control"] == "no-cache"
            again = c.get(path, headers={"If-None-Match": first.headers["etag"]})
            assert again.status_code == 304
            assert again.headers["cache-control"] == "no-cache"
        assert "cache-control" not in c.get("/app.js").headers
