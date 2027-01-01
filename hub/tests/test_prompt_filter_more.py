from topcoat_hub.prompt_filter import mask_text

VALUE = "Zq7" + "vR2pLm9XkT4wB8n"


def test_a_code_in_a_url_and_a_token_named_in_a_sentence_are_hidden() -> None:
    for line in (f"GET /cb?code={VALUE}&state=1", f"your token is {VALUE}"):
        assert VALUE not in mask_text(line)
    for line in ("the token is invalid", "exit?code=1"):
        assert mask_text(line) == line
