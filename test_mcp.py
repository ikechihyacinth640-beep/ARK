import asyncio,sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
async def run():
    async with stdio_client(StdioServerParameters(command=sys.executable,args=['ark_mcp.py'])) as (r,w):
        async with ClientSession(r,w) as session:
            await session.initialize()
            tools=await session.list_tools()
            names={t.name for t in tools.tools}
            expected={'web_search','market_quote','ark_capabilities','development_skills','calculate_expression'}
            assert names==expected,(names,expected)
            answer=await session.call_tool('calculate_expression',{'expression':'17*6'})
            assert not getattr(answer,'is_error',getattr(answer,'isError',False))
            assert '102' in str(answer)
            print('MCP stdio handshake, exactly five tools and arithmetic call PASS')
asyncio.run(run())
