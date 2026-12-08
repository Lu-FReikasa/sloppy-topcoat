"""docs/SETTINGS.md (scripts/settings_reference.py): every hub setting is listed, file current."""

import importlib.util
import re
from pathlib import Path

from topcoat_hub.config import Settings

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "settings_reference.py"
spec = importlib.util.spec_from_file_location("settings_reference", SCRIPT)
assert spec and spec.loader
ref = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ref)


def test_every_settings_field_is_listed_in_the_reference() -> None:
    text = ref.REFERENCE.read_text(encoding="utf-8")
    listed = set(re.findall(r"^\| `TOPCOAT_([A-Z0-9_]+)`", text, flags=re.M))
    assert listed == {name.upper() for name in Settings.model_fields}


def test_the_reference_matches_config_py() -> None:
    assert ref.main(["--check"]) == 0, (
        "run hub/scripts/settings_reference.py and commit docs/SETTINGS.md"
    )


def test_comments_defaults_and_groups_come_from_the_source() -> None:
    source = """
class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TOPCOAT_")

    # first line
    # second line
    a_dir: Path = REPO_ROOT / "hub" / ".tls"
    b_seconds: float = 15 * 60.0
    c: str = ""  # said after the field

    # a new group | with a pipe and <iss>
    d: Path | None = None
    e: str = ""  # globs *.key, *secret* and `a*b <c>`

    @classmethod
    def helper(cls) -> None:
        pass
"""
    groups = ref.parse(source)
    assert [[f.name for f in g] for g in groups] == [["a_dir", "b_seconds", "c"], ["d", "e"]]
    a, b, c = groups[0]
    assert (a.default, a.text) == ("<repo>/hub/.tls", "first line second line")
    assert (b.default, b.text) == ("900", "")
    assert (c.default, c.text) == ('""', "said after the field")
    assert groups[1][0].default == "unset"
    table = ref.render(groups)
    assert (
        "| `TOPCOAT_D` | `Path \\| None` | `unset` | a new group \\| with a pipe and &lt;iss&gt; |"
        in table
    )
    assert "| globs \\*.key, \\*secret\\* and `a*b <c>` |" in table
