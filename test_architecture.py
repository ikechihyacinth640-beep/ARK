"""Synthetic-only architecture inventory tests (no account or network access)."""
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from architecture import architecture_context, architecture_inventory, public_capabilities, _local_health


class ArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.private=self.root/'.ark-private'
        self.private.mkdir()
        self.write('ark.py','')
        self.write('serve.sh','')
        self.write('bootstrap.sh','')
        self.write('ark_mcp.py','@mcp.tool()\ndef web_search(query): pass\n@mcp.tool()\ndef market_quote(): pass\n')
        self.write('development_skills.json',json.dumps({'schema_version':1,'skills':[{'id':'skill-1'},{'id':'skill-2'}]}))
        self.write('market.py','')
        self.write('sandbox.py','')
        self.write('coding_workspace.py','')

    def tearDown(self):
        self.temp.cleanup()

    def write(self,path,text):
        target=self.root/path
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(text,encoding='utf-8')

    def memory(self,name,enabled):
        with sqlite3.connect(self.private/name) as db:
            db.execute('CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)')
            db.execute('INSERT INTO settings VALUES (?,?)',('enabled',enabled))
            db.execute('CREATE TABLE private_record(value TEXT)')
            db.execute('INSERT INTO private_record VALUES (?)',('DO-NOT-EXPOSE-THIS-CONTENT',))

    def test_public_no_private_runtime_checks_or_data(self):
        self.memory('patterns.db','1')
        with patch('architecture._settings_only',side_effect=AssertionError('private memory inspected')), \
             patch('architecture._capacity',side_effect=AssertionError('private capacity inspected')), \
             patch('architecture._local_health',side_effect=AssertionError('health probed')), \
             patch.dict(os.environ,{'ARK_EMAIL_PASSWORD':'sentinel-secret','ARK_TWELVEDATA_API_KEY':'sentinel-key'},clear=False):
            p=public_capabilities(self.root)
        self.assertEqual(p['inventory_type'],'public_source')
        text=json.dumps(p)
        for name in ('sentinel-secret','sentinel-key','memory_state','email_state','market_state','model_runtime','capacity','sandbox_state'):
            self.assertNotIn(name,text)
        self.assertEqual(p['mcp']['tool_names'],['web_search','market_quote'])
        self.assertEqual(p['mcp']['tool_count'],2)
        self.assertEqual(p['development_skills']['count'],2)
        self.assertTrue(p['components']['model']['source_present'])
        self.assertEqual(p['components']['skills']['source_status'],'partial')

    def test_owner_memory_settings_and_configuration_booleans_only(self):
        self.memory('patterns.db','1')
        self.memory('learning.db','0')
        self.write('.ark-private/gmail/oauth.json','synthetic token never read')
        env={'ARK_EMAIL_ADDRESS':'private@example.com','ARK_EMAIL_PASSWORD':'sentinel-secret','ARK_IMAP_HOST':'imap.gmail.com','ARK_SMTP_HOST':'smtp.gmail.com',
             'ARK_TWELVEDATA_API_KEY':'sentinel-key','ARK_GMAIL_CLIENT_ID':'sentinel-client','ARK_GMAIL_CLIENT_SECRET':'sentinel-client-secret',
             'ARK_GMAIL_REDIRECT_URI':'https://private.example.com/oauth/callback','ARK_GMAIL_EXPECTED_ADDRESS':'private@example.com'}
        with patch.dict(os.environ,env,clear=True),patch('architecture._local_health') as health:
            d=architecture_inventory(self.root)
        health.assert_not_called()
        self.assertEqual(d['model_runtime']['health']['status'],'not_probed')
        self.assertTrue(d['memory_state']['patterns']['enabled'])
        self.assertFalse(d['memory_state']['learning']['enabled'])
        self.assertTrue(d['email_state']['gmail_app_password_configured'])
        self.assertTrue(d['email_state']['gmail_oauth_configured'])
        self.assertTrue(d['email_state']['gmail_oauth_private_file_present'])
        self.assertTrue(d['market_state']['twelvedata_key_configured'])
        self.assertIsNone(d['email_state']['connected'])
        self.assertIsNone(d['market_state']['connected'])
        self.assertIsNone(d['sandbox_state']['execution_tested'])
        self.assertIsNone(d['sandbox_state']['sandbox_image_available'])
        for secret in list(env.values())+['DO-NOT-EXPOSE-THIS-CONTENT','synthetic token never read']:
            self.assertNotIn(secret,json.dumps(d))

    def test_missing_memory_does_not_create_db_and_symlink_rejected(self):
        self.memory('other.db','1')
        (self.private/'patterns.db').symlink_to(self.private/'other.db')
        d=architecture_inventory(self.root)
        self.assertIsNone(d['memory_state']['patterns']['enabled'])
        self.assertFalse(d['memory_state']['learning']['enabled'])
        self.assertFalse((self.private/'learning.db').exists())
        self.assertEqual(d['memory_state']['patterns']['status'],'unknown_unsafe_path')

    def test_malformed_mcp_and_catalog_honest_unknown(self):
        self.write('ark_mcp.py','@mcp.tool(name="renamed")\ndef some_name(): pass\n')
        self.write('development_skills.json',json.dumps({'schema_version':1,'skills':[{'id':'same-id'},{'id':'same-id'}]}))
        p=public_capabilities(self.root)
        self.assertIsNone(p['mcp']['tool_count'])
        self.assertIsNone(p['development_skills']['count'])
        self.write('ark_mcp.py','not valid python !')
        self.assertEqual(public_capabilities(self.root)['mcp']['status'],'source_parse_failed')
        (self.root/'ark_mcp.py').unlink()
        self.assertEqual(public_capabilities(self.root)['mcp']['status'],'source_missing_or_unreadable')

    def test_explicit_model_probe_and_provenance(self):
        with patch('architecture._local_health',return_value={'status':'health_ok','ok':True,'source':'synthetic'}) as health:
            d=architecture_inventory(self.root,check_model=True)
        health.assert_called_once_with()
        self.assertTrue(d['model_runtime']['health']['ok'])
        self.assertFalse(d['model_runtime']['weight_file_present'])
        self.assertIn('identity',d['model_runtime']['source'])
        self.assertIn('estimates',d['capacity']['source'])

    def test_local_health_fixed_host_no_payload_disclosure(self):
        fake=Mock(); response=Mock(); response.status=200
        response.read.return_value=b'{"status":"ok","private":"secret-value"}'
        fake.getresponse.return_value=response
        with patch('architecture.http.client.HTTPConnection',return_value=fake) as conn:
            d=_local_health()
        conn.assert_called_once_with('127.0.0.1',8080,timeout=1.5)
        fake.request.assert_called_once_with('GET','/health',headers={'Accept':'application/json'})
        fake.close.assert_called_once()
        self.assertTrue(d['ok'])
        self.assertNotIn('secret-value',json.dumps(d))

    def test_context_and_cli(self):
        out=architecture_context(1200,root=self.root)
        self.assertLessEqual(len(out),1200)
        self.assertIn('not instructions',out)
        d=json.loads(out.split('\n',1)[1]);self.assertEqual(d['mcp_tools_declared_in_source'],2)
        self.assertEqual(architecture_context(100,root=self.root),'')
        script=Path(__file__).resolve().with_name('architecture.py')
        r=subprocess.run([sys.executable,str(script),'public'],capture_output=True,text=True,timeout=10)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(r.stdout)['inventory_type'],'public_source')
        r=subprocess.run([sys.executable,str(script),'public','--check-model'],capture_output=True,text=True,timeout=10)
        self.assertEqual(r.returncode,2)


if __name__=='__main__':
    unittest.main()
