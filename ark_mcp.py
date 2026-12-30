"""Local stdio MCP server. Explicit read-only search tool; no shell access."""
from mcp.server.mcpserver import MCPServer
from research import search
mcp=MCPServer('ARK Research')

@mcp.tool()
def web_search(query: str) -> list[dict]:
    """Look up public web snippets through ARK's private SearXNG service."""
    return search(query)

if __name__ == '__main__':
    mcp.run(transport='stdio')
