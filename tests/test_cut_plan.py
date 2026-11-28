import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import av
from imageio_ffmpeg import get_ffmpeg_exe
from PySide6.QtGui import QImage
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from batch import BatchWorker, PACKAGE_FILES
from cloud_cover import IllustrationDialog
from codex_cover import prepare_task
from cut_plan import related_clips, timeline_rows, validated_ranges, song_marks
from media import probe
from review import ReviewStore, clip_id
from storage import job_directory, read_json, write_json
from transcript import TranscriptRequest, bilingual_transcript, render_srt


class CutPlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.enterContext(patch('storage.DATA', self.root))
        self.enterContext(patch('editorial.DATA', self.root))
        self.enterContext(patch('codex_cover.TASKS', self.root/'requests'))
        self.enterContext(patch('codex_cover.PROJECT_ROOT', self.root))
        self.clip = dict(category='chat',start=1,end=7,title='蹦床放到岩浆',summary='讨论蹦床的位置',basis='transcript')

    def test_joined_video_audio_and_srt(self):
        source = self.root/'original.mp4'
        subprocess.run([get_ffmpeg_exe(),'-loglevel','error','-f','lavfi','-i',
                        'testsrc2=size=128x72:rate=25:duration=8','-f','lavfi','-i',
                        'sine=frequency=440:sample_rate=48000:duration=8','-c:v','libx264','-c:a','aac',str(source)],
                       check=True)
        job = job_directory(source,'en')
        store = ReviewStore(job)
        parts = [(1000,2500),(4800,7000)]
        store.save(self.clip, state='keep', ranges=parts)
        store.viewed(self.clip)
        clip = ReviewStore(job).effective_clip(self.clip)
        for i,(a,b) in enumerate(parts):
            write_json(TranscriptRequest(source,'en',a,b,0).cache_file(job), [[a/1000,b/1000,str(i),f'第{i}段']])
        request = TranscriptRequest(source,'en',1000,7000,0,ranges=tuple(parts))
        rows = bilingual_transcript(request, lambda:None, lambda _:None, lambda _:None)
        self.assertEqual([row[2] for row in rows], ['0','1'])
        worker = BatchWorker(source,'en',0,self.app.font(),reviewed_clips=[clip], package={'video','srt'})
        self.assertEqual(worker.produce(),1)
        folder = next(self.root.glob('*_成片/01_*'))
        duration, audio, video = probe(folder/'视频.mp4')
        self.assertTrue(audio and video)
        self.assertAlmostEqual(duration,3.7,delta=.09)
        with av.open(str(folder/'视频.mp4')) as container:
            self.assertEqual(container.metadata.get('title'), self.clip['title'])
            frames = list(container.decode(video=0))
            self.assertGreater(len(frames), 85)
        srt = (folder/'字幕.srt').read_text(encoding='utf8')
        self.assertIn('00:00:01,500 --> 00:00:03,700',srt)
        self.assertEqual(srt,render_srt(timeline_rows(rows,parts),0,3700,'bilingual'))
        self.assertIn(clip_id(self.clip), ReviewStore(job).activity)

    def test_related_split_feedback_and_boundaries(self):
        sibling = {**self.clip,'start':30,'end':45,'title':'又把蹦床放进岩浆','summary':'蹦床位置'}
        unrelated = {**self.clip,'start':55,'title':'明天吃饭','summary':'聊起夜宵'}
        self.assertEqual(related_clips(self.clip,[unrelated,sibling]),[sibling])
        job=self.root/'jobs'/'job'
        store=ReviewStore(job)
        song={**self.clip,'category':'song'}
        store.save(song,ranges=[(1000,2800),(3300,7000)])
        store.split_song(song,5000,['第一首','第二首'])
        self.assertEqual(store.state(song),'skip')
        children = [c for c in store.merged_clips([song]) if store.state(c)=='keep']
        self.assertEqual(len(children),2)
        self.assertEqual(ReviewStore(job).effective_clip(children[0])['ranges'], [[1000,2800],[3300,5000]])
        missed={**self.clip,'manual':True,'missed':True}
        store.save(missed,state='keep')
        store.save(self.clip,state='pending')
        self.assertTrue(store.read()[clip_id(self.clip)]['clip']['missed'])
        with self.assertRaises(ValueError):
            validated_ranges([(1,5),(3,7)])
        write_json(job/'audio-000.json',{'lines':[[0,.8,'next song']], 'cues':[
            {'start':1,'end':4,'singing':.8,'music':.8}, {'start':4,'end':6,'singing':.1,'music':.8}]})
        self.assertEqual(song_marks(job,1000,7000,240000),{'疑似报幕':0,'疑似起唱':1000,'疑似尾奏结束':6000})

    def test_distinct_roles_in_cover_task(self):
        frame=QImage(80,45,QImage.Format.Format_RGB32)
        frame.fill(0xff442211)
        other=frame.copy()
        other.fill(0xff3344bb)
        dialog=IllustrationDialog(None,'反应',frame,None,category='game',frames=[(1,frame),(2.5,other)],peak=1)
        self.assertEqual(dialog.reaction.pixel(0,0),other.pixel(0,0))
        task=prepare_task(self.root/'draft.json','反应','标题','high',dialog.frame,category='game',reaction=dialog.reaction)
        self.assertTrue((task.folder/'reaction.jpg').exists())
        chat=prepare_task(self.root/'chat.json','新电脑','标题','medium',frame,category='chat')
        self.assertIn('对话',read_json(chat.folder/'request.json')['composition'])
        self.assertNotIn('游戏事件',chat.instruction())
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

