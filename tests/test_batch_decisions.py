import tempfile
import unittest
from pathlib import Path

from review import ReviewStore, clip_id


class BatchDecisionsTests(unittest.TestCase):
    def test_changing_category_preserves_draft_key_and_original_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            job=Path(directory)/'jobs'/'fixture'
            store=ReviewStore(job)
            clip={'category':'game','start':1,'end':20,'title':'聊到新游戏'}
            store.save(clip,state='keep',ranges=[(1000,3000),(10000,18000)],category='chat')
            changed=ReviewStore(job).merged_clips([clip])[0]
            self.assertEqual(clip_id(changed),clip_id(clip))
            self.assertEqual(changed['category'],'chat')
            self.assertEqual(store.batch_clips([clip])[0]['category'],'chat')
            store.save(changed,category='game')
            self.assertEqual(store.merged_clips([clip])[0]['category'],'game')
            self.assertEqual(store.state(clip),'keep')
            self.assertEqual(len(store.effective_clip(clip)['ranges']),2)

    def test_one_click_uses_edit_decisions_and_keeps_user_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ReviewStore(Path(directory)/'jobs'/'fixture')
            def clip(start,end,**extra):
                return dict(start=start,end=end,category='chat',title='原稿',**extra)
            old = clip(10,60,manual=True)
            store.save(old,state='keep',ranges=[(10000,25000),(40000,60000)])
            ignored, waiting = clip(75,80), clip(85,90)
            store.save(ignored,state='skip')
            store.save(waiting,state='context')
            gap, contained = clip(28,38), clip(45,55)
            queue = store.batch_clips([gap,contained,ignored,waiting,clip(95,100,reserve=True)])
            self.assertEqual([c['review_id'] for c in queue],[clip_id(old),clip_id(gap)])
            self.assertEqual(queue[0]['ranges'],[[10000,25000],[40000,60000]])
            self.assertTrue(store.merged_clips([{**old,'title':'模型改名','manual':False}])[0]['manual'])

