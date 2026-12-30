"""Owner-invoked MCP client for ARK's own reviewed local server only.

No dynamic discovery, remote installation, arbitrary process command or private
account access. External services in mcp_platforms.json are candidates, not
connected servers. The owner explicitly supplies exact tool arguments.
"""
from __future__ import annotations
import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parent
TOOLS = {
    'ark_capabilities': ({}, {}),
    'development_skills': ({'query':300}, {}),
    'calculate_expression': ({'expression':120}, {}),
    'web_search': ({'query':300}, {}),
    'market_quote': ({'asset_class':16, 'symbol':40}, {'provider':40}),
}
MAX_RESPONSE = 24000


def validate_call(name: str, arguments: dict) -> dict:
    if name not in TOOLS or type(arguments) is not dict:
        raise ValueError('Only named reviewed local ARK MCP tools are supported.')
    required, optional = TOOLS[name]
    if not required.keys() <= arguments.keys() or arguments.keys() - (required.keys() | optional.keys()):
        raise ValueError('Invalid exact tool arguments.')
    for key,value in arguments.items():
        if type(value) is not str or not value.strip() or len(value)> (required|optional)[key] or any(ord(c)<32 for c in value):
            raise ValueError('Tool argument is invalid or too long.')
    if name=='market_quote' and arguments['asset_class'] not in ('crypto','forex','stock'):
        raise ValueError('Asset class must be crypto, forex, or stock.')
    if name in ('web_search','development_skills') and re.search(r'(?i)(?:password|secret|api[_-]?key|authorization)\s*[:=]|[\w.+-]+@[\w.-]+\.[a-z]{2,}',arguments['query']):
        raise ValueError('Do not include private credentials or email addresses in a query.')
    return dict(arguments)

async def operate(session, name=None, arguments=None) -> dict:
    await session.initialize()
    found = await session.list_tools()
    names = sorted(t.name for t in found.tools)
    if set(names)!=set(TOOLS):
        raise RuntimeError('Local MCP server tool inventory differs from the reviewed allowlist.')
    if name is None:
        return {'server':'ARK local stdio','status':'handshake_verified','tools':names,'count':len(names),'external_accounts_connected':0}
    res=await session.call_tool(name,validate_call(name,arguments or {}))
    if getattr(res,'is_error',getattr(res,'isError',False)):
        return {'tool':name,'status':'tool_error','untrusted_data':True}
    data=res.model_dump(mode='json') if hasattr(res,'model_dump') else {'content':str(res)}
    encoded=json.dumps(data,ensure_ascii=False)
    if len(encoded)>MAX_RESPONSE:
        return {'tool':name,'status':'result_too_large','untrusted_data':True}
    return {'tool':name,'status':'completed','untrusted_data':True,'result':data}

async def local_session(name=None, arguments=None) -> dict:
    if name is not None: arguments=validate_call(name,arguments or {})
    # Start only the checked-in ARK stdio transport using this installed Python.
    # Never use an environment-supplied command or arbitrary repository source.
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    env={k:os.environ[k] for k in ('PATH','LANG','LC_ALL') if k in os.environ}
    if name=='market_quote' and 'ARK_TWELVEDATA_API_KEY' in os.environ:
        env['ARK_TWELVEDATA_API_KEY']=os.environ['ARK_TWELVEDATA_API_KEY']
    params=StdioServerParameters(command=sys.executable,args=[str(ROOT/'ark_mcp.py')],env=env)
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write) as session:
            return await asyncio.wait_for(operate(session,name,arguments), timeout=50)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--list',action='store_true')
    g.add_argument('--call',choices=sorted(TOOLS))
    p.add_argument('--args',default='{}',help='Exact owner-selected JSON arguments')
    a=p.parse_args()
    try:
        if len(a.args)>1500: raise ValueError('Tool arguments too long.')
        data=json.loads(a.args)
        if a.list and data!={}: raise ValueError('--list takes no arguments.')
        print(json.dumps(asyncio.run(local_session(a.call,data)),indent=2,ensure_ascii=False))
    except (ValueError, RuntimeError, TimeoutError, ImportError, OSError) as exc:
        p.exit(2, f'ARK MCP unavailable: {type(exc).__name__}\n')
if __name__=='__main__': main()
