"""Offline smoke checks for the pinned upstream packages; no platform login."""
import asyncio
from importlib.metadata import version
from inspect import signature
from unittest.mock import AsyncMock, patch

from Scweet import Scweet
from Scweet.models import SearchRequest
from TikTokApi import TikTokApi

from extra_sources import TERMS, localized


async def main():
    print("TikTokApi", version("TikTokApi"), "Scweet", version("Scweet"))
    assert "lang" in signature(Scweet.search).parameters
    assert callable(TikTokApi.search.search_type)
    print("TikTokApi public video keyword method present:", hasattr(TikTokApi.search, "videos"))
    async with TikTokApi() as api:
        with patch.object(api, "make_request", new_callable=AsyncMock) as request:
            request.return_value = {"item_list": [], "has_more": False}
            count = 0
            for language in TERMS:
                for scope in ("confinement", "postpartum_care"):
                    term = localized(scope, language)
                    output = [item async for item in api.search.search_type(term, "item", count=1)]
                    assert output == []
                    assert request.call_args.kwargs["params"]["keyword"] == term
                    search = SearchRequest(since="2026-11-05", until="2026-11-12",
                                           search_query=term, lang=language, limit=1)
                    assert search.search_query == term and search.lang == language
                    count += 1
    print(f"Offline localized query paths verified: {count} per package")


if __name__ == "__main__":
    asyncio.run(main())
