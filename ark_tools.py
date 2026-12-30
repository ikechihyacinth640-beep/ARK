"""Read-only search tool compatible with smolagents."""
import json
from smolagents import tool
from research import search

@tool
def web_search(query: str) -> str:
    """Retrieve public search snippets and source URLs.

    Args:
        query: The public web search query.
    """
    return json.dumps(search(query),ensure_ascii=False)
