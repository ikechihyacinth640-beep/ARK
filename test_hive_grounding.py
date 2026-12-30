import unittest
from hive_grounding import excerpts,reference_answer
from hive import HiveError

class Grounding(unittest.TestCase):
    def test_rank(self):self.assertEqual(excerpts('Which city is the capital of Nigeria?','Other cities: Port Harcourt. Abuja serves as Nigeria’s capital. More information.'),['Abuja serves as Nigeria’s capital.'])
    def test_format_words_do_not_displace_evidence(self):
        q='Answer with one word only: What is the capital of Nigeria?'
        text='Nigeria is one of Africa’s largest countries. Abuja serves as Nigeria’s capital.'
        self.assertEqual(excerpts(q,text)[0],'Abuja serves as Nigeria’s capital.')
    def fetch(self,url,**kwargs):return {'text':'Port Harcourt is a port city. Abuja serves as Nigeria’s capital.'}
    def test_wrong_model_not_promoted(self):
        r=reference_answer('What is the capital of Nigeria?\nURL: https://example.com',fetch=self.fetch,model=lambda *_:'Port Harcourt');self.assertIn('not independently supported',r['answer']);self.assertIn('Abuja',r['answer']);self.assertEqual(r['quality'],'provisional')
    def test_matching_model(self):
        r=reference_answer('What is the capital of Nigeria?\nURL: https://example.com',fetch=self.fetch,model=lambda *_:'Abuja');self.assertIn('literal source match',r['answer']);self.assertEqual(r['quality'],'provisional')
    def test_fail_closed(self):
        self.assertRaises(HiveError,reference_answer,'no source')
        self.assertRaises(ValueError,reference_answer,'Question\nURL: http://127.0.0.1/')
    def test_no_evidence(self):
        r=reference_answer('Where is Helsinki?\nURL: https://example.com',fetch=lambda *_ ,**__: {'text':'Other things.'},model=lambda *_:self.fail('model called'));self.assertIn('No matching passage',r['answer'])
if __name__=='__main__':unittest.main()
