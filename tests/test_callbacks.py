import tempfile
import unittest
from pathlib import Path
from callbacks import source_callbacks
from story_cut import suggest_callback_cut
from unittest.mock import Mock
from storage import write_json


class CallbackTests(unittest.TestCase):
    def test_audition_draft_repairs_bad_line_indices_using_the_matched_phrase(self):
        with tempfile.TemporaryDirectory() as tmp:
            job=Path(tmp)
            rows=[[0,2,'Oh yeah.'],[3,6,'I bought a laptop.'],[6,9,'Meet my Chinese girlfriend.'],
                  [9,13,'You must say my Chinese girlfriend.'],[22,26,'Can my Chinese girlfriend handle it?'],[26,28,'She is struggling.']]
            write_json(job/'audio-000.json',{'lines':rows})
            clip={'category':'chat','basis':'transcript','start':0,'end':15}
            ask=Mock(return_value={'first':'S01','last':'S01','callback':'R1'})
            plan=suggest_callback_cut(job,clip,rows,40,240,[],ask)
            self.assertEqual(plan['ranges'],[[3000,13000],[22000,28000]])
            self.assertEqual(suggest_callback_cut(job,clip,rows,40,240,[],ask),plan)
            self.assertEqual(ask.call_count,1)
            self.assertIsNone(suggest_callback_cut(job,clip,rows,40,240,[(20,32)],ask))

    def test_distant_payoff_includes_the_next_short_response(self):
        with tempfile.TemporaryDirectory() as tmp:
            job=Path(tmp)
            write_json(job/'audio-000.json',{'lines':[[1,4,'Meet my Chinese girlfriend.'],[4,7,'I mean my Chinese girlfriend.'],
                         [13,15,'What do you guys think?'],[21,24,'Can my Chinese girlfriend handle this?'],
                         [24,26,"She is struggling."],[26,28,'Anyway, a new topic.']]})
            hits=source_callbacks(job, [(1000,7000)], 100000, 240000)
            self.assertEqual([(c['start'],c['end'],c['phrase']) for c in hits],[(21,26,'chinese girlfriend')])
            self.assertFalse(source_callbacks(job, [(13000,15000)], 100000, 240000))
            self.assertFalse(source_callbacks(job, [(1000,7000)], 20000, 240000))

