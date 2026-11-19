import unittest
from window_adapter import adapt
from test_window_adapter import window
from review_guard import grounding_problems

class GuardTests(unittest.TestCase):
    def setUp(self):self.record,_=adapt(window())
    def test_preserved_hallucination_is_rejected(self):
        reply=dict(summary="The patient reported symptoms of cough and shortness of breath. Oxygen saturation was measured at 97%.",key_findings=[])
        self.assertTrue(grounding_problems(reply,self.record))
    def test_missingness_and_questions_are_allowed(self):
        reply=dict(summary="Symptoms were not provided. Audio was not processed for cough detection.",key_findings=[],follow_up_questions=["Any cough?"])
        self.assertEqual(grounding_problems(reply,self.record),[])
    def test_unprocessed_negative_cough_rejected(self):
        self.assertTrue(grounding_problems(dict(summary="No cough events were detected.",key_findings=[]),self.record))

if __name__=='__main__':unittest.main()
