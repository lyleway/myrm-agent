"""Default request parameters of each search provider, used where neither the config nor the query sets them.

[INPUT]
- (none)

[OUTPUT]
- provider_default_params: the default parameters of one provider, a fresh dict per call

[POS]
Provider-specific defaults that make a search answer usable: a value the config or the query sets always replaces the
default, so a caller never has to undo one.
"""


def provider_default_params(provider: str) -> dict[str, object]:
    """Parameters a provider needs when neither the config nor the query set them; callers always win.

    A fresh dict per call: the search client and the retry loop receive these values and must not share state.
    """
    if provider == "searxng":
        return {"language": "auto", "categories": "general", "safesearch": "0"}
    if provider == "exa_ai":
        # Exa returns no page content unless asked, and the client's own default then asks for the full text of every result.
        # Highlights are the passages Exa picked for the query, which is what a search call should hand the
        # agent; reading a whole page is web_fetch's job.
        return {"contents": {"highlights": True}}
    if provider == "keenable":
        # Keenable's uncapped snippets run to thousands of characters and its card URLs expire after one day; bounded
        # snippets keep the context small and ordinary pages keep citations durable. Callers and extra_params win.
        return {"snippet_max_length": 2000, "disable_cards": True}
    return {}
