import tempfile, unittest, os, zipfile, hashlib, json
from pathlib import Path
from unittest.mock import patch, MagicMock
from contextlib import contextmanager
import android_workspace as a
import android_setup as s

class LocalAndroidTests(unittest.TestCase):
    def test_owner_approval(self):
        for f in (a.build_demo,a.cycle_demo,s.install):
            with self.assertRaises(PermissionError): f()
        with self.assertRaises(PermissionError): s.install(approved=True)
    def test_build_env_excludes_secrets(self):
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{'GITHUB_TOKEN':'example','ARK_GMAIL_APP_PASSWORD':'dummy','ARK_TWELVEDATA_API_KEY':'dummy'}):
            root=Path(temp);job=root/'job';job.mkdir();env=a.build_environment(root,job,Path('/sdk'),Path('/jdk'))
            for key in ('GITHUB_TOKEN','ARK_GMAIL_APP_PASSWORD','ARK_TWELVEDATA_API_KEY'):self.assertNotIn(key,env)
            self.assertEqual(env['ANDROID_HOME'],'/sdk'); self.assertEqual(env['JAVA_HOME'],'/jdk')
    def test_zip_checksum_and_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); p=root/'tool.zip';dest=root/'out';dest.mkdir()
            with zipfile.ZipFile(p,'w') as z:z.writestr('safe.txt','test')
            with self.assertRaises(RuntimeError):s.archive_install(p,dest,'0'*64,'sha256')
            s.archive_install(p,dest,s.hash_file(p,'sha256'),'sha256');self.assertEqual((dest/'safe.txt').read_text(),'test')
            with zipfile.ZipFile(p,'w') as z:z.writestr('../escape','test')
            with self.assertRaises(RuntimeError):s.archive_install(p,dest,s.hash_file(p,'sha256'),'sha256')
    def test_metadata_pinned_linux(self):
        with tempfile.TemporaryDirectory() as d:
            meta=Path(d)/'meta';meta.write_text('<root><remotePackage path="cmdline-tools;12.0"><archives><archive><host-os>linux</host-os><complete><url>commandlinetools-linux-11076708_latest.zip</url><checksum>'+('a'*40)+'</checksum></complete></archive></archives></remotePackage></root>')
            self.assertEqual(s.android_archive(meta),('commandlinetools-linux-11076708_latest.zip','a'*40,'sha1'))
            meta.write_text('<root/>'); self.assertRaises(RuntimeError,s.android_archive,meta)
    def test_sequential_cycle(self):
        events=[]
        @contextmanager
        def session(**kwargs):
            events.append('model-start');yield {};events.append('model-stop')
        def build(**kwargs):events.append('build');return {'status':'verified-debug-apk','apk_path':'private','signature_verified':True,'package':'org.ark.demo','permissions':0,'min_sdk':23,'target_sdk':35}
        with patch('android_workspace.managed_model_session',session),patch('android_workspace.build_demo',build),patch('ark.answer',return_value='reviewed') as ai:
            result=a.cycle_demo(approved=True);self.assertEqual(events,['model-start','model-stop','build','model-start','model-stop'])
            self.assertTrue(result['local_workloads_sequential']);self.assertNotIn('apk_path',ai.call_args.kwargs['external_context']);self.assertEqual(result['status'],'complete');self.assertFalse(result['review']['evidence']['device_tested'])
    def test_review_does_not_invent_success(self):
        d=a.deterministic_review({'status':'verified-debug-apk','signature_verified':False})
        self.assertEqual(d['status'],'not-verified');self.assertFalse(d['release_signed']);self.assertFalse(d['device_tested'])
        with self.assertRaises(PermissionError): a.review_demo('a'*32)
        with self.assertRaises(ValueError): a.review_demo('../private',approved=True)

    def test_build_guard_missing_toolchain(self):
        with patch('android_workspace.toolchain',return_value=(None,None,None)):
            with self.assertRaises(RuntimeError):a.build_demo(approved=True)

if __name__=='__main__':unittest.main()
