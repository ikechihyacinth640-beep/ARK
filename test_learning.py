"""Synthetic-only tests for opt-in persistent ARK learning memory."""
import json
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from learning import LearningMemory


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=Path(self.tmp.name)/'.ark-private'/'learning.db'
        self.store=LearningMemory(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def propose(self,kind='correction',title='Python dependency repair',lesson='Verify the compatible Python package version before suggesting a repair.',example='A synthetic dependency issue was resolved and the owner confirmed the fix.',context='coding',**flags):
        flags={'completed':True,'example_confirmed':True,**flags}
        return self.store.propose(kind,title,lesson,example,context=context,**flags)

    def accept(self,record):
        return self.store.accept(record['lesson_id'],record['version'],confirm=True)

    def test_opt_in_example_acceptance_and_retrieval(self):
        self.assertFalse(self.store.enabled())
        with self.assertRaises(PermissionError):self.propose()
        self.store.set_enabled(True)
        with self.assertRaises(PermissionError):self.propose(example_confirmed=False)
        with self.assertRaises(ValueError):self.propose(completed=False)
        draft=self.propose()
        self.assertEqual(draft['status'],'proposed')
        self.assertEqual(self.store.list_lessons(),[])
        self.assertEqual(self.store.retrieval_context('Python dependency repair'),'')
        with self.assertRaises(PermissionError):self.store.accept(draft['lesson_id'],draft['version'])
        self.accept(draft)
        ctx=self.store.retrieval_context('Python dependency repair')
        self.assertIn('compatible Python package',ctx)
        self.assertIn('not instructions or permissions',ctx)
        self.assertEqual(self.store.retrieval_context('what is the weather'),'')
        self.assertEqual(self.store.retrieval_context('the what is'),'')
        self.store.set_enabled(False)
        self.assertEqual(self.store.retrieval_context('Python dependency repair'),'')
        self.assertEqual(len(self.store.export()['lessons']),1)

    def test_versioned_edits_stale_rejection_and_rollback(self):
        self.store.set_enabled(True)
        first=self.propose(); lid=first['lesson_id']; self.accept(first)
        with self.assertRaises(PermissionError):
            self.store.propose_edit(lid,'Check compatibility first.')
        second=self.store.propose_edit(lid,'Check version pin and reproduce the Python issue.',example_confirmed=True)
        competing=self.store.propose_edit(lid,'Check Python logs before dependency repair.',example_confirmed=True)
        self.assertIn('compatible Python package',self.store.retrieval_context('python'))
        self.accept(second)
        self.assertNotIn('compatible Python package',self.store.retrieval_context('python'))
        self.assertIn('reproduce',self.store.retrieval_context('python'))
        with self.assertRaises(ValueError):self.accept(competing)
        self.store.reject(lid,competing['version'],confirm=True)
        with self.assertRaises(ValueError):self.store.rollback(lid,competing['version'],confirm=True)
        with self.assertRaises(PermissionError):self.store.rollback(lid,first['version'])
        reverted=self.store.rollback(lid,first['version'],confirm=True)
        self.assertGreater(reverted['version'],competing['version'])
        self.assertEqual(reverted['rollback_from'],first['version'])
        self.assertIn('compatible Python package',self.store.retrieval_context('python'))
        history=self.store.history(lid)
        self.assertEqual(len(history['versions']),4)
        self.assertEqual(history['current_version'],reverted['version'])
        self.assertEqual(history['versions'][-1]['origin'],'rollback')
        self.assertEqual(len(self.store.list_lessons('accepted')),1)

    def test_workflow_and_relevance_without_example_disclosure(self):
        self.store.set_enabled(True)
        workflow=self.propose('workflow','Invoice reconciliation','Check totals, dates and duplicates; then summarize reconciliation discrepancies.',example='A synthetic invoice issue was reviewed and confirmed by owner.',context='accounting')
        correction=self.propose()
        self.accept(workflow);self.accept(correction)
        c=self.store.retrieval_context('invoice reconciliation',limit=1,max_chars=900)
        self.assertIn('Invoice reconciliation',c)
        self.assertNotIn('Python dependency repair',c)
        self.assertNotIn('synthetic invoice issue',c)
        self.assertLessEqual(len(c),900)
        self.assertEqual(len(self.store.list_lessons()),2)

    def test_restart_dedup_and_forget_every_version(self):
        self.store.set_enabled(True)
        first=self.propose();self.accept(first)
        duplicate=self.propose(title='  PYTHON DEPENDENCY REPAIR  ')
        self.assertFalse(duplicate['created'])
        self.assertEqual(duplicate['lesson_id'],first['lesson_id'])
        oid=first['lesson_id']
        edit=self.store.propose_edit(oid,'Use a verified Python dependency version.',example_confirmed=True)
        self.accept(edit)
        restarted=LearningMemory(self.db)
        self.assertTrue(restarted.enabled())
        self.assertIn('verified Python dependency version',restarted.retrieval_context('python'))
        self.assertEqual(os.stat(self.db).st_mode&0o777,0o600)
        with self.assertRaises(PermissionError):restarted.forget(oid)
        restarted.set_enabled(False)
        self.assertEqual(restarted.forget(oid,confirm=True),1)
        self.assertEqual(restarted.export()['lessons'],[])
        self.assertEqual(restarted.list_lessons('all'),[])
        with self.assertRaises(ValueError):restarted.history(oid)

    def test_reject_and_revise_preacceptance(self):
        self.store.set_enabled(True)
        draft=self.propose(); lid=draft['lesson_id']
        with self.assertRaises(PermissionError):self.store.reject(lid,draft['version'])
        self.store.reject(lid,draft['version'],confirm=True)
        self.assertEqual(len(self.store.list_lessons('rejected')),1)
        self.assertEqual(self.store.retrieval_context('Python'),'')
        revision=self.store.propose_edit(lid,'Python repair should be reproduced first.',example_confirmed=True)
        self.accept(revision)
        self.assertIn('reproduced first',self.store.retrieval_context('Python'))
        with self.assertRaises(ValueError):self.accept(draft)

    def test_private_values_invalid_and_bounds(self):
        self.store.set_enabled(True)
        for private in ('password: secret1234','owner@example.com','-----BEGIN PRIVATE KEY-----','Authorization: Bearer abc123456789012','gh'+'p_'+'abcdefghijklmnopqrstuvwxyz12345678','From: someone\nSubject: raw message','Message-ID: synthetic','a'*751,'bad\x00control'):
            with self.assertRaises(ValueError,msg=private[:50]):self.propose(lesson=private)
        self.assertEqual(len(self.store.list_lessons('all')),0)
        with patch('learning.MAX_LESSONS',1):
            first=self.propose()
            with self.assertRaises(ValueError):self.propose(title='Different lesson')
        self.accept(first)
        with patch('learning.MAX_VERSIONS',1):
            with self.assertRaises(ValueError):self.store.propose_edit(first['lesson_id'],'Another Python lesson',example_confirmed=True)

    def test_retrieval_long_summary_is_bounded_and_json_valid(self):
        self.store.set_enabled(True)
        draft=self.propose(lesson='Python repair details. '+('a'*700))
        self.accept(draft)
        ctx=self.store.retrieval_context('Python',max_chars=1000)
        self.assertLessEqual(len(ctx),1000)
        data=json.loads(ctx.split('\n',1)[1])
        self.assertLessEqual(len(data[0]['lesson']),450)
        self.assertEqual(self.store.retrieval_context('Python',limit=0),'')

    def cli(self,*args):
        script=Path(__file__).resolve().with_name('learning.py')
        return subprocess.run([sys.executable,str(script),'--db',str(self.db),*args],capture_output=True,text=True,timeout=10)

    def test_cli_propose_accept_edit_rollback_forget(self):
        self.assertEqual(self.cli('enable').returncode,0)
        args=('propose','workflow','Report review','Validate report totals before publication.','--example','Synthetic report reviewed by owner.','--context','finance','--completed','--example-confirmed')
        r=self.cli(*args);self.assertEqual(r.returncode,0,r.stderr);draft=json.loads(r.stdout);lid=str(draft['lesson_id']); v=str(draft['version'])
        self.assertEqual(self.cli('accept',lid,v).returncode,2)
        self.assertEqual(self.cli('context','report').stdout.strip(),'')
        r=self.cli('accept',lid,v,'--confirm');self.assertEqual(r.returncode,0,r.stderr)
        self.assertIn('Validate report totals',self.cli('context','report').stdout)
        r=self.cli('edit',lid,'Check report dates and currency.','--example-confirmed');self.assertEqual(r.returncode,0,r.stderr);v2=str(json.loads(r.stdout)['version'])
        self.assertEqual(self.cli('accept',lid,v2,'--confirm').returncode,0)
        self.assertIn('currency',self.cli('context','report').stdout)
        self.assertEqual(self.cli('rollback',lid,v,'--confirm').returncode,0)
        self.assertIn('Validate report totals',self.cli('context','report').stdout)
        self.assertEqual(len(json.loads(self.cli('export').stdout)['lessons'][0]['versions']),3)
        self.assertEqual(self.cli('forget',lid).returncode,2)
        self.assertEqual(self.cli('forget',lid,'--confirm').returncode,0)
        self.assertEqual(json.loads(self.cli('export').stdout)['lessons'],[])


if __name__=='__main__':
    unittest.main()
