"""The modules a layout document may name (``proto/ui/modules.json``).

The web build owns the modules (code); the hub only needs to know their ids, whether they need the
admin role and which tool group they need. A test of the web build keeps the list and the web's
registry in step."""

import json
from dataclasses import dataclass
from pathlib import Path

# views that went into another one: a stored workspace, theme or window that names the old id means
# the new one (the web's `MOVED` in layout/modules/meta.ts says the same)
MOVED = {"page.inbox": "page.home"}  # the inbox page is part of the Overview (#946)


@dataclass(frozen=True)
class ModuleInfo:
    id: str
    kind: str
    admin: bool
    needs: str | None = None

    def view(self) -> dict[str, object]:
        return {"id": self.id, "kind": self.kind, "admin": self.admin, "needs": self.needs}


class Manifest:
    def __init__(self, modules: list[ModuleInfo]) -> None:
        self.modules = {m.id: m for m in modules}

    def get(self, module_id: str) -> ModuleInfo | None:
        return self.modules.get(module_id)

    @staticmethod
    def current(module_ids: list[str]) -> list[str]:
        """The list with every moved module under the id it has now, each once, in order."""
        return list(dict.fromkeys(MOVED.get(m, m) for m in module_ids))

    def __contains__(self, module_id: object) -> bool:
        return module_id in self.modules

    def ids(self) -> list[str]:
        return list(self.modules)


def load_manifest(proto_root: Path) -> Manifest:
    raw = json.loads((proto_root / "ui" / "modules.json").read_text(encoding="utf-8"))
    return Manifest(
        [
            ModuleInfo(
                id=m["id"],
                kind=m.get("kind", "page"),
                admin=bool(m.get("admin", False)),
                needs=m.get("needs"),
            )
            for m in raw["modules"]
        ]
    )
