"""The built GUI's files, served by the hub."""

from __future__ import annotations

import os

from fastapi.staticfiles import StaticFiles
from starlette.responses import Response
from starlette.types import Scope


class GuiFiles(StaticFiles):
    """``index.html`` names the build's hashed files, so a browser asks each time whether it is
    still the current one; the other files keep their defaults."""

    def file_response(
        self,
        full_path: str | os.PathLike[str],
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        if os.path.basename(full_path) == "index.html":
            response.headers["Cache-Control"] = "no-cache"
        return response
