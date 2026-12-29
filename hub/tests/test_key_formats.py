"""Private keys in every format the text filter knows."""

import pytest

from topcoat_hub import memory_filter, releases, topcoat_self

VALUE = "Zx9mQ2wLr7Tk"
NEW_LINE, ESCAPED = "\n", "\\n"

# the node knows the same formats (node/internal/tools/mask.go)
KEY_FILES = {
    "openssh": f"-----BEGIN OPENSSH PRIVATE KEY-----\n{VALUE}\n-----END OPENSSH PRIVATE KEY-----",
    "pgp": "-----BEGIN PGP PRIVATE KEY BLOCK-----\nVersion: 1\n\n"
    f"{VALUE}\n=aB1c\n-----END PGP PRIVATE KEY BLOCK-----",
    "pgp, older name": "-----BEGIN PGP SECRET KEY BLOCK-----\n\n"
    f"{VALUE}\n-----END PGP SECRET KEY BLOCK-----",
    "ssh2": '---- BEGIN SSH2 ENCRYPTED PRIVATE KEY ----\nComment: "a key"\n'
    f"{VALUE}\n---- END SSH2 ENCRYPTED PRIVATE KEY ----",
    "putty": f"Private-Lines: 1\n{VALUE}\nPrivate-MAC: {'0a' * 20}",
    "putty, older": f"Private-Lines: 1\n{VALUE}\nPrivate-Hash: {'0a' * 20}",
}


@pytest.mark.parametrize("name", KEY_FILES)
def test_a_private_key_goes_whole_in_every_format(name: str) -> None:
    key = KEY_FILES[name]
    for text in (key, key.replace("\n", "\r\n"), key[: key.index(VALUE) + len(VALUE)]):
        out, rules = memory_filter.scrub(f"before\n{text}")
        assert out == "before\n[REDACTED:private_key]"
        assert "private_key" in rules
        assert memory_filter.check(text, prose=True) == "private_key"
    assert memory_filter.scrub(f"{key}\nafter")[0].endswith("\nafter")


def test_a_public_key_block_stays() -> None:
    text = "-----BEGIN PGP PUBLIC KEY BLOCK-----\nabc\n-----END PGP PUBLIC KEY BLOCK-----"
    assert memory_filter.scrub(text) == (text, [])
    assert memory_filter.check("The export starts with BEGIN PGP PRIVATE KEY.", prose=True) is None


@pytest.mark.parametrize("name", [name for name in KEY_FILES if name != "openssh"])
def test_a_value_glued_to_a_key_goes_too(name: str) -> None:
    for before in (
        "curl -u me:Ab3dEf6hJk",
        "Authorization: Basic Ab3dEf6hJk",
        "password=Ab3dEf6hJk",
    ):
        out, _ = memory_filter.scrub(before + KEY_FILES[name])
        assert "Ab3dEf6hJk" not in out and VALUE not in out


@pytest.mark.parametrize("name", [name for name in KEY_FILES if name != "openssh"])
def test_a_quoted_value_around_a_key_goes_whole(name: str) -> None:
    key = KEY_FILES[name].replace("\n", " ")
    cut = key[: key.index(VALUE) + len(VALUE)]
    for text in (
        f'api_key="Ab3dEf6 hJk{cut}"',  # its end stands in the part of a key without a last line
        f'<add key="password" value="Ab3dEf6 hJk{cut}"',
        f'api_key="{key} hJk"',
        f'api_key="{KEY_FILES[name].replace(NEW_LINE, ESCAPED)} hJk"',
    ):
        out, _ = memory_filter.scrub(text)
        assert not any(part in out for part in ("Ab3dEf6", "hJk", VALUE)), out
        assert memory_filter.check_scrubbed(out) is None


@pytest.mark.parametrize("name", KEY_FILES)
def test_the_other_filters_know_the_same_formats(name: str) -> None:
    assert releases.mask_secrets(f"a\n{KEY_FILES[name]}\nb") == "a\n[masked]\nb"
    assert topcoat_self.scrub(f"a\n{KEY_FILES[name]}\nb") == "a\n[hidden]\nb"
