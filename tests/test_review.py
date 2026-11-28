import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from review import ReviewStore
from transcript import suggest_review_points


class ReviewDraftTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.job = Path(temporary.name) / 'jobs' / 'test-replay'
        self.clip = {'category': 'game', 'start': 100.25, 'end': 130, 'title': '游戏片段'}

    def test_status_and_bounds_survive_reopening_and_new_title(self):
        store = ReviewStore(self.job)
        store.save(self.clip, state='keep')
        store.save(self.clip, bounds=(98000, 133200))
        renamed_clip = {**self.clip, 'title': '新标题'}
        reopened = ReviewStore(self.job)
        self.assertEqual(reopened.state(renamed_clip), 'keep')
        self.assertEqual(reopened.bounds(renamed_clip), (98000, 133200))
        self.assertEqual(reopened.effective_clip(renamed_clip)['end'], 133.2)
        self.assertEqual(reopened.merged_clips([renamed_clip]), [renamed_clip])
        self.assertEqual(reopened.merged_clips([]), [self.clip])

    def test_edits_from_another_window_keep_the_existing_decision(self):
        first, second = ReviewStore(self.job), ReviewStore(self.job)
        first.save(self.clip, state='context')
        second.save(self.clip, bounds=(100250, 133200))
        self.assertEqual(second.state(self.clip), 'context')
        self.assertEqual(second.bounds(self.clip), (100250, 133200))

    def test_review_points_are_times_from_the_original_transcript(self):
        rows = [(15.1, 18, 'Can you drive?', ''), (18, 20, 'I got the wrong seat.', ''),
                (21.5, 22, 'Oh no!', '')]
        ask = Mock(return_value={'setup': 1, 'highlight': 2, 'reaction': 3})
        self.assertEqual(suggest_review_points(rows, ask), {'setup': 15100, 'highlight': 18000, 'reaction': 21500})
        ask.return_value = {'setup': 1, 'highlight': 99, 'reaction': 0}
        self.assertEqual(suggest_review_points(rows, ask), {'setup': 15100})
