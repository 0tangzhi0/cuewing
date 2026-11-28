from PySide6.QtCore import QIODevice, QSaveFile, QSize, QTimer, Qt
from PySide6.QtWidgets import (QHeaderView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGridLayout, QFrame, QScrollArea,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from cover import cover_record_path
from editor_panels import cover_info
from delivery_preview import DeliveryPreview
from cut_plan import timeline_rows
from editorial import update_mapping
from media import timestamp
from publication import (OBSERVATION_PERIODS, upload_history, observation_key, observations_csv, observations_path, post_path, preview_excerpt,
                         publication_copy, save_observation)
from review import clip_id
from storage import read_json


def plain(text=''):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class PublicationPanel(QWidget):
    def __init__(self, window):
        super().__init__()
        self.host = window
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0,0,0,0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        scroll.setWidget(content)
        scroll.viewport().setAutoFillBackground(False)
        content.setAutoFillBackground(False)
        outer.addWidget(scroll)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(7, 6, 7, 6)
        card = QHBoxLayout()
        self.thumb = plain()
        self.thumb.setFixedSize(128, 72)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setStyleSheet('background:#141620;border-radius:4px;color:#a9a6ba;')
        card.addWidget(self.thumb)
        info = QVBoxLayout()
        self.title = plain()
        self.title.setStyleSheet('font-size:15px;font-weight:bold;')
        self.detail = plain()
        self.detail.setObjectName('muted')
        info.addWidget(self.title)
        info.addWidget(self.detail)
        card.addLayout(info, 1)
        layout.addLayout(card)
        row = QGridLayout()
        for i,(name,cmd) in enumerate([('试看开头 8 秒',lambda: self.play(False)),
                                       ('试看结尾 8 秒',lambda: self.play(True)),('编辑投稿文案',self.edit_copy),
                                       ('标题依据',self.listen_proof),('记录播放表现',self.metrics),
                                       ('预览投稿卡片',self.preview_card)]):
            button = QPushButton(name)
            button.clicked.connect(cmd)
            row.addWidget(button,i//3,i%3)
            if i == 3:
                self.proof_button = button
        layout.addLayout(row)
        self.opening = plain()
        self.opening.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.opening)
        self.refresh()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self, 'thumb'):
            target = QSize(88,50) if self.width()<460 and self.height()<185 else QSize(128,72)
            if target != self.thumb.size():
                self.thumb.setFixedSize(target)
                QTimer.singleShot(0,self.refresh)

    def refresh(self):
        w = self.host
        clip = w.editing_clip
        self.setEnabled(bool(clip and w.drafts))
        self.show_opening(getattr(w,'subtitle_rows',[]))
        if not clip or not w.drafts:
            self.thumb.setText('封面')
            self.thumb.setToolTip('')
            self.title.setText('选择一条切片')
            self.detail.clear()
            return
        job = w.drafts.job
        post = publication_copy(job, clip)
        state, icon, _, _, _ = cover_info(cover_record_path(job,clip_id(clip)), w.cover_cache)
        if state.startswith('已出图'):
            self.thumb.setText('导出使用自动封面')
            self.thumb.setToolTip('插画已就绪。在左侧点封面列，打开插画后点「用于成片」。')
        elif icon.isNull():
            self.thumb.setText(state)
            self.thumb.setToolTip(state)
        else:
            self.thumb.setToolTip(state)
            self.thumb.setPixmap(icon.pixmap(self.thumb.size()))
        self.title.setText(post['title'])
        self.title.setToolTip(post['summary'])
        duration = sum(b-a for a,b in w.current_parts())/1000
        manual_copy = read_json(post_path(job,clip)) or {}
        flag = '  ·  文案待核对' if clip.get('copy_needs_review') and not manual_copy.get('title') else ''
        self.detail.setText(f'{timestamp(duration)}  ·  {state}{flag}')
        proof = manual_copy.get('proof') or clip.get('title_evidence')
        self.proof_button.setEnabled(bool(proof))
        if proof:
            kept = sum(max(0, min(b,proof['end'])-max(a,proof['start'])) for a,b in w.current_parts())
            complete = kept >= proof['end'] - proof['start']
            self.proof_button.setText('试听标题依据' if complete else '依据被截短' if kept else '依据在选段外')
            self.proof_button.setToolTip(proof['original'])
        else:
            self.proof_button.setText('标题依据')
            self.proof_button.setToolTip('在字幕校对页点「设为标题依据」选择一句原话。')

    def show_opening(self,rows):
        self.opening.hide()
        if not rows or not self.host.editing_clip:
            return
        joined=timeline_rows(rows,self.host.current_parts())
        first=next((r for r in joined if r[0]<8 and (r[2] or r[3]).strip()),None)
        if first:
            original,translation=first[2],first[3]
            phrase=' '.join((translation or original).split())
            excerpt=phrase if len(phrase)<=80 else phrase[:79]+'…'
            self.opening.setText(f'开场首句 · 成片 {first[0]:g} 秒　{excerpt}')
            self.opening.setToolTip(original+'\n'+translation)
        else:
            self.opening.setText('开头 8 秒未识别到台词，可试看画面和声音。')
            self.opening.setToolTip('')
        self.opening.show()

    def play(self, tail):
        self.host.play_sequence(preview_excerpt(self.host.current_parts(),8000,tail))

    def preview_card(self):
        w = self.host
        if not w.source or not w.editing_clip or not w.drafts:
            return
        clip = {**w.drafts.effective_clip(w.editing_clip), 'review_id': clip_id(w.editing_clip)}
        post = publication_copy(w.drafts.job, clip)
        duration = sum(b-a for a,b in w.current_parts())/1000
        DeliveryPreview(self,w.source,w.drafts.job,post,duration).show_preview()

    def listen_proof(self):
        w=self.host
        proof=(read_json(post_path(w.drafts.job,w.editing_clip)) or {}).get('proof') or w.editing_clip.get('title_evidence')
        if proof:
            track = proof.get('audio_track', 0)
            if 0 <= track < len(w.player.audioTracks()) and track != w.player.activeAudioTrack():
                w.player.setActiveAudioTrack(track)
            w.play_range(proof['start'], proof['end'])

    def edit_copy(self):
        w = self.host
        clip = w.editing_clip
        job = w.drafts.job
        post = publication_copy(job, clip)
        dialog = QDialog(self)
        dialog.setWindowTitle('编辑投稿文案')
        dialog.resize(480,320)
        layout = QFormLayout(dialog)
        title = QLineEdit(post['title'])
        summary = QPlainTextEdit(post['summary'])
        layout.addRow('投稿标题',title)
        layout.addRow('简介',summary)
        proof = (read_json(post_path(job,clip)) or {}).get('proof') or clip.get('title_evidence')
        if proof:
            layout.addRow('标题依据', plain(proof['original']+'\n'+proof['translation']))
        if clip.get('draft_title') or clip.get('draft_summary'):
            check = QPlainTextEdit()
            check.setReadOnly(True)
            check.setMaximumHeight(100)
            notes = []
            for field, label in (('title','标题'), ('summary','简介')):
                if clip.get('draft_'+field):
                    notes.append(f'初稿{label}：{clip["draft_"+field]}\n复核意见：{clip.get(field+"_check", "待人工核对")}')
            check.setPlainText('\n'.join(notes))
            layout.addRow('初稿对照', check)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText('保存文案')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        title.textChanged.connect(lambda text: buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(bool(text.strip())))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if dialog.exec():
            try:
                update_mapping(post_path(job,clip),{'title': title.text().strip(),'summary':summary.toPlainText().strip()})
            except OSError as error:
                w.status.setText(f'投稿文案未保存。{error}')
                return
            w.refresh_table()
            self.refresh()
            w.status.setText('投稿文案已保存，清单和投稿包已使用新文案。')

    def metrics(self):
        w=self.host
        dialog=MetricsDialog(self,w.drafts.job,w.editing_clip,sum(b-a for a,b in w.current_parts())/1000)
        dialog.exec()


class MetricsDialog(QDialog):
    def __init__(self,parent,job,clip,duration):
        super().__init__(parent)
        self.job,self.clip,self.duration = job,clip,duration
        self.setWindowTitle('发布表现 · 本机记录')
        self.resize(820,650)
        outer=QVBoxLayout(self)
        form=QFormLayout()
        self.platform=QComboBox()
        self.platform.setEditable(True)
        self.platform.addItems(['哔哩哔哩','YouTube','抖音'])
        self.period=QComboBox()
        self.period.addItems(OBSERVATION_PERIODS)
        filters=QHBoxLayout()
        filters.addWidget(self.platform)
        filters.addWidget(self.period)
        form.addRow('对照范围',filters)
        self.reference=QLineEdit()
        self.reference.setPlaceholderText('可选，例如 BV 号；同一切片可记录多条投稿')
        id_row=QHBoxLayout()
        id_row.addWidget(self.reference)
        load=QPushButton('载入该记录')
        load.clicked.connect(self.load_fields)
        id_row.addWidget(load)
        form.addRow('投稿标识',id_row)
        self.published_title=QLineEdit()
        form.addRow('发布时标题',self.published_title)
        self.published_duration=QLineEdit()
        self.published_duration.setToolTip('按网站上实际发布的视频填写。')
        self.impressions=QLineEdit()
        self.impressions.setPlaceholderText('可选，填写后台显示次数')
        form.addRow('发布片长（秒）',self.published_duration)
        form.addRow('曝光量',self.impressions)
        self.views=QLineEdit()
        self.watch=QLineEdit()
        self.rate=QLineEdit()
        self.watch.setPlaceholderText('可选，单位为秒')
        self.rate.setPlaceholderText('可选，填写后台显示的百分数')
        form.addRow('播放量',self.views)
        form.addRow('平均观看时长',self.watch)
        form.addRow('点击率（%）',self.rate)
        self.completion=QLineEdit()
        self.completion.setPlaceholderText('可选，填写平台后台的完播率')
        form.addRow('完播率（%）',self.completion)
        outer.addLayout(form)
        self.scope=QComboBox()
        self.scope.addItems(['对照同平台、同观察期的投稿','查看这一条投稿的历次记录'])
        outer.addWidget(self.scope)
        self.table=QTableWidget(0,8)
        self.table.setHorizontalHeaderLabels(['投稿标题','播放量','均时 / 片长','点击率','完播率','投稿标识','曝光量','观察期'])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        outer.addWidget(self.table)
        self.status=plain()
        outer.addWidget(self.status)
        save=QPushButton('保存本条数据')
        save.clicked.connect(self.save)
        actions=QHBoxLayout()
        self.export=QPushButton('导出当前表 CSV')
        self.export.clicked.connect(self.export_csv)
        actions.addWidget(self.export)
        actions.addWidget(save)
        outer.addLayout(actions)
        self.platform.currentTextChanged.connect(self.reload)
        self.period.currentIndexChanged.connect(self.reload)
        self.scope.currentIndexChanged.connect(self.refresh_table)
        self.reference.editingFinished.connect(self.load_fields)
        self.reload()

    def load_fields(self):
        data=read_json(observations_path(self.job)) or {}
        platform,period=self.platform.currentText().strip(),self.period.currentText()
        saved=data.get(observation_key(self.job,self.clip,platform,period,self.reference.text()),{})
        history = upload_history(data,self.job,self.clip,platform,self.reference.text())
        published = saved or (history[-1] if history else {})
        self.published_title.setText(published.get('title') or publication_copy(self.job,self.clip)['title'])
        self.published_duration.setText(f"{published.get('duration',self.duration):.3f}".rstrip('0').rstrip('.'))
        for field,name in [(self.views,'views'),(self.watch,'watch_seconds'),(self.rate,'click_rate'),(self.completion,'completion'),(self.impressions,'impressions')]:
            value=saved.get(name)
            field.setText('' if value is None else str(value))
        if self.scope.currentIndex()==1:
            self.refresh_table()

    def reload(self):
        self.load_fields()
        self.refresh_table()

    def refresh_table(self):
        data=read_json(observations_path(self.job)) or {}
        platform,period=self.platform.currentText().strip(),self.period.currentText()
        history_view=self.scope.currentIndex()==1
        if history_view:
            rows=upload_history(data,self.job,self.clip,platform,self.reference.text())
        else:
            rows=sorted((r for r in data.values() if r.get('platform')==platform and r.get('period')==period),
                        key=lambda r:-r['views'])
        self.table.setColumnHidden(7,not history_view)
        self.export.setEnabled(bool(rows))
        self.group_rows=rows
        self.table.setColumnHidden(5, not any(r.get('reference') for r in rows))
        self.table.setRowCount(len(rows))
        for i,r in enumerate(rows):
            items=[r['title'],str(r['views']),f'{r["watch_seconds"]:g} / {r["duration"]:g} 秒' if r['watch_seconds'] is not None else '—',
                   f'{r["click_rate"]:g}%' if r['click_rate'] is not None else '—',
                   f'{r["completion"]:g}%' if r.get('completion') is not None else '—', r.get('reference',''),str(r['impressions']) if r.get('impressions') is not None else '—',r.get('period','')]
            for j,text in enumerate(items):
                cell=QTableWidgetItem(text)
                cell.setToolTip(r.get('reference',''))
                self.table.setItem(i,j,cell)
        self.status.setText(f'这一条投稿已有 {len(rows)} 个观察期的记录。' if history_view
                            else f'同平台、同观察期共 {len(rows)} 条记录。')

    def export_csv(self):
        if not self.group_rows:
            self.status.setText('当前平台和观察期还没有记录。')
            return
        path,_ = QFileDialog.getSaveFileName(self,'导出播放表现','投稿表现.csv','CSV (*.csv)')
        if not path:
            return
        file=QSaveFile(path)
        data=observations_csv(self.group_rows).encode('utf-8-sig')
        if not file.open(QIODevice.OpenModeFlag.WriteOnly) or file.write(data)!=len(data) or not file.commit():
            self.status.setText('写入失败。'+file.errorString())
            return
        self.status.setText(f'已导出 {len(self.group_rows)} 条记录。')

    def save(self):
        try:
            try:
                duration=float(self.published_duration.text().strip())
            except ValueError:
                raise ValueError('发布片长需要填写秒数。') from None
            save_observation(self.job,self.clip,self.platform.currentText(),self.period.currentText(),
                             self.views.text(),self.watch.text(),self.rate.text(),duration,self.published_title.text(),
                             reference=self.reference.text(),completion=self.completion.text(),impressions=self.impressions.text())
            self.reload()
            self.status.setText('已保存本次观察。')
        except (ValueError,OSError) as error:
            self.status.setText(str(error))

