import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from analysis import RESULT_VERSION, completed_result, review_candidates, select_candidates
from inference import ModelResponseError
from storage import write_json


class AnalysisRecoveryTests(unittest.TestCase):
    def test_failed_window_is_retriable_without_losing_other_approved_windows(self):
        with tempfile.TemporaryDirectory() as root:
            job=Path(root)
            for i in (0,1):
                t=i*240
                write_json(job/f'audio-{i:03d}.json',{'lines':[[t,t+10,'The pie was a lie.']]})
            ok={'kind':'chat','first':1,'last':1,'strength':5}
            ask=Mock(side_effect=[ModelResponseError('incomplete'),ok])
            missed=set()
            first=review_candidates(job,480,[],ask,Mock(),Mock(),deferred=missed)
            self.assertEqual(len(first),1)
            self.assertEqual(len(missed),1)
            self.assertFalse((job/next(iter(missed))).exists())
            retry=Mock(return_value=ok)
            self.assertEqual(len(review_candidates(job,480,[],retry,Mock(),Mock(),deferred=set())),2)
            self.assertEqual(retry.call_count,1)
            ask=Mock(side_effect=ModelResponseError('incomplete'))
            self.assertFalse(select_candidates(job,first,[],1,ask,Mock(),Mock(),deferred=set()))
            write_json(job/'result.json',{'version':RESULT_VERSION,'clips':first,'retry_pending':sorted(missed)})
            self.assertIsNone(completed_result(job))
            write_json(job/'result.json',{'version':RESULT_VERSION,'clips':first})
            self.assertEqual(completed_result(job)['clips'],first)

