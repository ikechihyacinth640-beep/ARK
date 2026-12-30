import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock
from mcp_client import TOOLS, validate_call, operate

class TestMCPClient(unittest.TestCase):
    def test_owner_arguments_only(self):
        self.assertEqual(validate_call('calculate_expression',{'expression':'17*6'}),{'expression':'17*6'})
        for name,args in [('shell',{}),('ark_capabilities',{'password':'x'}),('web_search',{'query':'email@example.com'}),('market_quote',{'asset_class':'trade','symbol':'BTC'}),('calculate_expression',{'expression':'x'*121})]:
            with self.assertRaises(ValueError): validate_call(name,args)
    def session(self,names=None):
        s=AsyncMock(); s.list_tools.return_value=SimpleNamespace(tools=[SimpleNamespace(name=n) for n in (names if names is not None else TOOLS)])
        return s
    def test_inventory_exactness(self):
        s=self.session(); r=asyncio.run(operate(s));self.assertEqual(r['count'],5);s.call_tool.assert_not_called()
        bad=self.session(['shell']);
        with self.assertRaises(RuntimeError): asyncio.run(operate(bad,'calculate_expression',{'expression':'1+1'}))
        bad.call_tool.assert_not_called()
    def test_tool_untrusted_and_no_unknown_arguments(self):
        s=self.session();s.call_tool.return_value=SimpleNamespace(isError=False)
        r=asyncio.run(operate(s,'calculate_expression',{'expression':'1+1'}));self.assertEqual(r['status'],'completed');self.assertTrue(r['untrusted_data'])
        s.call_tool.assert_awaited_once_with('calculate_expression',{'expression':'1+1'})
        s.call_tool.reset_mock()
        with self.assertRaises(ValueError): asyncio.run(operate(s,'calculate_expression',{'expression':'1+1','extra':'x'}))
        s.call_tool.assert_not_called()
    def test_error_payload_not_exposed(self):
        s=self.session();s.call_tool.return_value=SimpleNamespace(isError=True,content='private detail')
        r=asyncio.run(operate(s,'calculate_expression',{'expression':'1+1'}));self.assertEqual(r['status'],'tool_error');self.assertNotIn('private detail',str(r))
        s.call_tool.return_value=SimpleNamespace(is_error=True,content='private detail')
        r=asyncio.run(operate(s,'calculate_expression',{'expression':'1+1'}));self.assertEqual(r['status'],'tool_error');self.assertNotIn('private detail',str(r))
if __name__=='__main__':unittest.main()
