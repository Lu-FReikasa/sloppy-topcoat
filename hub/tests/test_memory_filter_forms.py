"""The secret filter over headers, elements and declarations, and over long texts."""

import json
import time

import pytest

from topcoat_hub import memory_filter

VALUE = "Zx9mQ2wLr7Tk"


@pytest.mark.parametrize(
    ("text", "gone"),
    [
        ("Authorization: Basic dXNlcjpaeDltUTJ3", "dXNlcjpaeDltUTJ3"),
        ("curl with Basic dXNlcjpwYXNzd29yZA== works", "dXNlcjpwYXNzd29yZA"),
        ("authorization: basic abcdefg", "abcdefg"),
        (f"Cookie: lang=de; sid={VALUE}", VALUE),
        (f"Set-Cookie: a=b; Path=/; HttpOnly; sid={VALUE}", VALUE),
        (json.dumps({"head": json.dumps({"Cookie": f"a=b; sid={VALUE}"})}), VALUE),
        (f"<password>{VALUE}</password>", VALUE),
        ("<Password>geheim</Password>", "geheim"),
        (f'<ns:dbPassword enc="n">\n  {VALUE}\n</ns:dbPassword>', VALUE),
        (f"<ApiKey>{VALUE}</ApiKey>", VALUE),
        (f'password: str = "{VALUE}"', VALUE),
        (f"const dbPassword: string | null = '{VALUE}';", VALUE),
        (f'api_key: Optional[str] = "{VALUE}"', VALUE),
        (f'password: bytes = b"{VALUE}"', VALUE),
    ],
)
def test_the_value_goes_wherever_it_stands(text: str, gone: str) -> None:
    out, fired = memory_filter.scrub(text)
    assert gone not in out and fired
    assert memory_filter.check_scrubbed(out) is None


@pytest.mark.parametrize(
    "text",
    [
        "Basic concepts of the hub",
        "basic authentication is off",
        "basic me\u017f\u017fages",  # letters that a regex without case takes for ASCII
        "<password>${DB_PASS}</password>",
        "<tokens>4096</tokens>",
        '<PasswordHint>{t("settings.hint")}</PasswordHint>',
        "write <password> here, <b>not</b> there",
        "see https://hub.example.lan:8443/x@y",
    ],
)
def test_what_only_looks_alike_stays(text: str) -> None:
    assert memory_filter.scrub(text) == (text, [])
    assert memory_filter.check(text) is None


def test_basic_and_elements_are_refused_as_well_as_removed() -> None:
    """``check`` decides what is stored: it knows the same forms, also in text about a system."""
    assert memory_filter.check("Basic dXNlcjpwYXNzd29yZA==", prose=True) == "token"
    assert memory_filter.check(f"<password>{VALUE}</password>", prose=True) == "password"


@pytest.mark.parametrize("part", ["pass_", "a-", "password", "a.", "cookie: a=", "<password>"])
def test_a_long_text_is_read_in_a_moment(part: str) -> None:
    text = part * (60_000 // len(part))
    start = time.perf_counter()
    memory_filter.scrub(text)
    memory_filter.check(text)
    assert time.perf_counter() - start < 3
