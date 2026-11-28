import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication

from app import ReplayWindow
from editorial import update_mapping
from publication import post_path, publication_copy, preview_excerpt, save_observation, observations_path
from publication_panel import MetricsDialog
from review import ReviewStore
from storage import read_json
from transcript import TranscriptRequest


class PublicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.job=Path(temp.name)/'jobs'/'abc'
        self.clip={'category':'chat','start':1,'end':30,'title':'买电脑','summary':'给电脑起绰号','basis':'transcript'}

    def test_open_and_ending_use_edited_timeline(self):
        parts=[(1000,4000),(6000,9000),(15000,25000)]
        self.assertEqual(preview_excerpt(parts,8000),[(1000,4000),(6000,9000),(15000,17000)])
        self.assertEqual(preview_excerpt(parts,8000,True),[(17000,25000)])
        self.assertEqual(preview_excerpt(parts[:2],8000,True),parts[:2])

    def test_platform_metrics_remain_separate_and_copy_survives_trimming(self):
        store=ReviewStore(self.job)
        store.save(self.clip,ranges=[(1500,5000),(8000,10000)])
        update_mapping(post_path(self.job,self.clip),{'title':'新电脑该怎么称呼？','summary':'她现场纠正称呼。'})
        from review import clip_id
        clip={**store.effective_clip(self.clip),'review_id':clip_id(self.clip)}
        self.assertEqual(publication_copy(self.job,clip)['title'],'新电脑该怎么称呼？')
        for platform, period, views in [('哔哩哔哩','24h','0'),('哔哩哔哩','7d','100'),('YouTube','24h','5')]:
            save_observation(self.job,clip,platform,period,views,'','',5.5)
        save_observation(self.job,clip,'哔哩哔哩','24h','12','3.1','4.2',5.5)
        rows=list(read_json(observations_path(self.job)).values())
        self.assertEqual(len(rows),3)
        record=next(row for row in rows if row['views']==12)
        self.assertAlmostEqual(record['click_rate'],4.2)
        self.assertIsNone(next(row for row in rows if row['views']==5)['click_rate'])
        with self.assertRaises(ValueError):
            save_observation(self.job,clip,'站点','7d','5','nan','-1',5.5)

    def test_distinct_upload_ids_and_csv_handle_existing_unlabelled_records(self):
        from publication import observations_csv
        import csv, io
        for reference,views in [('', '0'),('BV-example-a','22'),('BV-example-b','31')]:
            save_observation(self.job,self.clip,'哔哩哔哩','7d',views,'4.2','3.1',5.5,'=标题',
                             reference=reference,completion='20')
        records=list(read_json(observations_path(self.job)).values())
        self.assertEqual(len(records),3)
        exported=list(csv.DictReader(io.StringIO(observations_csv(records))))
        self.assertEqual([r['投稿标识'] for r in exported],['','BV-example-a','BV-example-b'])
        self.assertEqual(exported[1]['发布时标题'],"'=标题")
        self.assertEqual(float(exported[1]['完播率（%）']),20)

    def test_upload_history_keeps_published_duration_after_recut(self):
        from publication import observations_csv
        dialog=MetricsDialog(None,self.job,self.clip,40.15)
        try:
            dialog.reference.setText('BV-cats')
            dialog.load_fields()
            dialog.impressions.setText('1000')
            dialog.views.setText('120')
            dialog.save()
        finally:
            dialog.close()
        later=MetricsDialog(None,self.job,self.clip,75)
        try:
            later.period.setCurrentIndex(1)
            later.reference.setText('BV-cats')
            later.load_fields()
            self.assertEqual(later.published_duration.text(),'40.15')
            self.assertEqual(later.views.text(),'')
            later.views.setText('235')
            later.save()
            later.reference.setText('BV-other')
            later.load_fields()
            self.assertEqual(later.published_duration.text(),'75')
            later.views.setText('10')
            later.save()
            later.reference.setText('BV-cats')
            later.load_fields()
            later.scope.setCurrentIndex(1)
            self.assertEqual([r['views'] for r in later.group_rows],[120,235])
            self.assertIsNone(later.group_rows[1]['impressions'])
            self.assertIn('1000',observations_csv(later.group_rows))
            later.impressions.setText('-1')
            later.save()
            self.assertIn('非负整数',later.status.text())
        finally:
            later.close()

    def test_opening_line_follows_joined_timeline_and_ignores_omitted_speech(self):
        w=ReplayWindow()
        try:
            w.drafts=ReviewStore(self.job)
            w.drafts.save(self.clip,ranges=[(1000,4000),(15000,27000)])
            w.clips=[self.clip]
            w.refresh_table()
            rows=[(5,8,'omitted','删掉的铺垫'),(16,20,'the reply','后来的回应')]
            w.set_subtitle_rows(rows)
            self.assertIn('成片 4 秒',w.publication.opening.text())
            self.assertIn('后来的回应',w.publication.opening.text())
            w.set_subtitle_rows([(24,25,'later','更晚的一句话')])
            self.assertIn('未识别到台词',w.publication.opening.text())
            w.set_subtitle_rows([])
            self.assertTrue(w.publication.opening.isHidden())
        finally:
            w.close()

    def test_list_and_clipboard_use_published_copy_and_real_cut_ranges(self):
        window=ReplayWindow()
        try:
            window.drafts=ReviewStore(self.job)
            window.drafts.save(self.clip,ranges=[(1500,5000),(8000,10000)])
            update_mapping(post_path(self.job,self.clip),{'title':'改过的投稿标题','summary':'校对后的简介'})
            window.clips=[self.clip]
            window.refresh_table()
            self.assertEqual(window.table.item(0,0).text(),'改过的投稿标题')
            self.assertEqual(window.detail_title.text(),'改过的投稿标题')
            window.copy_results()
            copied=QApplication.clipboard().text()
            self.assertIn('校对后的简介',copied)
            self.assertIn(' ＋ ',copied)
            self.assertNotIn('买电脑',copied)
        finally:
            window.close()

    def test_title_evidence_comes_from_timestamped_original(self):
        window=ReplayWindow()
        try:
            window.drafts=ReviewStore(self.job)
            window.clips=[self.clip]
            window.refresh_table()
            request=TranscriptRequest(Path('example.mp4'),'en',1000,30000,0)
            window.transcript_request=request
            window.render_transcript(request,[(2,3,'I bought this laptop yesterday.','我昨天才买的电脑。')])
            window.transcript_link(QUrl('proof:0'))
            proof=read_json(post_path(self.job,self.clip))['proof']
            self.assertEqual(proof['start'],2000)
            self.assertEqual(proof['translation'],'我昨天才买的电脑。')
            with patch.object(window,'play_range') as play:
                window.publication.listen_proof()
                play.assert_called_once_with(2000,3000)
            metrics=MetricsDialog(window,self.job,self.clip,29)
            metrics.views.setText('103')
            metrics.save()
            self.assertEqual(metrics.table.rowCount(),1)
            metrics.period.setCurrentIndex(1)
            self.assertEqual(metrics.table.rowCount(),0)
            metrics.close()
        finally:
            window.close()

