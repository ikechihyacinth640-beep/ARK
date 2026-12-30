"""Local stdio MCP server. Explicit read-only public tools; no shell/mail access."""
from mcp.server.mcpserver import MCPServer
from research import search
from market import get_quote
mcp=MCPServer('ARK Research')

@mcp.tool()
def web_search(query: str) -> list[dict]:
    """Look up public web snippets through ARK's private SearXNG service."""
    return search(query)

@mcp.tool()
def market_quote(asset_class: str, symbol: str, provider: str = "auto") -> dict:
    """Fetch one read-only forex, stock or crypto quote with source provenance and time labels.
    This never executes trades. Some sources are delayed or need a private data key.
    """
    return get_quote(asset_class, symbol, provider)

if __name__ == '__main__':
    mcp.run(transport='stdio')
