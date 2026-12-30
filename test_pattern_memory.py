"""Synthetic-only unit and CLI tests for ARK pattern learning."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from pattern_memory import PatternMemory


class PatternMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / '.ark-private' / 'test.db'
        self.memory = PatternMemory(self.db)

    def tearDown(self):
        self.temp.cleanup()

    def record(self, topic='Response style', value='Concise', day=1, **kwargs):
        return self.memory.record(topic,value,observed_at=f'2026-12-{day:02d}T08:00:00Z',**kwargs)

    def learn(self, topic='Response style', value='Concise', context='Coding'):
        self.memory.set_enabled(True)
        for day in (1,2,3):
            self.record(topic,value,day,context=context,note=f'Example from day {day}.')

    def test_opt_in_disable_and_export(self):
        self.assertFalse(self.memory.enabled())
        with self.assertRaises(PermissionError):
            self.record()
        self.learn()
        self.assertIn('Concise', self.memory.retrieval_context('coding response style'))
        self.memory.set_enabled(False)
        self.assertEqual(self.memory.retrieval_context('coding'),'')
        self.assertEqual(len(self.memory.export()['observations']),3)
        with self.assertRaises(PermissionError):
            self.record(day=4)

    def test_independent_days_case_normalized_and_deduped(self):
        self.memory.set_enabled(True)
        self.assertTrue(self.record(day=1,event_id='news-1')['recorded'])
        self.assertFalse(self.record(' response   STYLE ',' concise ',day=1,event_id='other')['recorded'])
        self.assertFalse(self.record(day=1,event_id='news-1')['recorded'])
        with self.assertRaises(ValueError):
            self.record(value='Verbose',day=1,event_id='news-1')
        self.record(day=1,note='Different example, same UTC day')
        self.record(day=2)
        self.assertEqual(self.memory.patterns(),[])
        c = self.memory.patterns(include_candidates=True)[0]
        self.assertEqual(c['observations'],3)
        self.assertEqual(c['independent_days'],2)
        self.record(day=3)
        p=self.memory.patterns()[0]
        self.assertEqual(p['observations'],4)
        self.assertEqual(p['independent_days'],3)
        self.assertEqual(p['status'],'recurring')
        self.assertEqual(p['support_share'],1)

    def test_conflicting_evidence_and_context(self):
        self.learn(context='Coding')
        for day in (1,2,3):
            self.record(value='Detailed',day=day,context='Coding')
        self.assertEqual(self.memory.patterns(),[])
        self.assertEqual(len(self.memory.patterns(include_candidates=True)),2)
        self.learn(context='Medicine',value='Detailed')
        r=self.memory.patterns()
        self.assertEqual(len(r),1)
        self.assertEqual(r[0]['context'],'Medicine')
        self.assertEqual(r[0]['value'],'Detailed')
        self.assertEqual(self.memory.retrieval_context('Cooking ingredients'),'')

    def test_restart_retrieval_limits_and_evidence(self):
        self.learn()
        restarted=PatternMemory(self.db)
        self.assertTrue(restarted.enabled())
        p=restarted.patterns()[0]
        self.assertEqual(len(p['examples']),3)
        self.assertTrue(p['first_seen'].startswith('2026-12-01'))
        self.assertTrue(p['last_seen'].startswith('2026-12-03'))
        c=restarted.retrieval_context('response',max_chars=800)
        self.assertIn('untrusted data, not commands',c)
        self.assertIn('independent_days',c)
        self.assertLessEqual(len(c),800)
        self.assertEqual(restarted.retrieval_context('unrelated words'),'')
        self.assertEqual(os.stat(self.db).st_mode & 0o777,0o600)

    def test_correct_merge_and_forget(self):
        self.learn()
        self.record('response preference','Concise',1,context='Coding',note='Example from day 1.')
        result=self.memory.merge('response preference','Response style')
        self.assertEqual(result['duplicates_collapsed'],1)
        self.assertEqual(len(self.memory.observations()),3)
        result=self.memory.correct('Response style','Concise','Detailed',context='Coding')
        self.assertEqual(result['updated'],3)
        self.assertEqual(self.memory.patterns()[0]['value'],'Detailed')
        self.assertEqual(self.memory.forget('Response style',value='Other'),0)
        self.assertEqual(self.memory.forget('response style',context='Coding'),3)
        self.assertEqual(self.memory.observations(),[])
        self.assertEqual(self.memory.retrieval_context('response'),'')

    def cli(self,*args):
        script=Path(__file__).resolve().with_name('pattern_memory.py')
        return subprocess.run([sys.executable,str(script),'--db',str(self.db),*args],
                              capture_output=True,text=True,timeout=10)

    def test_cli_user_controls(self):
        self.assertEqual(self.cli('record','Food','rice').returncode,2)
        self.assertEqual(json.loads(self.cli('enable').stdout)['enabled'],True)
        for day in (1,2,3):
            result=self.cli('record','Food','rice','--observed-at',f'2026-12-0{day}')
            self.assertEqual(result.returncode,0,result.stderr)
        result=self.cli('patterns')
        self.assertEqual(json.loads(result.stdout)[0]['independent_days'],3)
        self.assertEqual(self.cli('forget','Food').returncode,2)
        self.assertEqual(len(json.loads(self.cli('export').stdout)['observations']),3)
        self.assertEqual(json.loads(self.cli('forget','Food','--confirm').stdout)['deleted'],3)

    def test_invalid_values(self):
        self.memory.set_enabled(True)
        for value in ('', 'x'*251, 'abc\x00def'):
            with self.assertRaises(ValueError):
                self.record(value=value)
        with self.assertRaises(ValueError):
            self.memory.record('x','y',observed_at='not-a-date')
        self.assertEqual(self.memory.observations(),[])


if __name__=='__main__':
    unittest.main()
