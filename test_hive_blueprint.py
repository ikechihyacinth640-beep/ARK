import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from hive_blueprint import compare
from hive_local import LocalLedger
from hive_retrieval import retrieve

class BlueprintTests(unittest.TestCase):
    def test_same_questions_and_budgets(self):
        model=Mock(side_effect=['no','no','75','74'])
        result=compare(model,count=2,max_tokens=384)
        self.assertEqual(result['ordinary_exact_matches'],1)
        self.assertEqual(result['thinking_exact_matches'],2)
        self.assertFalse(result['automatic_activation'])
        for a,b in zip(model.call_args_list[::2],model.call_args_list[1::2]):
            self.assertEqual(a.kwargs['prompt'],b.kwargs['prompt'])
            self.assertEqual(a.kwargs['max_tokens'],b.kwargs['max_tokens'])
            self.assertNotEqual(a.kwargs['thinking'],b.kwargs['thinking'])
    def test_no_raw_thinking_or_error_details(self):
        result=compare(Mock(side_effect=['<think>private</think>no',RuntimeError('private')]),count=1)
        self.assertNotIn('private',json.dumps(result))
        self.assertEqual(result['thinking_exact_matches'],0)
        self.assertEqual(result['ordinary_exact_matches'],0)
    def test_invalid_limits(self):
        with self.assertRaises(ValueError):compare(Mock(),count=5)
        with self.assertRaises(ValueError):compare(Mock(),seconds=1000)

class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/'ledger.sqlite3'
    def tearDown(self): self.temp.cleanup()
    def test_migrate_existing_notes(self):
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE memory (id TEXT PRIMARY KEY, note TEXT NOT NULL, created TEXT NOT NULL)')
            db.execute('INSERT INTO memory VALUES (?,?,?)',('old','Abuja campus innovation team','2026-01-01'))
        self.assertEqual(LocalLedger(self.path).memory('Abuja campus'),['Abuja campus innovation team'])
    def test_retrieve_older_notes_and_forget(self):
        ledger=LocalLedger(self.path)
        if not ledger.fts_available:self.skipTest('SQLite FTS5 unavailable')
        key=ledger.note('Rare quantum spectroscopy result')
        with ledger.db() as db:
            db.executemany('INSERT INTO memory VALUES (?,?,?)',[(str(i),'General unrelated study note','2026-12-31') for i in range(105)])
        self.assertEqual(ledger.memory('quantum spectroscopy'),['Rare quantum spectroscopy result'])
        self.assertEqual(ledger.memory('what is my information'),[])
        self.assertTrue(ledger.delete_note(key))
        self.assertEqual(LocalLedger(self.path).memory('quantum spectroscopy'),[])
    def test_stopwords_and_injection(self):
        ledger=LocalLedger(self.path)
        ledger.note('This is a piano lesson')
        ledger.note('This is a budget note')
        self.assertEqual(ledger.memory('what is my budget?'),['This is a budget note'])
        self.assertEqual(ledger.memory('") OR *; DROP TABLE memory'),[])
        with ledger.db() as db:
            self.assertEqual(retrieve(db,'budget',fts_available=False),['This is a budget note'])
