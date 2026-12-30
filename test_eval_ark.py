import unittest
from eval_ark import evaluate, score
class EvaluationTest(unittest.TestCase):
    def test_exact(self):
        self.assertTrue(score('Answer: 102.', '102'))
        self.assertFalse(score('102 or 105', '102'))
        self.assertFalse(score('unknown', 'no'))
    def test_bounds(self):
        with self.assertRaises(ValueError): evaluate('fast', 0, lambda q: 'x')
    def test_partial_and_error(self):
        r=evaluate('fast',2,lambda q:'102')
        self.assertEqual(r['exact_matches'],1)
        self.assertEqual(r['total'],2)
        def fail(q):raise RuntimeError('private content')
        r=evaluate('fast',1,fail)
        self.assertEqual(r['cases'][0]['error'],'RuntimeError')
        self.assertNotIn('private content', str(r))
if __name__=='__main__':unittest.main()
