import asyncio,sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
async def run():
    async with stdio_client(StdioServerParameters(command=sys.executable,args=['ark_mcp.py'])) as (r,w):
        async with ClientSession(r,w) as session:
            await session.initialize()
            tools=await session.list_tools()
            assert any(t.name=='web_search' for t in tools.tools)
            print('MCP stdio handshake and tool listing PASS')
asyncio.run(run())
