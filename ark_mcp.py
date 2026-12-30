"""Local stdio MCP server. Explicit read-only public tools; no shell/mail access."""
try:
    from mcp.server.mcpserver import MCPServer  # pinned MCP 2.x in Codespaces
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # compatible older SDK
from research import search
from market import get_quote
from ark import calculate
from skills_catalog import recommend_skills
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

@mcp.tool()
def ark_capabilities() -> dict:
    """Describe ARK's current public capabilities and limitations; no private records or credentials."""
    from architecture import public_capabilities
    return public_capabilities()

@mcp.tool()
def development_skills(query: str) -> list[dict]:
    """Find at most three local, attributed development playbooks; no downloads or execution."""
    return recommend_skills(query, limit=3)

@mcp.tool()
def calculate_expression(expression: str) -> dict:
    """Calculate an explicit bounded arithmetic expression using exact rational numbers; never execute code."""
    return calculate(expression)

if __name__ == '__main__':
    mcp.run(transport='stdio')
