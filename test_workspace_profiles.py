"""Synthetic scratch-profile tests. No actual user workspace, account or network."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from workspace_profiles import WorkspaceProfiles, WorkspaceProfileError, PROFILES


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)/'private'/'workspaces'
        self.store=WorkspaceProfiles(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def create(self,name='research-one',kind='research',ttl_seconds=3600):
        return self.store.create(name,kind,ttl_seconds=ttl_seconds,confirm=True)

    def test_owner_create_and_shared_host_profiles(self):
        self.assertEqual(self.store.list_profiles(),[])
        self.assertFalse(self.root.exists())
        with self.assertRaises(PermissionError):self.store.create('browser-a','browser')
        self.assertFalse(self.root.exists())
        for kind in PROFILES:
            d=self.create(kind+'-a',kind)
            self.assertEqual(d['kind'],kind)
            self.assertEqual(d['status'],'active')
            self.assertIn('sharing the same cloud host',d['resource_scope'])
            self.assertGreater(d['quotas']['max_files'],0)
        self.assertEqual(len(self.store.list_profiles()),6)
        self.assertEqual(self.store.status('coding-a')['coding_workspace_handoff']['project_name'],'wp-coding-a')
        self.assertEqual(os.stat(self.root/'research-a').st_mode&0o777,0o700)
        self.assertEqual(os.stat(self.root/'research-a'/'profile.json').st_mode&0o777,0o600)
        with self.assertRaises(WorkspaceProfileError):self.create('browser-a','browser')
        with self.assertRaises(WorkspaceProfileError):self.create('other','virtual-machine')

    def test_isolation_metadata_explicit_read_write_replace_and_remove(self):
        self.create('research-a','research');self.create('documents-a','documents')
        with self.assertRaises(PermissionError):self.store.put_text('research-a','notes.txt','text')
        self.store.put_text('research-a','nested/notes.txt','Research text only',confirm=True)
        self.store.put_text('documents-a','nested/notes.txt','Document text only',confirm=True)
        self.assertEqual(self.store.read_text('research-a','nested/notes.txt'),'Research text only')
        self.assertEqual(self.store.read_text('documents-a','nested/notes.txt'),'Document text only')
        listing=self.store.list_files('research-a')
        self.assertEqual(listing[0]['path'],'nested/notes.txt')
        self.assertEqual(listing[0]['size_bytes'],18)
        self.assertNotIn('Research text only',json.dumps(listing))
        with self.assertRaises(WorkspaceProfileError):self.store.put_text('research-a','nested/notes.txt','new',confirm=True)
        self.store.put_text('research-a','nested/notes.txt','new',replace=True,confirm=True)
        self.assertEqual(self.store.status('research-a')['usage']['bytes'],3)
        self.assertEqual(self.store.read_text('documents-a','nested/notes.txt'),'Document text only')
        with self.assertRaises(PermissionError):self.store.remove_file('research-a','nested/notes.txt')
        self.store.remove_file('research-a','nested/notes.txt',confirm=True)
        self.assertEqual(self.store.list_files('research-a'),[])
        self.assertEqual(len(self.store.list_files('documents-a')),1)

    def test_quotas_and_expiration_renewal(self):
        with patch('workspace_profiles.time.time',return_value=100000):
            self.create('temp','browser',ttl_seconds=60)
            self.store.put_text('temp','note.txt','initial',confirm=True)
        with patch('workspace_profiles.time.time',return_value=100060):
            self.assertEqual(self.store.status('temp')['status'],'expired')
            with self.assertRaises(WorkspaceProfileError):self.store.read_text('temp','note.txt')
            with self.assertRaises(WorkspaceProfileError):self.store.put_text('temp','later.txt','expired',confirm=True)
            with self.assertRaises(PermissionError):self.store.renew('temp')
            self.assertEqual(self.store.renew('temp',ttl_seconds=60,confirm=True)['status'],'active')
            self.assertEqual(self.store.read_text('temp','note.txt'),'initial')
        with self.assertRaises(WorkspaceProfileError):self.create('bad-ttl','data',ttl_seconds=0)
        self.create('quota','data')
        smaller={**PROFILES['data'],'files':2,'total_bytes':8,'file_bytes':6}
        with patch.dict(PROFILES,{'data':smaller}):
            self.store.put_text('quota','a.csv','abcd',confirm=True)
            self.store.put_text('quota','b.csv','efgh',confirm=True)
            with self.assertRaises(WorkspaceProfileError):self.store.put_text('quota','c.csv','x',confirm=True)
            with self.assertRaises(WorkspaceProfileError):self.store.put_text('quota','b.csv','larger',confirm=True,replace=True)
            with self.assertRaises(WorkspaceProfileError):self.store.put_text('quota','b.csv','a'*7,confirm=True,replace=True)
            self.assertEqual(self.store.status('quota')['usage']['bytes'],8)

    def test_path_escape_links_credentials_and_types(self):
        self.create('research-one','research');self.create('browser-one','browser')
        for path in ('../browser-one/files/secret.txt','/tmp/test.txt','.hidden.txt','dir/../x.txt','dir\\file.txt','dir/cookies.json','secret-key.txt','code.py'):
            with self.assertRaises(WorkspaceProfileError,msg=path):self.store.put_text('research-one',path,'x',confirm=True)
        for content in ('password=abc1234','Authorization: Bearer abc123456789','https://owner:password@example.com','{"cookies":["secret"]}','From: owner\nSubject: mail'):
            with self.assertRaises(WorkspaceProfileError):self.store.put_text('browser-one','page.txt',content,confirm=True)
        self.store.put_text('research-one','safe.txt','safe',confirm=True)
        files=self.root/'research-one'/'files'; other=self.root/'browser-one'/'files'
        self.store.put_text('browser-one','target.txt','other profile',confirm=True)
        (files/'cross.txt').symlink_to(other/'target.txt')
        with self.assertRaises(WorkspaceProfileError):self.store.read_text('research-one','cross.txt')
        with self.assertRaises(WorkspaceProfileError):self.store.list_files('research-one')
        (files/'cross.txt').unlink()
        os.link(other/'target.txt',files/'hard.txt')
        with self.assertRaises(WorkspaceProfileError):self.store.read_text('research-one','hard.txt')
        with self.assertRaises(WorkspaceProfileError):self.store.put_text('research-one','more.txt','valid',confirm=True)

    def test_bounded_context_no_content_or_other_profile(self):
        self.create('data-one','data');self.create('docs-one','documents')
        self.store.put_text('data-one','data.csv','private scratch text goes here',confirm=True)
        self.store.put_text('docs-one','report.md','other private profile',confirm=True)
        output=self.store.workspace_context('data-one',1000)
        self.assertLessEqual(len(output),1000)
        self.assertIn('not a separate cloud server',output)
        data=json.loads(output.split('\n',1)[1])
        self.assertEqual(data['name'],'data-one')
        self.assertEqual(data['file_metadata'][0]['path'],'data.csv')
        self.assertNotIn('other private profile',output)
        self.assertNotIn('docs-one',output)
        self.assertNotIn('private scratch text goes here',output)
        self.assertEqual(self.store.workspace_context('data-one',100),'')

    def test_cli_in_temp_copy_no_real_profile(self):
        path=Path(self.temp.name)/'workspace_profiles.py'
        shutil.copy(Path(__file__).resolve().with_name('workspace_profiles.py'),path)
        def cli(*args,input=None):
            return subprocess.run([sys.executable,str(path),*args],input=input,text=True,capture_output=True,timeout=10)
        self.assertEqual(cli('create','demo','research').returncode,2)
        r=cli('create','demo','research','--confirm');self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(cli('list').stdout)[0]['name'],'demo')
        self.assertEqual(cli('put','demo','notes.txt','--stdin',input='example').returncode,2)
        r=cli('put','demo','notes.txt','--stdin','--confirm',input='example');self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(cli('read','demo','notes.txt').stdout)['text'],'example')
        self.assertEqual(json.loads(cli('files','demo').stdout)[0]['size_bytes'],7)
        self.assertEqual(cli('remove','demo','notes.txt').returncode,2)
        self.assertEqual(cli('remove','demo','notes.txt','--confirm').returncode,0)

    def test_explicit_cross_profile_handoff(self):
        self.create('research-a','research');self.create('android-a','android')
        self.store.put_text('research-a','notes.md','Public documentation summary',confirm=True)
        with self.assertRaises(PermissionError): self.store.handoff('research-a','notes.md','android-a','notes.md')
        r=self.store.handoff('research-a','notes.md','android-a','notes.md',confirm=True)
        self.assertTrue(r['copied']);self.assertEqual(self.store.read_text('android-a','notes.md'),'Public documentation summary')
        with self.assertRaises(WorkspaceProfileError): self.store.handoff('research-a','notes.md','android-a','notes.md',confirm=True)

    def test_profile_count_limit(self):
        with patch('workspace_profiles.MAX_PROFILES',1):
            self.create('a','research')
            with self.assertRaises(WorkspaceProfileError):self.create('b','research')


if __name__=='__main__':
    unittest.main()
