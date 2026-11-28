import logging
import re
import sys
from html import escape
from pathlib import Path
from threading import Event

from PySide6.QtCore import (QEvent, QIODevice, QRect, QRectF, QSaveFile, QSignalBlocker, QStandardPaths, Qt,
                            QThread, QTimer, QUrl, Signal)
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontMetrics, QIcon, QKeySequence, QPainter, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QMainWindow, QMenu, QProgressBar, QPushButton, QSlider,
                               QSplitter, QStyledItemDelegate, QTextBrowser, QToolTip,
                               QSizePolicy, QStackedWidget, QStyle, QStyleOptionSlider, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from analysis import CATEGORIES, RESULT_VERSION, WINDOW, Paused, analyze, completed_result, recommendation_order, result_path, verified_path
from batch import BatchWorker, filename_part, published_folders
from clip_export import ClipExport
from cover import CoverDialog, cover_record_path, register_chinese_font
from callbacks import source_callbacks
from cut_plan import exclusive_recommendations, group_related, ranges_for, related_clips, temporal_match, timeline_rows, song_marks
from cut_dialog import CutDialog
from publication import post_path, publication_copy
from publication_panel import PublicationPanel
from editorial import context_bounds, corrected_rows, save_translation, glossary_path, update_mapping
from editor_panels import cover_info, choose_art, package_dialog, show_story
from PySide6.QtCore import QSize, QThreadPool
from export_temps import clean_interrupted_exports
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QInputDialog, QPlainTextEdit, QTabWidget
from media import timestamp
from review import REVIEW_POINTS, REVIEW_STATES, ReviewStore, clip_bounds, clip_id
from storage import DATA, job_directory, read_json
from transcript import TranscriptRequest, TranscriptWorker, render_srt
from transcript_search import TranscriptSearch, searchable_rows


APP_NAME = 'Cuewing'
APP_ICON = Path(__file__).resolve().with_name('cuewing.ico')


COLORS = {'song': '#d2adff', 'chat': '#7cddc9', 'game': '#ffc17e'}
EVIDENCE_LABELS = {'audio': '声音识别', 'transcript': '语音转写', 'frames': '抽取画面', 'both': '语音转写和画面'}
STYLE = '''
QMainWindow, QWidget#main { background: #101219; color: #f4f2fa; }
QLabel { color: #f1eef8; }
QLabel#title { color: #efedff; font-size: 23px; font-weight: 700; padding-right: 6px; }
QLabel#muted, QLabel#status, QLabel#fileNote { color: #aaa9bc; }
QLabel#section { font-size: 16px; font-weight: 700; }
QLabel#detailTitle { font-size: 17px; font-weight: 700; }
QLabel#details { color: #d2cddd; }
QFrame#panel, QFrame#previewPanel { background: #1a1d28; border: 1px solid #303347; border-radius: 12px; }
QFrame#fileBar { background: #202333; border: 1px solid #383d56; border-radius: 9px; }
QPushButton, QComboBox, QLineEdit#jumpTime { color: #f2edf9; background: #252838; border: 1px solid #3c4057;
    min-height: 30px; padding: 3px 12px; border-radius: 7px; }
QPushButton:hover, QComboBox:hover { background: #30334a; }
QPushButton:focus, QComboBox:focus, QSlider:focus, QLineEdit#jumpTime:focus { border: 1px solid #d2baff; }
QPushButton#primary { background: #bd9cfa; color: #1c132e; border-color: #bd9cfa; font-weight: 700; }
QPushButton#primary:hover { background: #d0b7ff; }
QPushButton:disabled, QComboBox:disabled, QLineEdit#jumpTime:disabled {
    color: #77788b; background: #222534; border-color: #343649; }
QPushButton#primary:disabled { color: #888899; background: #252838; border-color: #36394c; }
QPushButton[filter="true"] { min-height: 23px; padding: 2px 9px; border-radius: 12px; background: #202432; border-color: #33394d; }
QPushButton[filter="true"]:checked { background: #38374f; border-color: #a99ed2; color: #f3f0ff; }
QLineEdit#jumpTime, QFrame#previewPanel QPushButton { min-height: 24px; padding: 2px 9px; }
QFrame#previewPanel QPushButton#markTime { background: transparent; border: 0; padding: 0 2px; }
QFrame#previewPanel QPushButton#markTime:hover { background: #30334a; }
QFrame#previewPanel QPushButton#clipZoom:checked { background: #403252; border-color: #ab8dd6; }
QComboBox QAbstractItemView { color: #f1eef8; background: #252838; selection-background-color: #4a3868; }
QProgressBar { background: #2a2d3b; border: 0; border-radius: 3px; max-height: 6px; }
QProgressBar::chunk { background: #bc9bf4; border-radius: 3px; }
QTableWidget { color: #ece9f4; background: #1a1d28; border: 0; outline: 0;
    selection-background-color: #30364d; selection-color: white; alternate-background-color: #1d2030; }
QTableWidget::item { padding: 0 5px; }
QHeaderView::section { background: #212434; color: #b9b6cb; padding: 8px; border: 0;
    border-bottom: 1px solid #35384b; text-align: left; }
QSlider::groove:horizontal { height: 5px; background: #35384c; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #a688d8; border-radius: 2px; }
QSlider::handle:horizontal { width: 12px; margin: -4px 0; background: #d4bcff; border-radius: 6px; }
QSplitter::handle { background: transparent; }
QSplitter#previewSplit::handle:vertical { background: qlineargradient(x1:0,y1:0,x2:1,y2:0,
    stop:0 #1a1d28,stop:0.46 #1a1d28,stop:0.47 #6a7288,stop:0.53 #6a7288,stop:0.54 #1a1d28,stop:1 #1a1d28); margin: 3px 0; }
QSplitter::handle:hover { background: #746e96; }
QPushButton#playControl:enabled { color: #a8eee0; background: #203c3b; border-color: #3c6a65; }
QMenu { color: #f1eff9; background: #242939; border: 1px solid #454c63; padding: 3px; }
QMenu::item { padding: 5px 17px; }
QMenu::item:selected { background: #3f4059; }
QMenu::item:disabled { color: #85899a; }
QScrollBar:vertical { width: 10px; background: #1a1d28; }
QScrollBar::handle:vertical { min-height: 24px; border-radius: 4px; background: #5b5770; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }
QTabWidget::pane { border: 1px solid #393c50; border-radius: 6px; }
QTabBar::tab { background: #212434; color: #bdb9ce; padding: 6px 14px; }
QTabBar::tab:selected { background: #39304c; color: white; border-bottom: 2px solid #bc9bf4; }
QDialog { background: #1a1d28; color: #ece9f4; }
QCheckBox, QDialog QLabel { color: #ece9f4; }
QDialog QPlainTextEdit, QDialog QListWidget, QDialog QLineEdit {
    color: #ece9f4; background: #151822; selection-background-color: #57436e; }
QWidget#videoPlaceholder { background: #0d0f16; border-radius: 8px; }
QTextBrowser#transcript { color: #e4dfef; background: #151823; border: 1px solid #35384b;
    border-radius: 6px; padding: 6px; selection-background-color: #584273; }
QMenu#subtitleMenu { color: #f2edf9; background: #252838; border: 1px solid #3c4057; }
QMenu#subtitleMenu::item:selected { background: #403252; }
QMenu#subtitleMenu::item:disabled { color: #888899; }
'''


def label(text='', name=None):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    if name:
        item.setObjectName(name)
    return item


def timestamp_ms(milliseconds):
    return f'{timestamp(milliseconds // 1000)}.{milliseconds % 1000:03d}'


def parse_seek_time(text):
    value = text.strip().replace('：', ':')
    match = re.fullmatch(r'(?:(?:(\d+):)?(\d+):)?(\d+)(?:\.(\d{1,3}))?', value, re.ASCII)
    if match is None:
        return None
    hours, minutes, seconds, fraction = match.groups()
    if (minutes is not None and int(seconds) >= 60) or (hours is not None and int(minutes) >= 60):
        return None
    whole_seconds = int(hours or 0) * 3600 + int(minutes or 0) * 60 + int(seconds)
    milliseconds = int((fraction or '').ljust(3, '0'))
    return whole_seconds * 1000 + milliseconds


def clip_type(clip):
    if clip.get('visual_review'):
        return '画面待审'
    if clip.get('reserve'):
        return '备选 · ' + CATEGORIES[clip['category']]
    if clip.get('candidate'):
        return '游戏候选' if clip['category'] == 'game' else '闲聊候选'
    return CATEGORIES[clip['category']]


class ClipTitleDelegate(QStyledItemDelegate):
    """Keep the editable title in the model and render its review metadata below."""
    def paint(self, painter, option, index):
        meta = index.data(Qt.ItemDataRole.UserRole)
        if not meta:
            return super().paint(painter, option, index)
        painter.save()
        painter.setClipRect(option.rect)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        if selected:
            painter.fillRect(option.rect, QColor('#30364d'))
            painter.fillRect(QRect(option.rect.left(),option.rect.top()+5,3,option.rect.height()-10), QColor('#b6a8ff'))
        area = option.rect.adjusted(10, 4, -8, -4)
        title_font = QFont(option.font)
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        metrics = QFontMetrics(title_font)
        title = ' '.join(index.data().split())
        cut = len(title)
        if metrics.horizontalAdvance(title) > area.width():
            cut = 0
            while cut < len(title) and metrics.horizontalAdvance(title[:cut+1]) <= area.width():
                cut += 1
            cut = max(1, cut)
        lines = [title[:cut]]
        if cut < len(title):
            lines.append(metrics.elidedText(title[cut:], Qt.TextElideMode.ElideRight, area.width()))
        y = area.top() + (area.height() - (len(lines)+1)*metrics.height())//2
        painter.setPen(QColor('#f2f3fb'))
        for line in lines:
            painter.drawText(area.left(), y+metrics.ascent(), line)
            y += metrics.height()
        painter.setFont(option.font)
        painter.setPen(QColor(meta[1]))
        painter.drawText(area.left(), y+metrics.ascent(), QFontMetrics(option.font).elidedText(
            meta[0], Qt.TextElideMode.ElideRight, area.width()))
        painter.restore()


class CoverCellDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        painter.save()
        painter.setClipRect(option.rect)
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect,QColor('#30364d'))
        bounds = option.rect.adjusted(3,3,-3,-3)
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        status = index.data().split(' · ')[0]
        if icon and not icon.isNull():
            picture = icon.pixmap(QSize(64,36))
            height = min(36,bounds.height()-option.fontMetrics.height())
            size = picture.deviceIndependentSize().toSize().scaled(bounds.width(),height,Qt.AspectRatioMode.KeepAspectRatio)
            x = bounds.center().x() - size.width()//2
            y = bounds.center().y() - (size.height()+option.fontMetrics.height())//2
            painter.drawPixmap(QRect(x,y,size.width(),size.height()),picture,picture.rect())
            bounds.setTop(y+size.height())
        painter.setPen(QColor('#cec7f4' if icon and not icon.isNull() else '#aab2c6'))
        painter.drawText(bounds,Qt.AlignmentFlag.AlignCenter,option.fontMetrics.elidedText(
            status,Qt.TextElideMode.ElideRight,bounds.width()))
        painter.restore()


class PreviewSlider(QSlider):
    mark_changed = Signal(int, int, bool)
    song_mark_clicked = Signal(int)

    def __init__(self):
        super().__init__(Qt.Orientation.Horizontal)
        self.marks = (None, None)
        self.song_marks = {}
        self.dragging_mark = None
        self.setSingleStep(100)
        self.setPageStep(5000)

    def track_geometry(self):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        slider = QStyle.ComplexControl.CC_Slider
        groove = self.style().subControlRect(slider, option, QStyle.SubControl.SC_SliderGroove, self)
        handle = self.style().subControlRect(slider, option, QStyle.SubControl.SC_SliderHandle, self)
        return groove.x() + handle.width() // 2, max(1, groove.width() - handle.width()), handle, option.upsideDown

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            left, span, handle, inverted = self.track_geometry()
            point = event.position().toPoint()
            if point.y() < self.rect().center().y() - 2:
                for when in self.song_marks.values():
                    if self.minimum() <= when <= self.maximum():
                        x = left + QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), when, span, inverted)
                        if abs(point.x() - x) <= 6:
                            self.song_mark_clicked.emit(when)
                            event.accept()
                            return
            if abs(point.y() - self.rect().center().y()) <= 10:
                for index, mark in enumerate(self.marks):
                    if mark is not None and self.minimum() <= mark <= self.maximum():
                        x = left + QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), mark, span, inverted)
                        if abs(point.x() - x) <= 7:
                            self.dragging_mark = index
                            event.accept()
                            return
            if not handle.contains(point):
                self.setValue(QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), point.x() - left,
                                                            span, inverted))
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.dragging_mark is None:
            super().mouseMoveEvent(event)
            return
        self.drag_mark(event, finished=False)

    def mouseReleaseEvent(self, event):
        if self.dragging_mark is not None and event.button() == Qt.MouseButton.LeftButton:
            self.drag_mark(event, finished=True)
            self.dragging_mark = None
            return
        super().mouseReleaseEvent(event)

    def drag_mark(self, event, *, finished):
        left, span, _, inverted = self.track_geometry()
        value = QStyle.sliderValueFromPosition(self.minimum(), self.maximum(),
                                              round(event.position().x()) - left, span, inverted)
        self.mark_changed.emit(self.dragging_mark, value, finished)
        event.accept()

    def set_marks(self, start, end):
        self.marks = (start, end)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if all(mark is None for mark in self.marks):
            return
        left, span, _, inverted = self.track_geometry()
        center = self.rect().center().y()
        with QPainter(self) as painter:
            for when in self.song_marks.values():
                if self.minimum() <= when <= self.maximum():
                    x = left + QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), when, span, inverted)
                    painter.fillRect(QRect(x-1, center-9, 3, 5), QColor('#f0d477'))
            for mark, color in zip(self.marks, ('#7cddc9', '#ffc17e')):
                if mark is not None:
                    x = left + QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), mark, span, inverted)
                    painter.fillRect(QRect(x - 1, center - 6, 3, 13), QColor(color))


class VideoPreview(QWidget):
    def __init__(self):
        super().__init__()
        self.frame = QVideoFrame()
        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self.update_frame)

    def update_frame(self, frame):
        self.frame = frame
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor('#0d0f16'))
            if self.frame.isValid():
                self.frame.paint(painter, QRectF(self.rect()), QVideoFrame.PaintOptions())


class AnalysisWorker(QThread):
    progress = Signal(str, int)
    result = Signal(object)
    partial = Signal(object)
    failed = Signal(str)
    paused = Signal()

    def __init__(self, source, language, mode='full'):
        super().__init__()
        self.analysis_mode = mode
        self.source = source
        self.language = language
        self.stop = Event()

    def check(self):
        if self.stop.is_set():
            raise Paused()

    def run(self):
        try:
            payload = analyze(self.source, self.language, self.progress.emit, self.check, self.partial.emit, mode=self.analysis_mode)
            self.result.emit(payload)
        except Paused:
            self.paused.emit()
        except Exception as error:
            logging.exception('Analysis failed')
            self.failed.emit(str(error))


class ReplayWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(str(APP_ICON)))
        self.setMinimumSize(900, 640)
        self.resize(1240, 805)
        self.cover_cache = {}
        self.review_history = []
        self.context_proposal = None
        self.preview_queue = []
        self.setAcceptDrops(True)
        self.source = None
        self.worker = None
        self.clip_worker = None
        self.batch_worker = None
        self.batch_folder = None
        self.transcript_worker = None
        self.transcript_request = None
        self.subtitle_rows = []
        self.raw_subtitle_rows = []
        self.transcript_attempted = None
        self.transcript_continuation = None
        self.transcript_timer = QTimer(self)
        self.transcript_timer.setSingleShot(True)
        self.transcript_timer.timeout.connect(self.start_transcript)
        self.closing = False
        self.clips = []
        self.visible_clips = []
        self.filter = 'all'
        self.drafts = None
        self.editing_clip = None
        self.free_marks = (None, None)
        self.review_points = {}
        self.preview_range = None
        self.pending_preview = None
        self.clip_start = self.clip_end = None

        main = QWidget(objectName='main')
        layout = QVBoxLayout(main)
        layout.setContentsMargins(23, 20, 23, 19)
        layout.setSpacing(12)
        self.workspace_count = label('', 'muted')
        layout.addWidget(self.build_file_bar())

        self.status = label('选择本地回放文件，或把文件拖进窗口。', 'status')
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        status_row = QHBoxLayout()
        status_row.addWidget(self.status, 1)
        status_row.addWidget(self.workspace_count)
        self.open_batch_folder_button = QPushButton('打开成片目录')
        self.open_batch_folder_button.clicked.connect(self.open_batch_folder)
        self.open_batch_folder_button.hide()
        status_row.addWidget(self.open_batch_folder_button)
        layout.addLayout(status_row)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.workspace_split = QSplitter(Qt.Orientation.Horizontal)
        self.workspace_split.setChildrenCollapsible(False)
        self.workspace_split.setHandleWidth(8)
        self.workspace_split.addWidget(self.build_list())
        self.workspace_split.addWidget(self.build_preview())
        self.workspace_split.setSizes([520, 680])
        layout.addWidget(self.workspace_split, 1)
        self.setCentralWidget(main)
        self.refresh_table()
        self.cover_timer = QTimer(self)
        self.cover_timer.timeout.connect(self.update_cover_cells)
        self.cover_timer.start(2500)
        QApplication.instance().installEventFilter(self)

    def build_file_bar(self):
        frame = QFrame(objectName='fileBar')
        row = QHBoxLayout(frame)
        row.setContentsMargins(14, 10, 14, 10)
        mark = QLabel()
        mark.setPixmap(self.windowIcon().pixmap(QSize(28, 28)))
        row.addWidget(mark)
        row.addWidget(label(APP_NAME, 'title'))
        row.addSpacing(8)
        self.open_button = QPushButton('选择回放')
        self.open_button.setToolTip('选择本地视频，也可以把文件拖进窗口')
        self.open_button.clicked.connect(self.open_dialog)
        row.addWidget(self.open_button)
        self.file_name = label('未选择回放文件', 'fileNote')
        self.file_name.setMinimumWidth(10)
        self.file_name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.file_name.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.file_name, 1)
        row.addWidget(label('原声', 'muted'))
        self.language = QComboBox()
        self.language.addItem('英语', 'en')
        self.language.addItem('自动识别', None)
        self.language.currentIndexChanged.connect(self.restore_cache)
        row.addWidget(self.language)
        self.analysis_mode = QComboBox()
        self.analysis_mode.addItem('综合筛选','full')
        self.analysis_mode.addItem('台词快筛','speech')
        self.analysis_mode.setAccessibleName('筛选方式')
        self.analysis_mode.setToolTip('台词快筛分析语音和歌回；综合筛选还检查游戏画面。同一回放共用转写进度。')
        self.analysis_mode.currentIndexChanged.connect(self.restore_cache)
        row.addWidget(self.analysis_mode)
        self.start_button = QPushButton('开始分析')
        self.start_button.setEnabled(False)
        self.start_button.clicked.connect(self.start_analysis)
        row.addWidget(self.start_button)
        self.batch_button = QPushButton('一键成片', objectName='primary')
        self.batch_button.setToolTip('自动分析并导出推荐片段。只导出手动保留项时，请点「导出投稿包」。')
        self.batch_button.clicked.connect(self.start_batch)
        self.batch_button.setEnabled(False)
        row.addWidget(self.batch_button)
        return frame

    def build_list(self):
        panel = QFrame(objectName='panel')
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 14, 14, 12)
        layout.setSpacing(10)
        heading = QHBoxLayout()
        heading.addWidget(label('精彩片段', 'section'))
        heading.addStretch()
        self.copy_list = QPushButton('复制清单')
        self.copy_list.clicked.connect(self.copy_results)
        self.copy_list.setToolTip('复制当前筛选中的时间范围、标题和简介')
        self.cover_button = QPushButton('制作封面')
        self.cover_button.clicked.connect(self.open_cover)
        self.cover_button.setEnabled(False)
        layout.addLayout(heading)
        filters = QHBoxLayout()
        self.filters = {}
        for key, text in {'all': '全部', **CATEGORIES}.items():
            button = QPushButton(text, checkable=True)
            button.setProperty('filter', True)
            button.setChecked(key == 'all')
            button.clicked.connect(lambda checked=False, selected=key: self.set_filter(selected))
            self.filters[key] = button
            filters.addWidget(button)
        filters.addStretch()
        filters.addWidget(self.copy_list)
        self.clip_order = QComboBox()
        self.clip_order.setAccessibleName('片段排序')
        self.clip_order.setFixedWidth(106)
        self.clip_order.view().setMinimumWidth(165)
        self.clip_order.addItem('推荐优先', 'recommended')
        self.clip_order.addItem('按回放时间', 'time')
        self.clip_order.addItem('同梗相邻', 'related')
        self.clip_order.addItem('只看备选', 'reserve')
        self.clip_order.addItem('只看本模式独有推荐', 'exclusive')
        self.clip_order.setItemData(self.clip_order.count()-1,'两份清单中同类型、时间交集占并集至少一半的推荐视为同一段。',Qt.ItemDataRole.ToolTipRole)
        self.clip_order.currentIndexChanged.connect(self.refresh_table)
        heading.insertWidget(2,self.clip_order)
        layout.addLayout(filters)

        review_bar = QHBoxLayout()
        self.review_filter = QComboBox()
        self.review_filter.setAccessibleName('筛选审片状态')
        self.review_filter.setToolTip('按审片状态筛选清单')
        self.review_filter.addItem('全部状态', 'all')
        self.review_decision = QComboBox()
        self.review_decision.setAccessibleName('当前片段的审片状态')
        for key, caption in REVIEW_STATES.items():
            self.review_filter.addItem(caption, key)
            self.review_decision.addItem(caption, key)
        self.review_filter.currentIndexChanged.connect(self.refresh_table)
        self.review_decision.activated.connect(self.save_review_decision)
        heading.insertWidget(2,self.review_filter)
        review_bar.addWidget(label('当前片段', 'section'))
        review_bar.addWidget(self.review_decision)
        review_bar.addStretch()
        self.export_reviewed_button = QPushButton('导出已保留')
        self.export_reviewed_button.setToolTip('选择视频、封面、字幕和文案，按草稿边界导出。')
        self.export_reviewed_button.clicked.connect(lambda: self.start_batch(reviewed=True))
        review_bar.addWidget(self.cover_button)
        review_bar.addWidget(self.export_reviewed_button)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['片段 / 审片状态', '原片时间', '审片', '封面'])
        self.table.setMinimumWidth(300)
        self.table.setColumnHidden(2,True)
        self.table.setItemDelegateForColumn(0,ClipTitleDelegate(self.table))
        self.table.setItemDelegateForColumn(3,CoverCellDelegate(self.table))
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(70)
        self.table.setIconSize(QSize(64, 36))
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(3,86)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.cellClicked.connect(self.clip_cell_clicked)
        self.table.cellActivated.connect(lambda row, col: self.preview_row(row, col) if col != 3 else None)
        self.table.currentCellChanged.connect(self.show_detail)
        self.table.setAccessibleName('精彩片段清单')
        self.list_stack = QStackedWidget()
        self.list_stack.addWidget(self.table)
        layout.addWidget(self.list_stack, 1)
        self.empty = label('导入回放并开始分析后，可在这里挑选片段。', 'muted')
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.list_stack.addWidget(self.empty)
        layout.addLayout(review_bar)
        self.points_bar = QWidget()
        points_row = QHBoxLayout(self.points_bar)
        points_row.setContentsMargins(0,0,0,0)
        self.point_buttons = {}
        for key, caption in REVIEW_POINTS.items():
            button = QPushButton(caption)
            button.setEnabled(False)
            button.clicked.connect(lambda _, point=key: self.seek_transcript(self.review_points[point]))
            self.point_buttons[key] = button
            points_row.addWidget(button)
        points_row.addStretch()
        self.free_clip_button = QPushButton('自由选段')
        self.free_clip_button.setToolTip('取消当前候选的选择，在原片上手动标记另一段。')
        self.free_clip_button.clicked.connect(self.begin_free_clip)
        layout.addWidget(self.points_bar)
        row = QHBoxLayout()
        self.context_button = QPushButton('试听完整对话')
        self.context_button.clicked.connect(self.preview_context)
        row.addWidget(self.context_button)
        self.adopt_button = QPushButton('采用新边界')
        self.adopt_button.clicked.connect(self.adopt_context)
        row.addWidget(self.adopt_button)
        self.story_button = QPushButton('对照游戏画面')
        self.story_button.clicked.connect(self.open_story)
        points_row.addWidget(self.story_button)
        self.cut_tools = QPushButton('精剪工具')
        self.cut_menu = QMenu(self.cut_tools)
        self.cut_menu.aboutToShow.connect(self.populate_cut_menu)
        self.cut_tools.setMenu(self.cut_menu)
        row.addWidget(self.cut_tools)
        row.addStretch()
        row.addWidget(self.free_clip_button)
        layout.addLayout(row)
        return panel

    def build_preview(self):
        panel = QFrame(objectName='previewPanel')
        outer = QVBoxLayout(panel)
        outer.setContentsMargins(12, 10, 12, 10)
        self.preview_split = QSplitter(Qt.Orientation.Vertical)
        self.preview_split.setObjectName('previewSplit')
        self.preview_split.setAccessibleName('调整预览画面与字幕区高度')
        self.preview_split.setChildrenCollapsible(False)
        self.preview_split.setHandleWidth(9)
        outer.addWidget(self.preview_split)
        player_area = QWidget()
        layout = QVBoxLayout(player_area)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(5)
        self.preview_split.addWidget(player_area)
        heading = QHBoxLayout()
        heading.addWidget(label('原片预览', 'section'))
        self.focus_preview=QPushButton('放大画面',checkable=True)
        self.focus_preview.setEnabled(False)
        self.focus_preview.setToolTip('放大画面继续播放和打标，Esc 返回工作台')
        self.focus_preview.toggled.connect(self.set_preview_focus)
        heading.addWidget(self.focus_preview)
        self.leave_preview=QShortcut(QKeySequence(Qt.Key.Key_Escape),self)
        self.leave_preview.setEnabled(False)
        self.leave_preview.activated.connect(lambda: self.focus_preview.setChecked(False))
        heading.addStretch()
        self.jump_time = QLineEdit(objectName='jumpTime')
        self.jump_time.setAccessibleName('跳转到原片时间')
        self.jump_time.setPlaceholderText('00:00:00')
        self.jump_time.setToolTip('输入小时:分钟:秒、分钟:秒或秒数，支持小数秒。')
        self.jump_time.setFixedWidth(124)
        self.jump_time.setMaxLength(20)
        self.jump_time.setEnabled(False)
        self.jump_time.returnPressed.connect(self.jump_to_time)
        heading.addWidget(self.jump_time)
        self.jump_button = QPushButton('跳转')
        self.jump_button.setEnabled(False)
        self.jump_button.clicked.connect(self.jump_to_time)
        heading.addWidget(self.jump_button)
        layout.addLayout(heading)
        self.video_stack = QStackedWidget()
        self.video_stack.setMinimumSize(330, 86)
        placeholder = QWidget(objectName='videoPlaceholder')
        empty_layout = QVBoxLayout(placeholder)
        empty = label('选择回放后可预览原片', 'muted')
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty)
        self.video_stack.addWidget(placeholder)
        self.video = VideoPreview()
        self.video_stack.addWidget(self.video)
        layout.addWidget(self.video_stack, 4)

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(0.72)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoSink(self.video.sink)
        self.player.hasVideoChanged.connect(self.preview_video_changed)
        self.player.mediaStatusChanged.connect(self.on_media_status)
        self.player.seekableChanged.connect(self.seekable_changed)
        self.player.positionChanged.connect(self.position_changed)
        self.player.durationChanged.connect(self.duration_changed)
        self.player.playbackStateChanged.connect(self.state_changed)
        self.player.errorOccurred.connect(self.preview_error)

        player_bar = QHBoxLayout()
        self.play = QPushButton('播放', objectName='playControl')
        self.play.setEnabled(False)
        self.play.setToolTip('空格键切换播放和暂停')
        self.play.clicked.connect(self.toggle_play)
        player_bar.addWidget(self.play)
        self.seek = PreviewSlider()
        self.seek.setAccessibleName('原片播放进度')
        self.seek.setToolTip('← / → 跳播 5 秒，Shift + ← / → 跳播 30 秒')
        self.seek.setEnabled(False)
        self.seek.valueChanged.connect(self.seek_video)
        self.seek.mark_changed.connect(self.drag_clip_mark)
        self.seek.song_mark_clicked.connect(self.preview_boundary)
        player_bar.addWidget(self.seek, 1)
        self.time = label('00:00:00 / 00:00:00', 'muted')
        player_bar.addWidget(self.time)
        layout.addLayout(player_bar)
        layout.addLayout(self.build_clip_tools())

        details_area = QWidget()
        layout = QVBoxLayout(details_area)
        layout.setContentsMargins(0,1,0,0)
        layout.setSpacing(4)
        self.preview_split.addWidget(details_area)
        self.detail_title = label('查看片段', 'detailTitle')
        self.detail_title.setWordWrap(True)
        layout.addWidget(self.detail_title)
        self.detail = label('点选左侧片段，可看片段摘要并从对应时间开始播放。', 'details')
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(40)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.detail_meta = label('', 'muted')
        layout.addWidget(self.detail_meta)
        self.detail_tabs = QTabWidget()
        overview = QWidget()
        overview_layout = QVBoxLayout(overview)
        overview_layout.addWidget(self.detail)
        overview_layout.addStretch()
        self.detail_tabs.addTab(self.build_transcript(), '字幕校对')
        self.detail_tabs.addTab(overview, '片段简介')
        self.publication = PublicationPanel(self)
        self.detail_tabs.addTab(self.publication, '投稿预览')
        self.detail_tabs.currentChanged.connect(lambda _: self.publication.refresh())
        layout.addWidget(self.detail_tabs, 1)
        self.preview_split.setSizes([400,225])
        self.preview_split.handle(1).setToolTip('上下拖动，调整画面和字幕的高度')
        return panel

    def set_preview_focus(self, active):
        if active:
            self.review_layout_sizes=(self.workspace_split.sizes(),self.preview_split.sizes())
        self.workspace_split.widget(0).setVisible(not active)
        self.preview_split.widget(1).setVisible(not active)
        self.focus_preview.setText('返回工作台' if active else '放大画面')
        self.leave_preview.setEnabled(active)
        if not active:
            left, below = self.review_layout_sizes
            self.workspace_split.setSizes(left)
            self.preview_split.setSizes(below)
            self.keep_selection_visible()

    def build_transcript(self):
        self.transcript_panel = QWidget()
        panel = QVBoxLayout(self.transcript_panel)
        panel.setContentsMargins(0, 0, 0, 0)
        panel.setSpacing(4)
        heading = QHBoxLayout()
        heading.addWidget(label('双语文本', 'section'))
        terms = QPushButton('本地词表')
        terms.clicked.connect(self.edit_terms)
        heading.addWidget(terms)
        expand=QPushButton('放大')
        expand.setToolTip('在大窗口逐句试听和校对译文')
        expand.clicked.connect(self.expand_transcript)
        heading.addWidget(expand)
        self.transcript_status = label('', 'muted')
        self.transcript_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        heading.addWidget(self.transcript_status, 1)
        self.transcript_retry = QPushButton('重试')
        self.transcript_retry.clicked.connect(self.retry_transcript)
        self.transcript_retry.hide()
        heading.addWidget(self.transcript_retry)
        self.subtitle_button = QPushButton('导出 SRT')
        self.subtitle_button.setToolTip('按当前切片边界导出字幕，时间从切片开头算起。')
        menu = QMenu(self.subtitle_button, objectName='subtitleMenu')
        self.subtitle_actions = {}
        for mode, caption in (('bilingual', '中英双语'), ('chinese', '仅中文'), ('original', '仅原文')):
            action = menu.addAction(caption)
            action.triggered.connect(lambda _, choice=mode: self.export_subtitle(choice))
            self.subtitle_actions[mode] = action
        self.subtitle_button.setMenu(menu)
        self.set_subtitle_rows([])
        heading.addWidget(self.subtitle_button)
        panel.addLayout(heading)
        self.transcript_text = QTextBrowser(objectName='transcript')
        self.transcript_text.setReadOnly(True)
        self.transcript_text.setOpenLinks(False)
        self.transcript_text.anchorClicked.connect(self.transcript_link)
        self.transcript_text.setAccessibleName('选中片段的原话和中文翻译')
        self.transcript_text.setMinimumHeight(105)
        panel.addWidget(self.transcript_text, 1)
        self.transcript_text.setPlaceholderText('选中切片后，可逐句试听和校对译文。')
        return self.transcript_panel

    def build_clip_tools(self):
        controls = QVBoxLayout()
        controls.setSpacing(6)
        markers = QHBoxLayout()
        self.mark_start_button = QPushButton('标起点')
        self.mark_start_button.clicked.connect(lambda: self.mark_clip(start=True))
        markers.addWidget(self.mark_start_button)
        self.start_time = QPushButton('—', objectName='markTime')
        self.start_time.setAccessibleName('起点时间')
        self.start_time.setToolTip('预览起点前后各 3 秒')
        self.start_time.clicked.connect(lambda: self.preview_boundary(self.clip_start))
        self.start_time.setStyleSheet('color:#7cddc9;')
        markers.addWidget(self.start_time, 1)
        self.mark_end_button = QPushButton('标终点')
        self.mark_end_button.clicked.connect(lambda: self.mark_clip(start=False))
        markers.addWidget(self.mark_end_button)
        self.end_time = QPushButton('—', objectName='markTime')
        self.end_time.setAccessibleName('终点时间')
        self.end_time.setToolTip('预览终点前后各 3 秒')
        self.end_time.clicked.connect(lambda: self.preview_boundary(self.clip_end))
        self.end_time.setStyleSheet('color:#ffc17e;')
        markers.addWidget(self.end_time, 1)
        controls.addLayout(markers)

        actions = QHBoxLayout()
        self.clear_clip_button = QPushButton('清除标记')
        self.clear_clip_button.clicked.connect(self.clear_marks)
        actions.addWidget(self.clear_clip_button)
        self.zoom_button = QPushButton('局部时间轴', checkable=True, objectName='clipZoom')
        self.zoom_button.setToolTip('放大选段及其前后时间，拖动双色标记微调边界。')
        self.zoom_button.toggled.connect(self.update_timeline)
        actions.addWidget(self.zoom_button)
        actions.addStretch()
        self.preview_clip_button = QPushButton('预览选段')
        self.preview_clip_button.clicked.connect(self.preview_clip)
        actions.addWidget(self.preview_clip_button)
        self.export_clip_button = QPushButton('导出 MP4')
        self.export_clip_button.clicked.connect(self.export_clip)
        actions.addWidget(self.export_clip_button)
        controls.addLayout(actions)

        self.clip_message = label('', 'muted')
        self.clip_message.setWordWrap(True)
        self.clip_message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.clip_message.hide()
        controls.addWidget(self.clip_message)
        self.update_clip_controls()
        return controls

    def dragEnterEvent(self, event):
        if not self.worker and not self.clip_worker and not self.batch_worker and event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            if len(urls) == 1 and urls[0].isLocalFile() and Path(urls[0].toLocalFile()).is_file():
                event.acceptProposedAction()

    def dropEvent(self, event):
        if not self.worker and not self.clip_worker and not self.batch_worker and event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            if len(urls) == 1 and urls[0].isLocalFile():
                self.open_source(Path(urls[0].toLocalFile()))
                event.acceptProposedAction()

    def open_dialog(self):
        name, _ = QFileDialog.getOpenFileName(self, '选择直播回放', '',
                                             '视频文件 (*.mp4 *.mkv *.mov *.webm *.ts *.m4v *.avi);;所有文件 (*)')
        if name:
            self.open_source(Path(name))

    def open_source(self, path):
        if self.worker or self.clip_worker or self.batch_worker or not path.is_file():
            return
        self.set_transcript_range()
        self.clips = []
        self.drafts = self.editing_clip = None
        self.free_marks = (None, None)
        self.focus_preview.setChecked(False)
        self.source = path.resolve()
        self.preview_queue.clear()
        self.batch_folder = None
        self.open_batch_folder_button.hide()
        self.preview_range = self.pending_preview = None
        self.zoom_button.setChecked(False)
        self.jump_time.clear()
        self.player.stop()
        self.clear_marks()
        self.set_clip_message('')
        self.player.setSource(QUrl.fromLocalFile(str(self.source)))
        self.file_name.setToolTip(str(self.source))
        self.update_filename()
        self.set_filter('all')
        self.review_filter.setCurrentIndex(0)
        self.restore_cache()
        self.update_batch_button()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        main = self.centralWidget()
        if main is not None:
            index = self.table.currentIndex()
            if index.isValid() and self.table.visualRect(index).intersects(self.table.viewport().rect()):
                QTimer.singleShot(0, self.keep_selection_visible)
            compact = self.height() < 720
            main.layout().setContentsMargins(*((10,8,10,8) if compact else (16,14,16,14)))
            main.layout().setSpacing(5 if compact else 12)
        self.update_filename()

    def keep_selection_visible(self):
        index = self.table.currentIndex()
        if index.isValid():
            self.table.scrollTo(index)

    def update_filename(self):
        if self.source and hasattr(self, 'file_name'):
            self.file_name.setText(self.file_name.fontMetrics().elidedText(
                self.source.name, Qt.TextElideMode.ElideMiddle, max(48, self.file_name.width()-4)))

    def restore_cache(self):
        if not self.source:
            return
        try:
            job = job_directory(self.source, self.language.currentData())
            if self.drafts is None or self.drafts.job != job:
                self.drafts = ReviewStore(job)
                self.review_history.clear()
                self.editing_clip = None
            self.restore_export_menu(job)
            mode = self.analysis_mode.currentData()
            cached = completed_result(job,mode)
            previous = read_json(result_path(job,mode)) if cached is None else None
            needs_review = previous is not None
            provisional = read_json(verified_path(job,mode))
            songs = read_json(job / 'detected-songs.json')
        except OSError:
            self.status.setText('无法读取回放文件。请重新选择。')
            return
        if previous and previous.get('version') == RESULT_VERSION and previous.get('retry_pending'):
            self.accept_result(previous)
            return
        self.clips = provisional or (previous['clips'] if previous else None) or songs or []
        self.progress.hide()
        if cached is not None:
            self.accept_result(cached)
            self.start_button.setEnabled(False)
            self.start_button.setText('已完成')
            return
        resumable = job.is_dir() and any(job.glob('*.json'))
        if needs_review:
            self.status.setText('可用已有转写重新筛选，按新的推荐规则更新清单。')
        elif resumable:
            self.status.setText('发现已保存的进度。')
        else:
            self.status.setText('回放已就绪。可生成精华清单，也可一键成片。')
        self.empty.setText('分析完成后，片段会按回放时间排列。')
        self.start_button.setText('重新筛选' if needs_review else '继续分析' if resumable else '开始分析')
        self.start_button.setEnabled(True)
        self.refresh_table()

    def start_analysis(self):
        if self.worker:
            self.request_pause()
            return
        if not self.source or self.batch_worker:
            return
        if self.finish_transcript_before(self.start_analysis):
            return
        self.worker = AnalysisWorker(self.source, self.language.currentData(), self.analysis_mode.currentData())
        self.worker.progress.connect(self.update_progress)
        self.worker.result.connect(self.accept_result)
        self.worker.partial.connect(self.accept_partial)
        self.worker.failed.connect(self.show_error)
        self.worker.paused.connect(self.show_paused)
        self.worker.finished.connect(self.worker_finished)
        self.open_button.setEnabled(False)
        self.language.setEnabled(False)
        self.cover_button.setEnabled(False)
        self.update_batch_button()
        self.start_button.setText('暂停分析')
        self.update_progress('正在读取回放…', 0)
        self.worker.start()

    def request_pause(self):
        self.worker.stop.set()
        self.start_button.setEnabled(False)
        self.status.setText('正在暂停，已完成的分段会保留。')

    def update_progress(self, message, percent):
        if ((self.worker and self.worker.stop.is_set()) or
                (self.batch_worker and self.batch_worker.stop.is_set())):
            return
        self.status.setText(message if percent < 0 else f'{message}  ·  {percent}%')
        self.progress.setRange(0, 0 if percent < 0 else 100)
        if percent >= 0:
            self.progress.setValue(percent)
        self.progress.show()

    def accept_result(self, result):
        self.clips = result['clips']
        reserves = sum(bool(clip.get('reserve')) for clip in self.clips)
        count = f'推荐 {len(self.clips)-reserves} 条' + (f' · 备选 {reserves} 条' if reserves else '')
        pending = len(result.get('retry_pending', []))
        state = f'部分完成 · {pending} 项待重试' if pending else ('台词快筛完成' if result.get('mode') == 'speech' else '分析完成')
        self.status.setText(f'{state} · 回放 {timestamp(result["duration"])} · {count}')
        self.empty.setText('这段回放里没有找到可推荐的片段。')
        self.start_button.setText('继续补查' if pending else '已完成')
        self.start_button.setEnabled(bool(pending))
        self.progress.hide()
        self.refresh_table()

    def accept_partial(self, songs):
        self.clips = songs
        self.refresh_table()

    def show_error(self, message):
        self.status.setText(f'分析中止。{message.strip()[:460]}')
        self.start_button.setText('重试分析')
        self.start_button.setEnabled(True)
        self.progress.hide()

    def show_paused(self):
        self.status.setText('分析已暂停。可以从已保存的分段继续。')
        self.start_button.setText('继续分析')
        self.start_button.setEnabled(True)
        self.progress.hide()

    def worker_finished(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        self.open_button.setEnabled(self.clip_worker is None and self.batch_worker is None)
        self.language.setEnabled(True)
        self.update_cover_button(self.table.currentRow())
        self.update_batch_button()
        if self.closing:
            self.close()
        else:
            self.start_transcript()

    def update_batch_button(self):
        self.analysis_mode.setEnabled(self.worker is None and self.batch_worker is None)
        if self.batch_worker is not None:
            self.batch_button.setEnabled(not self.batch_worker.stop.is_set())
        else:
            self.batch_button.setEnabled(self.source is not None and not self.worker and not self.clip_worker)
        count = len(self.reviewed_clips())
        self.export_reviewed_button.setText(f'导出投稿包 · {count}' if count else '导出投稿包')
        self.export_reviewed_button.setEnabled(bool(count and self.source and not
                                                   (self.worker or self.batch_worker or self.clip_worker)))

    def reviewed_clips(self):
        if self.drafts is None:
            return []
        return [{**self.drafts.effective_clip(clip), 'review_id': clip_id(clip)}
                for clip in self.drafts.merged_clips(self.clips)
                if self.drafts.state(clip) == 'keep']

    def start_batch(self, reviewed=False):
        if self.batch_worker:
            self.cancel_batch()
            return
        if not self.source or self.worker or self.clip_worker:
            return
        clips = self.reviewed_clips() if reviewed else None
        if reviewed and not clips:
            return
        if self.finish_transcript_before(lambda: self.start_batch(reviewed)):
            return
        package = None
        if reviewed:
            waiting = []
            for clip in clips:
                path = cover_record_path(self.drafts.job, clip['review_id'])
                state, _, _, versions, pending = cover_info(path, self.cover_cache)
                if pending or (versions and state.startswith('已出图')):
                    waiting.append(f'{self.display_copy(clip)["title"]} · {state}')
            package = package_dialog(self, len(clips), waiting)
            if not package:
                self.start_transcript()
                return
        self.batch_folder = None
        self.open_batch_folder_button.hide()
        self.batch_worker = BatchWorker(self.source, self.language.currentData(), self.player.activeAudioTrack(),
                                        QApplication.font(), self, reviewed_clips=clips, package=package,
                                        mode=self.analysis_mode.currentData())
        self.batch_worker.progress.connect(self.update_progress)
        self.batch_worker.analysis_result.connect(self.accept_result)
        self.batch_worker.folder_ready.connect(self.set_batch_folder)
        self.batch_worker.succeeded.connect(self.batch_succeeded)
        self.batch_worker.failed.connect(self.batch_failed)
        self.batch_worker.stopped.connect(self.batch_stopped)
        self.batch_worker.finished.connect(self.batch_finished)
        self.open_button.setEnabled(False)
        self.language.setEnabled(False)
        self.start_button.setEnabled(False)
        self.update_cover_button(self.table.currentRow())
        self.update_clip_controls()
        self.batch_button.setText('取消成片')
        self.update_batch_button()
        self.update_progress('正在准备一键成片…', 0)
        self.batch_worker.start()

    def cancel_batch(self):
        self.batch_worker.cancel()
        self.update_batch_button()
        self.status.setText('正在停止成片，已完成的文件会保留。')

    def set_batch_folder(self, path):
        self.batch_folder = Path(path)
        old_menu = self.open_batch_folder_button.menu()
        self.open_batch_folder_button.setMenu(None)
        if old_menu is not None:
            old_menu.deleteLater()
        self.open_batch_folder_button.setToolTip(path)
        self.open_batch_folder_button.show()

    def restore_export_menu(self, job):
        batches = published_folders(self.source, job)
        if not batches:
            self.batch_folder = None
            self.open_batch_folder_button.hide()
            return
        latest, children = batches[0]
        self.set_batch_folder(str(latest))
        menu = QMenu(self.open_batch_folder_button)
        menu.addAction('打开最近成片目录').triggered.connect(self.open_batch_folder)
        for path in children:
            menu.addAction(path.name).triggered.connect(
                lambda _, p=path: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p))))
        if len(batches) > 1:
            history = menu.addMenu('其他导出批次')
            for path, _ in batches[1:]:
                history.addAction(path.name).triggered.connect(
                    lambda _, p=path: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p))))
        self.open_batch_folder_button.setMenu(menu)

    def open_batch_folder(self):
        if self.batch_folder is not None:
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.batch_folder))):
                self.status.setText(f'成片目录  {self.batch_folder}')

    def batch_succeeded(self, count):
        if count:
            self.status.setText(f'导出完成 · {count} 条切片 · {self.batch_folder}')
        else:
            reserve=sum(1 for c in self.clips if c.get('reserve') and self.review_state(c)=='pending')
            skipped=sum(self.review_state(c)=='skip' for c in self.clips)
            context=sum(self.review_state(c)=='context' for c in self.clips)
            reasons=[f'{value} 条{label}' for value,label in ((reserve,'备选待审'),(skipped,'已跳过'),(context,'待补前文')) if value]
            if self.start_button.text()=='继续补查':
                reasons.append('部分分析可点「继续补查」重试')
            if reserve:
                reasons.append('在清单中把想导出的备选标为「保留」')
            reason='。'.join(reasons) if reasons else '这场回放尚未找到达到推荐条件的片段'
            self.status.setText(f'本轮导出 0 条。{reason}。')

    def batch_failed(self, problem):
        self.status.setText(f'成片中止。{problem.strip()[:360]}')

    def batch_stopped(self):
        self.status.setText('一键成片已停止。可以接着处理剩余片段。')

    def batch_finished(self):
        worker, self.batch_worker = self.batch_worker, None
        worker.deleteLater()
        message = self.status.text()
        self.restore_cache()
        self.status.setText(message)
        self.open_button.setEnabled(True)
        self.language.setEnabled(True)
        self.batch_button.setText('一键成片')
        self.update_batch_button()
        self.update_clip_controls()
        if self.closing:
            self.close()
        else:
            self.start_transcript()

    def set_filter(self, category):
        self.filter = category
        self.refresh_table()

    def refresh_table(self):
        blocker = QSignalBlocker(self.table)
        previous_row = self.table.currentRow()
        selected_id = (clip_id(self.visible_clips[previous_row])
                       if 0 <= previous_row < len(self.visible_clips) else None)
        clips = self.drafts.merged_clips(self.clips) if self.drafts else self.clips
        state_filter = self.review_filter.currentData()
        self.visible_clips = [clip for clip in clips if self.filter in ('all', clip['category'])
                              and state_filter in ('all', self.review_state(clip))]
        empty_message='当前筛选没有片段。'
        if self.clip_order.currentData() == 'exclusive':
            mode=self.analysis_mode.currentData()
            other_mode='speech' if mode=='full' else 'full'
            current=completed_result(self.drafts.job,mode) if self.drafts else None
            other=completed_result(self.drafts.job,other_mode) if self.drafts else None
            if current is None or other is None:
                self.visible_clips=[]
                empty_message='综合筛选和台词快筛都完成后，可对照两份推荐清单。'
            else:
                unique={clip_id(c) for c in exclusive_recommendations(current['clips'],other['clips'])}
                self.visible_clips=sorted((c for c in self.visible_clips if clip_id(c) in unique),key=recommendation_order)
                empty_message='当前筛选下没有本模式独有的推荐。'
        elif self.clip_order.currentData() == 'reserve':
            self.visible_clips = sorted((c for c in self.visible_clips if c.get('reserve')), key=recommendation_order)
        elif self.clip_order.currentData() == 'related':
            self.visible_clips = group_related(sorted(self.visible_clips, key=recommendation_order))
        elif self.clip_order.currentData() == 'recommended':
            self.visible_clips.sort(key=recommendation_order)
        else:
            self.visible_clips.sort(key=lambda clip: clip['start'])
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.visible_clips))
        for row, clip in enumerate(self.visible_clips):
            color = COLORS[clip['category']]
            start, end = self.draft_bounds(clip)
            values = [self.display_copy(clip)['title'], f'{timestamp(start / 1000)}\n{timestamp(end / 1000)}',
                      f'{clip_type(clip)}\n{REVIEW_STATES[self.review_state(clip)]}', '自动封面']
            for column, text in enumerate(values):
                cell = QTableWidgetItem(text)
                if column == 0:
                    meta = f'{clip_type(clip)}  ·  {REVIEW_STATES[self.review_state(clip)]}'
                    cell.setData(Qt.ItemDataRole.UserRole, (meta,color))
                    cell.setData(Qt.ItemDataRole.AccessibleDescriptionRole, meta)
                if column == 2:
                    cell.setForeground(QColor(color))
                cell.setToolTip(text)
                self.table.setItem(row, column, cell)
        for key, button in self.filters.items():
            count = sum(key in ('all', clip['category']) for clip in clips)
            caption={'all':'全部','game':'游戏','chat':'闲聊','song':'歌回'}[key]
            button.setText(f'{caption} {count}' if clips else caption)
            button.setToolTip(CATEGORIES.get(key,'全部片段'))
            button.setChecked(key == self.filter)
        self.copy_list.setEnabled(bool(self.visible_clips))
        self.list_stack.setCurrentWidget(self.table if self.visible_clips else self.empty)
        if not self.visible_clips and (clips or self.clip_order.currentData()=='exclusive'):
            self.empty.setText(empty_message)
        elif not clips and self.empty.text().startswith(('综合筛选和台词快筛','当前筛选')):
            self.empty.setText('当前没有可显示的片段。')
        if self.visible_clips:
            fallback = max(0, min(previous_row, len(self.visible_clips) - 1))
            row = next((i for i, clip in enumerate(self.visible_clips) if clip_id(clip) == selected_id), fallback)
            self.table.setCurrentCell(row, 0)
        self.update_cover_cells()
        self.workspace_count.setText(f'清单 {len(clips)} 条  ·  已保留 {len(self.reviewed_clips())} 条' if clips else '')
        blocker.unblock()
        self.show_detail(self.table.currentRow())
        self.update_batch_button()

    def display_copy(self, clip):
        return publication_copy(self.drafts.job,clip) if self.drafts else clip

    def review_state(self, clip):
        return self.drafts.state(clip) if self.drafts else 'pending'

    def draft_bounds(self, clip):
        return self.drafts.bounds(clip) if self.drafts else clip_bounds(clip)

    def save_review_decision(self, _):
        self.apply_review(self.review_decision.currentData())

    def apply_review(self, state, advance=False):
        clip=self.editing_clip
        if not clip or not self.drafts or self.batch_worker:
            return
        old=self.drafts.state(clip)
        previous=list(self.visible_clips)
        current=self.table.currentRow()
        if state != old:
            try:
                self.drafts.save(clip,state=state,expected_state=old)
            except (OSError,ValueError) as error:
                self.drafts.entries=self.drafts.read()
                self.refresh_table()
                self.set_clip_message(f'审片状态暂未保存。{error}')
                return
            self.review_history.append((self.drafts.job,clip,old,state))
            self.review_history=self.review_history[-40:]
        self.refresh_table()
        if advance:
            visible={clip_id(c):i for i,c in enumerate(self.visible_clips)}
            for other in previous[current+1:]+previous[:current]:
                target=visible.get(clip_id(other))
                if target is not None and self.drafts.state(other)=='pending':
                    self.table.setCurrentCell(target,0)
                    self.preview_row(target,0)
                    return
            self.player.pause()
            self.preview_queue.clear()
            self.pending_preview=self.preview_range=None
            self.status.setText('当前筛选下的待审片段已看完。')

    def undo_review(self):
        if not self.review_history or not self.drafts or self.batch_worker:
            return
        job,clip,old,state=self.review_history[-1]
        if job != self.drafts.job:
            return
        try:
            self.drafts.save(clip,state=old,expected_state=state)
        except ValueError as error:
            self.review_history.pop()
            self.drafts.entries=self.drafts.read()
            self.refresh_table()
            self.status.setText(str(error))
            return
        except OSError as error:
            self.status.setText(str(error))
            return
        self.review_history.pop()
        self.refresh_table()
        for i,other in enumerate(self.visible_clips):
            if clip_id(other)==clip_id(clip):
                self.table.setCurrentCell(i,0)
                break
        self.status.setText(f'已撤销上一项审片操作 · {clip["title"]}')

    def begin_free_clip(self):
        self.pending_preview = self.preview_range = None
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)

    def show_detail(self, row, *_):
        self.update_cover_button(row)
        clip = self.visible_clips[row] if 0 <= row < len(self.visible_clips) else None
        if ((clip_id(self.editing_clip) if self.editing_clip else None) != (clip_id(clip) if clip else None)):
            self.editing_clip = clip
            self.clip_start, self.clip_end = self.draft_bounds(clip) if clip else self.free_marks
            self.update_timeline()
            self.update_clip_controls()
            if not self.clip_worker:
                self.set_clip_message('')
        else:
            self.editing_clip = clip
        self.context_proposal = None
        self.adopt_button.hide()
        self.context_button.setEnabled(bool(clip and self.drafts and clip['category'] != 'song'))
        self.story_button.setVisible(bool(clip and clip['category'] == 'game'))
        self.points_bar.setVisible(bool(self.review_points) or not self.story_button.isHidden())
        self.seek.song_marks = (song_marks(self.drafts.job, *self.draft_bounds(clip), WINDOW*1000)
                               if clip and self.drafts and clip['category']=='song' else {})
        self.seek.update()
        self.review_decision.setEnabled(clip is not None and self.drafts is not None)
        self.free_clip_button.setEnabled(clip is not None)
        if self.publication.isVisible():
            self.publication.refresh()
        self.review_decision.setCurrentIndex(self.review_decision.findData(self.review_state(clip) if clip else 'pending'))
        if clip is None:
            self.detail_title.setText('查看片段')
            self.detail.setText('点选左侧片段，可看片段摘要并从对应时间开始播放。')
            self.detail_meta.clear()
            self.set_transcript_range()
            return
        post=self.display_copy(clip)
        self.detail_title.setText(post['title'])
        hook = clip.get('hook')
        self.detail.setText(f'{post["summary"]}\n看点  {hook}' if hook and hook!=post['summary'] else post['summary'])
        start, end = self.draft_bounds(clip)
        interval = f'{timestamp(start / 1000)} – {timestamp(end / 1000)}'
        review = '  ·  草稿' if (start, end) != clip_bounds(clip) else ''
        parts = self.current_parts()
        cuts = f'  ·  保留 {len(parts)} 段' if len(parts)>1 else ''
        self.detail_meta.setText(f'{interval}  ·  {EVIDENCE_LABELS.get(clip["basis"], "手动选段")}{review}{cuts}')
        self.set_transcript_range(start, end, clip=clip)

    def set_transcript_range(self, start=None, end=None, *, clip=None):
        request = None
        if self.source and start is not None and end is not None and start < end:
            points = clip is not None and clip['category'] != 'song'
            hint = f'{clip["title"]}\n{clip["summary"]}' if points else ''
            request = TranscriptRequest(self.source, self.language.currentData(), start, end,
                                        max(0, self.player.activeAudioTrack()), points, hint,
                                        tuple(map(tuple, self.current_parts())) if clip and len(self.current_parts())>1 else ())
        if request == self.transcript_request:
            return
        self.transcript_timer.stop()
        self.transcript_request = request
        self.transcript_attempted = None
        if self.transcript_worker is not None:
            self.transcript_worker.stop.set()
        self.transcript_panel.setEnabled(request is not None)
        self.transcript_text.clear()
        self.set_subtitle_rows([])
        self.show_review_points({})
        self.transcript_retry.hide()
        self.transcript_status.setToolTip('')
        if request is not None:
            self.transcript_status.setText('等待转写和翻译…')
            self.transcript_timer.start(180)

    def start_transcript(self):
        request = self.transcript_request
        if (self.closing or request is None or request == self.transcript_attempted or
                self.worker or self.batch_worker or self.transcript_worker or self.transcript_continuation):
            return
        self.transcript_attempted = request
        self.transcript_status.setText('正在读取选段转写…')
        self.transcript_status.setToolTip('')
        self.transcript_retry.hide()
        self.transcript_worker = TranscriptWorker(request, self)
        self.transcript_worker.status.connect(self.update_transcript_status)
        self.transcript_worker.rows.connect(self.show_transcript_rows)
        self.transcript_worker.points.connect(self.receive_review_points)
        self.transcript_worker.result.connect(self.transcript_completed)
        self.transcript_worker.failed.connect(self.transcript_failed)
        self.transcript_worker.finished.connect(self.transcript_finished)
        self.transcript_worker.start()

    def finish_transcript_before(self, continuation):
        if self.transcript_worker is None:
            return False
        self.transcript_continuation = continuation
        self.transcript_attempted = None
        self.transcript_worker.stop.set()
        self.transcript_status.setText('等待当前操作…')
        return True

    def transcript_is_current(self, request):
        return (request == self.transcript_request and self.transcript_worker is not None
                and not self.transcript_worker.stop.is_set())

    def update_transcript_status(self, request, message):
        if self.transcript_is_current(request):
            self.transcript_status.setText(message)

    def show_transcript_rows(self, request, rows):
        if not self.transcript_is_current(request):
            return
        self.render_transcript(request, rows)

    def expand_transcript(self):
        dialog=QDialog(self)
        dialog.setWindowTitle('双语文本 · '+(self.editing_clip['title'] if self.editing_clip else '自由选段'))
        dialog.resize(760,560)
        layout=QVBoxLayout(dialog)
        browser=QTextBrowser(objectName='transcript')
        font=browser.font()
        font.setPointSize(max(13,font.pointSize()+2))
        browser.setFont(font)
        browser.setPlaceholderText('正在等待选段台词…')
        browser.setOpenLinks(False)
        browser.anchorClicked.connect(self.transcript_link)
        layout.addWidget(browser)
        footer=QHBoxLayout()
        play=QPushButton('暂停 / 继续')
        play.clicked.connect(self.toggle_play)
        footer.addWidget(play)
        footer.addStretch()
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText('关闭')
        buttons.rejected.connect(dialog.reject)
        footer.addWidget(buttons)
        layout.addLayout(footer)
        def sync():
            bar=browser.verticalScrollBar()
            position=bar.value()
            browser.setHtml(self.transcript_markup(self.subtitle_rows) if not self.transcript_text.document().isEmpty() else '')
            bar.setValue(position)
        sync()
        self.transcript_text.textChanged.connect(sync)
        try:
            dialog.exec()
        finally:
            self.transcript_text.textChanged.disconnect(sync)
            dialog.deleteLater()

    def render_transcript(self, request, rows):
        self.raw_subtitle_rows = list(rows)
        if self.drafts:
            rows = corrected_rows(self.drafts.job, request.audio_track, rows)
        self.set_subtitle_rows(rows)
        scroll = self.transcript_text.verticalScrollBar()
        position = scroll.value()
        self.transcript_text.setHtml(self.transcript_markup(rows))
        scroll.setValue(position)

    def transcript_markup(self, rows):
        def line_html(text):
            return escape(text).replace('\n', '<br>')

        return ''.join(
            '<p style="margin:3px 0 12px 0;">'
            + f'<span style="font-size:15px;font-weight:600;color:#f0f1f7">{line_html(translation or original)}</span>'
            + (f'<br><span style="color:#bcc4d5">{line_html(original)}</span>' if translation else '')
            + f'<br><a style="color:#b9acfa" href="listen:{i}">▶ {timestamp(start)}</a>　'
            + f'<a style="color:#9fdbcf" href="edit:{i}">校对双语</a>　'
            + (f'<a style="color:#b4b2c5" href="proof:{i}">设为标题依据</a>' if self.editing_clip else '')
            + '</p>'
            for i, (start, _, original, translation) in enumerate(rows)
        )

    def set_subtitle_rows(self, rows):
        self.subtitle_rows = rows
        if hasattr(self,'publication'):
            self.publication.show_opening(rows)
        translated = bool(rows) and all(row[3].strip() for row in rows)
        self.subtitle_button.setEnabled(bool(rows))
        for mode, action in self.subtitle_actions.items():
            action.setEnabled(bool(rows) if mode == 'original' else translated)

    def export_subtitle(self, mode):
        request = self.transcript_request
        if request is None or not self.subtitle_actions[mode].isEnabled():
            return
        if request.ranges:
            rows = timeline_rows(self.subtitle_rows, request.ranges)
            content = render_srt(rows, 0, sum(b-a for a,b in request.ranges), mode)
        else:
            content = render_srt(self.subtitle_rows, request.start_ms, request.end_ms, mode)
        if not content:
            self.status.setText('这个选段里没有可导出的字幕。')
            return
        suffix = {'original': 'original', 'chinese': 'zh', 'bilingual': 'zh-en'}[mode]
        start = timestamp(request.start_ms // 1000).replace(':', '-')
        filename = f'{request.source.stem[:90]}_片段_{start}.{suffix}.srt'
        dialog = QFileDialog(self, '导出字幕', str(request.source.parent), 'SubRip 字幕 (*.srt)')
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix('srt')
        dialog.selectFile(filename)
        if not dialog.exec():
            return
        path = Path(dialog.selectedFiles()[0])
        if path.suffix.lower() != '.srt':
            self.status.setText('请使用 .srt 文件扩展名。')
            return
        payload = content.encode('utf-8')
        output = QSaveFile(str(path))
        if output.open(QIODevice.OpenModeFlag.WriteOnly) and output.write(payload) == len(payload) and output.commit():
            self.status.setText(f'字幕已保存至 {path}')
        else:
            self.status.setText(f'无法保存字幕。{output.errorString()}')

    def seek_transcript(self, position):
        if self.player.isSeekable():
            self.seek_video(position)
            self.seek.setFocus()

    def receive_review_points(self, request, points):
        if self.transcript_is_current(request):
            self.show_review_points(points)

    def show_review_points(self, points):
        self.review_points = points
        self.points_bar.setVisible(any(v is not None for v in points.values()) or not self.story_button.isHidden())
        for key, button in self.point_buttons.items():
            position = points.get(key)
            button.setVisible(position is not None)
            button.setEnabled(position is not None)
            button.setToolTip(timestamp_ms(position) if position is not None else '没有可定位的转写位置。')

    def transcript_completed(self, request, rows):
        self.show_transcript_rows(request, rows)
        self.update_transcript_status(request, '原话 · 中文翻译' if rows else '这段没有识别到可转写的语音。')

    def transcript_failed(self, request, message):
        if self.transcript_is_current(request):
            self.transcript_status.setText('双语文本暂不可用')
            self.transcript_status.setToolTip(message)
            self.transcript_retry.show()

    def retry_transcript(self):
        self.transcript_attempted = None
        self.start_transcript()

    def transcript_finished(self):
        worker, self.transcript_worker = self.transcript_worker, None
        worker.deleteLater()
        continuation, self.transcript_continuation = self.transcript_continuation, None
        if self.closing:
            self.close()
            return
        if continuation:
            continuation()
        self.start_transcript()

    def update_cover_button(self, row):
        self.cover_button.setEnabled(self.source is not None and self.worker is None and self.batch_worker is None and
                                     0 <= row < len(self.visible_clips))

    def update_cover_cells(self):
        if self.drafts is None:
            return
        if self.publication.isVisible():
            self.publication.refresh()
        for row, clip in enumerate(self.visible_clips):
            path = cover_record_path(self.drafts.job, clip_id(clip))
            state, icon, *_ = cover_info(path, self.cover_cache)
            item = self.table.item(row, 3)
            if item and (state != item.text() or icon.cacheKey() != item.icon().cacheKey()):
                item.setText(state)
                item.setIcon(icon)
            if item:
                item.setToolTip(f'{state} · 点击编辑封面或选择版本')

    def clip_cell_clicked(self, row, column):
        if column != 3 or not self.drafts:
            self.preview_row(row, column)
            return
        if not self.cover_button.isEnabled():
            return
        clip = self.visible_clips[row]
        path = cover_record_path(self.drafts.job, clip_id(clip))
        _, _, task, versions, pending = cover_info(path, self.cover_cache)
        menu = QMenu(self)
        edit = menu.addAction('编辑当前封面')
        select = menu.addAction(f'预览已出图 · {len(versions)} 版') if versions else None
        copy = menu.addAction('复制等待中的 Codex 指令') if pending else None
        rect = self.table.visualItemRect(self.table.item(row, column))
        action = menu.exec(self.table.viewport().mapToGlobal(rect.bottomLeft()))
        if not action:
            return
        if action == edit:
            self.open_cover()
        elif action == select:
            artwork = versions[0][0].image() if len(versions) == 1 else choose_art(self, versions)
            if artwork is not None:
                self.open_cover(artwork)
        elif action == copy:
            QApplication.clipboard().setText(task.instruction())
            self.status.setText('已复制这条切片的 Codex 指令。')

    def current_parts(self):
        if self.editing_clip and self.drafts:
            return ranges_for(self.drafts.effective_clip(self.editing_clip))
        return [(self.clip_start,self.clip_end)] if self.clip_start is not None and self.clip_end is not None else []

    def populate_cut_menu(self):
        self.cut_menu.clear()
        clip = self.editing_clip
        active = self.drafts is not None and not (self.worker or self.batch_worker or self.clip_worker)
        edit = self.cut_menu.addAction('多段精剪 / 同梗对照')
        edit.setEnabled(bool(active and clip))
        edit.triggered.connect(self.edit_cut_plan)
        queue=self.cut_menu.addMenu('连续审片')
        queue.setEnabled(bool(active and (clip or self.review_history)))
        for key,state in enumerate(('keep','skip','context'),1):
            action=queue.addAction(f'{REVIEW_STATES[state]}并试听下一条   Ctrl+{key}')
            action.setEnabled(bool(clip))
            action.triggered.connect(lambda _, value=state:self.apply_review(value,True))
        undo=queue.addAction('撤销上次审片   Ctrl+Z')
        undo.setEnabled(bool(self.review_history))
        undo.triggered.connect(self.undo_review)
        classify = self.cut_menu.addAction('调整片段类型')
        classify.setEnabled(bool(active and clip))
        classify.triggered.connect(self.change_clip_category)
        if clip and clip['category'] == 'song':
            split = self.cut_menu.addAction('在播放位置拆成两首')
            split.setEnabled(active)
            split.triggered.connect(self.split_current_song)
        find = self.cut_menu.addAction('搜索整场台词')
        find.setEnabled(bool(self.drafts and self.player.duration()))
        find.triggered.connect(self.search_transcript)
        miss = self.cut_menu.addAction('把自由选段记为漏选')
        miss.setEnabled(bool(active and not clip and self.clip_range_valid()))
        miss.triggered.connect(self.record_missed)
        report = self.cut_menu.addAction('查看漏选复测和审片记录')
        report.setEnabled(self.drafts is not None)
        report.triggered.connect(self.review_report)

    def change_clip_category(self):
        clip = self.editing_clip
        if not clip or not self.drafts:
            return
        category_keys = list(CATEGORIES)
        name, ok = QInputDialog.getItem(self, '调整片段类型', '这段内容主要是',
                                        list(CATEGORIES.values()), category_keys.index(clip['category']), False)
        if not ok:
            return
        category = next(key for key in category_keys if CATEGORIES[key] == name)
        try:
            self.drafts.save(clip, category=category)
        except OSError as error:
            self.set_clip_message(str(error))
            return
        self.refresh_table()
        self.status.setText(f'已将「{clip["title"]}」归入{name}。')

    def search_transcript(self):
        if not self.drafts or not self.player.duration():
            return
        track = max(0, self.player.activeAudioTrack())
        dialog = TranscriptSearch(self, searchable_rows(self.drafts.job, track), self.player.duration())
        accepted = dialog.exec()
        self.player.pause()
        self.preview_queue.clear()
        self.pending_preview = self.preview_range = None
        if accepted and dialog.chosen:
            self.begin_free_clip()
            self.clip_start, self.clip_end = dialog.chosen
            self.save_clip_bounds()
            self.seek_video(self.clip_start)
        dialog.deleteLater()

    def edit_cut_plan(self):
        clip = self.editing_clip
        if not clip or not self.drafts or not self.player.duration():
            self.status.setText('先选中已载入的切片。')
            return
        pool = self.drafts.merged_clips(self.clips)
        related = [self.drafts.effective_clip(c) for c in related_clips(clip, pool)] if clip['category']!='song' else []
        parts = self.current_parts()
        callbacks = []
        if clip['category'] != 'song' and self.player.activeAudioTrack() in (-1, 0):
            callbacks = source_callbacks(self.drafts.job, parts, self.player.duration(), WINDOW*1000)
        dialog = CutDialog(self, parts, timestamp_ms, parse_seek_time, related, self.seek.song_marks, callbacks,
                           clip.get('callback_cut') if clip['category']!='song' else None)
        accepted = dialog.exec()
        self.player.pause()
        self.preview_queue.clear()
        self.preview_range = self.pending_preview = None
        if accepted:
            try:
                self.drafts.save(clip, ranges=dialog.parts)
                self.clip_start, self.clip_end = self.drafts.bounds(clip)
                self.refresh_table()
                self.update_timeline()
                self.update_clip_controls()
                self.status.setText(f'已保存 {len(dialog.parts)} 段，导出视频和字幕会使用这些区间。')
            except (ValueError, OSError) as error:
                self.set_clip_message(str(error))

    def split_current_song(self):
        clip = self.editing_clip
        if not self.drafts or not clip:
            return
        point = self.player.position()
        self.player.pause()
        text, ok = QInputDialog.getText(self, '拆分串烧', '第二首起点（原片时间）', text=timestamp_ms(point))
        if not ok:
            return
        at = parse_seek_time(text)
        start, end = self.drafts.bounds(clip)
        if at is None or not start < at < end:
            self.set_clip_message('分歌位置需在当前片段内。')
            return
        names = []
        for i in (1,2):
            title, ok = QInputDialog.getText(self, '拆分串烧', f'第 {i} 首的标题', text=f'{clip["title"]} · {i}')
            if not ok or not title.strip():
                return
            names.append(title.strip())
        try:
            self.drafts.split_song(clip, at, names)
            self.refresh_table()
            self.status.setText('两首歌已单独保留，原串烧已标为跳过。')
        except (OSError, ValueError) as error:
            self.set_clip_message(str(error))

    def record_missed(self):
        if self.editing_clip or not self.drafts or not self.clip_range_valid():
            return
        title, ok = QInputDialog.getText(self, '记录漏选片段', '这段的看点是什么？')
        if not ok or not title.strip():
            return
        name, ok = QInputDialog.getItem(self, '记录漏选片段', '片段类型', list(CATEGORIES.values()), 1, False)
        if not ok:
            return
        category = next(k for k,v in CATEGORIES.items() if v == name)
        clip = {'category':category, 'title':title.strip(), 'summary':title.strip(), 'basis':'manual',
                'start':self.clip_start/1000, 'end':self.clip_end/1000, 'manual':True, 'missed':True}
        try:
            self.drafts.save(clip, state='keep')
            self.refresh_table()
            self.status.setText('漏选片段已保留，可在「漏选复测」中对照分析结果。')
        except OSError as error:
            self.set_clip_message(str(error))

    def review_report(self):
        from PySide6.QtWidgets import QMessageBox
        entries = self.drafts.entries
        missed = [e['clip'] for e in entries.values() if e['clip'].get('missed')]
        lines = []
        for clip in missed:
            a,b = clip_bounds(clip)
            matches = [other for other in self.clips if other['category'] == clip['category']]
            matched, manual_share, candidate_share = temporal_match((a,b), matches)
            line = f'{timestamp(a/1000)} · {clip["title"]}'
            if matched:
                line += (f'\n　时间重合 · 手选区间的 {manual_share:.0%}，候选区间的 {candidate_share:.0%}'
                         f' · {matched["title"]}')
            else:
                line += '\n　这段没有同类型候选。'
            lines.append(line)
        reviewed = sum(e['state'] != 'pending' for e in entries.values())
        kept = sum(e['state'] == 'keep' for e in entries.values())
        adjusted = sum(tuple(e['bounds']) != clip_bounds(e['clip']) or bool(e.get('ranges')) for e in entries.values())
        changed_edges = sum((len(e.get('ranges', [])) - 1) * 2 if e.get('ranges') else 0 for e in entries.values())
        changed_edges += sum(sum(old != new for old, new in zip(clip_bounds(e['clip']), e['bounds']))
                             for e in entries.values())
        seen = set(self.drafts.activity) & {clip_id(c) for c in self.clips}
        seen_kept = sum(entries.get(k, {}).get('state') == 'keep' for k in seen)
        ratio = f'看过 {len(seen)} 条候选，其中保留 {seen_kept} 条。'
        if seen_kept:
            ratio += f'平均看 {len(seen)/seen_kept:.1f} 条保留一条。'
        message = (ratio + f'\n本轮候选 {len(self.clips)} 条，已标记 {reviewed} 条，保留 {kept} 条，'
                   f'改过边界或分段 {adjusted} 条，当前共 {changed_edges} 处改动。\n\n'
                   + ('按同类候选的时间重合度对照，标题和实际看点可回原片核对。\n'+'\n'.join(lines)
                      if missed else '这场还没有手动记录的漏选片段。'))
        QMessageBox.information(self, '漏选复测和审片记录', message)

    def preview_context(self):
        if not self.editing_clip or self.drafts is None:
            return
        if not self.player.duration():
            self.set_clip_message('正在读取原片时长，请稍候再试听。')
            return
        start, end = self.draft_bounds(self.editing_clip)
        bounds = context_bounds(self.drafts.job, start, end, self.player.duration(),
                                max(0, self.player.activeAudioTrack()), WINDOW * 1000)
        self.context_proposal = bounds
        self.adopt_button.setVisible(bounds != (start, end))
        self.set_clip_message(f'试听范围  {timestamp_ms(bounds[0])} – {timestamp_ms(bounds[1])}')
        self.play_range(*bounds)

    def adopt_context(self):
        if self.context_proposal and self.editing_clip:
            self.clip_start, self.clip_end = self.context_proposal
            self.save_clip_bounds()

    def open_story(self):
        if self.editing_clip and self.source:
            start, end = self.draft_bounds(self.editing_clip)
            when = show_story(self, self.source, start / 1000, end / 1000, self.editing_clip.get('visual_peak'))
            if when is not None:
                self.seek_transcript(when)

    def transcript_link(self, url):
        if not self.transcript_request or not url.path().isdigit():
            return
        index = int(url.path())
        if not 0 <= index < len(self.subtitle_rows):
            return
        row = self.subtitle_rows[index]
        request = self.transcript_request
        if url.scheme() == 'listen':
            self.play_range(round(row[0] * 1000), round(row[1] * 1000))
        elif url.scheme() == 'proof' and self.drafts and self.editing_clip:
            try:
                update_mapping(post_path(self.drafts.job,self.editing_clip), {'proof': {
                    'start':round(row[0]*1000),'end':round(row[1]*1000),'original':row[2],'translation':row[3],
                    'audio_track':request.audio_track}})
                self.publication.refresh()
                self.status.setText('已将这句原话存入投稿预览。')
            except OSError as error:
                self.status.setText(f'标题依据未保存。{error}')
        elif url.scheme() == 'edit' and self.drafts:
            if index >= len(self.raw_subtitle_rows):
                return
            raw = self.raw_subtitle_rows[index]
            dialog = QDialog(self)
            dialog.setWindowTitle('校对双语台词')
            dialog.resize(490,300)
            form = QFormLayout(dialog)
            original,translated = QPlainTextEdit(row[2]),QPlainTextEdit(row[3])
            translated.setPlaceholderText('可填写中文译文')
            form.addRow('原文',original)
            form.addRow('中文',translated)
            buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel)
            buttons.button(QDialogButtonBox.StandardButton.Save).setText('保存校对')
            buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
            original.textChanged.connect(lambda: buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(bool(original.toPlainText().strip())))
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            form.addRow(buttons)
            if dialog.exec() and self.transcript_request == request:
                try:
                    save_translation(self.drafts.job,request.audio_track,raw,translated.toPlainText().strip() or None,
                                     original=original.toPlainText().strip())
                    self.render_transcript(request,self.raw_subtitle_rows)
                    self.transcript_status.setText('双语校对已保存')
                except OSError as error:
                    self.status.setText(f'台词未保存。{error}')
            dialog.deleteLater()

    def edit_terms(self):
        path = glossary_path()
        old = read_json(path) or {}
        text, accepted = QInputDialog.getMultiLineText(self, '本地词表', '每行填写 原词 = 中文译名，供新翻译使用',
                                                       '\n'.join(f'{k} = {v}' for k, v in old.items()))
        if not accepted:
            return
        terms = {}
        for line in text.splitlines():
            if not line.strip():
                continue
            key, separator, value = line.partition('=')
            if not separator or not key.strip() or not value.strip():
                self.status.setText('词表未保存。每行需包含原词、等号和译名。')
                return
            terms[key.strip()] = value.strip()
        changes = {key: None for key in old.keys() - terms.keys()}
        changes.update({key: value for key, value in terms.items() if old.get(key) != value})
        try:
            update_mapping(path, changes)
            self.status.setText('本地词表已保存。新翻译将参考这些译名。')
        except OSError as error:
            self.status.setText(f'词表未保存。{error}')

    def open_cover(self, artwork=None):
        row = self.table.currentRow()
        if not self.source or self.worker or self.batch_worker or not (0 <= row < len(self.visible_clips)):
            return
        if self.finish_transcript_before(lambda: self.open_cover(artwork)):
            return
        try:
            job = job_directory(self.source, self.language.currentData())
        except OSError:
            self.status.setText('无法读取回放文件，请重新选择后制作封面。')
            return
        self.player.pause()
        clip = self.visible_clips[row]
        effective=self.drafts.effective_clip(clip) if self.drafts else clip
        post=publication_copy(job,{**effective,'review_id':clip_id(clip)})
        dialog = CoverDialog(self.source, post, self, job=job, key=clip_id(clip), current_time=self.player.position())
        if artwork is not None and not isinstance(artwork, bool) and dialog.worker:
            dialog.worker.succeeded.connect(lambda _: dialog.show_illustration(artwork, '所选 Codex 插画'))
        dialog.exec()
        dialog.deleteLater()
        self.update_cover_cells()
        self.publication.refresh()
        self.start_transcript()

    def preview_row(self, row, _):
        if not (0 <= row < len(self.visible_clips)):
            return
        clip = self.visible_clips[row]
        if self.drafts:
            try:
                self.drafts.viewed(clip)
            except OSError as error:
                self.status.setText(f'审片记录未保存。{error}')
        start, end = self.draft_bounds(clip)
        self.set_transcript_range(start, end, clip=clip)
        self.play_sequence(self.current_parts())

    def play_sequence(self, parts):
        if parts:
            self.preview_queue = list(parts[1:])
            self.start_preview(*parts[0])

    def play_range(self, start, end):
        self.preview_queue.clear()
        self.start_preview(start, end)

    def start_preview(self, start, end):
        self.pending_preview = (start, end)
        if self.player.isSeekable():
            self.play_pending()
        else:
            self.player.play()

    def play_pending(self):
        if self.pending_preview is not None:
            start, end = self.pending_preview
            self.pending_preview = None
            self.preview_range = None
            self.player.setPosition(start)
            self.preview_range = (start, end)
            self.player.play()

    def preview_video_changed(self, has_video):
        if not has_video:
            self.focus_preview.setChecked(False)
        self.focus_preview.setEnabled(has_video)
        self.video_stack.setCurrentIndex(int(has_video))
        self.update_clip_controls()

    def seekable_changed(self, seekable):
        if seekable:
            self.play_pending()
        self.update_seek_controls()
        self.update_clip_controls()

    def on_media_status(self, status):
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            self.play.setEnabled(True)
            if self.player.isSeekable():
                self.play_pending()

    def preview_error(self, _, message):
        if self.source:
            self.play.setEnabled(False)
            self.file_name.setToolTip(f'{self.source}\n预览无法播放：{message}')
            self.detail_meta.setText(f'本机播放器无法预览该文件。{message}')

    def seek_video(self, position):
        if self.zoom_button.isChecked() and not self.seek.minimum() <= position <= self.seek.maximum():
            self.zoom_button.setChecked(False)
        self.pending_preview = None
        if self.preview_range and not self.preview_range[0] <= position <= self.preview_range[1]:
            self.preview_range = None
        self.player.setPosition(position)

    def jump_to_time(self):
        if not self.jump_button.isEnabled():
            return
        position = parse_seek_time(self.jump_time.text())
        message = ''
        if position is None:
            message = '输入时间，例如 01:23:45、12:34，或直接输入秒数 90.5。'
        elif position > self.player.duration():
            message = '跳转时间超出了这段回放的时长。'
        if message:
            self.jump_time.setFocus()
            self.jump_time.selectAll()
            QToolTip.showText(self.jump_time.mapToGlobal(self.jump_time.rect().bottomLeft()), message, self.jump_time)
            return
        QToolTip.hideText()
        self.seek_video(position)
        self.seek.setFocus()

    def eventFilter(self, receiver, event):
        if (event.type() == QEvent.Type.KeyPress and isinstance(receiver, QWidget) and receiver.window() is self
                and not isinstance(self.focusWidget(), (QLineEdit, QTextBrowser, QComboBox))):
            key = event.key()
            modifiers = event.modifiers()
            if modifiers == Qt.KeyboardModifier.ControlModifier and self.drafts and not (self.worker or self.clip_worker or self.batch_worker):
                decisions={Qt.Key.Key_1:'keep', Qt.Key.Key_2:'skip', Qt.Key.Key_3:'context'}
                if key in decisions and self.editing_clip:
                    if not event.isAutoRepeat():
                        self.apply_review(decisions[key],True)
                    return True
                if key==Qt.Key.Key_Z and self.review_history:
                    if not event.isAutoRepeat():
                        self.undo_review()
                    return True
            if key == Qt.Key.Key_Space and modifiers == Qt.KeyboardModifier.NoModifier and self.play.isEnabled():
                if not event.isAutoRepeat():
                    self.toggle_play()
                return True
            if (key in (Qt.Key.Key_Left, Qt.Key.Key_Right)
                    and modifiers in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier)
                    and self.jump_button.isEnabled()):
                step = 30000 if modifiers == Qt.KeyboardModifier.ShiftModifier else 5000
                direction = -1 if key == Qt.Key.Key_Left else 1
                start, end = self.preview_range or (0, self.player.duration())
                self.seek_video(max(start, min(end, self.player.position() + direction * step)))
                return True
        return super().eventFilter(receiver, event)

    def position_changed(self, position):
        if not self.seek.isSliderDown():
            with QSignalBlocker(self.seek):
                self.seek.setValue(position)
        self.time.setText(f'{timestamp(position / 1000)} / {timestamp(self.player.duration() / 1000)}')
        if self.preview_range is not None and position >= self.preview_range[1]:
            end = self.preview_range[1]
            self.preview_range = None
            if self.preview_queue:
                self.start_preview(*self.preview_queue.pop(0))
                return
            self.player.pause()
            if position > end:
                self.player.setPosition(end)

    def duration_changed(self, duration):
        self.update_timeline()
        self.update_seek_controls()
        self.play.setEnabled(duration > 0)
        self.position_changed(self.player.position())
        self.update_clip_controls()

    def update_timeline(self, _=None):
        start, end = 0, min(self.player.duration(), 2**31 - 1)
        if self.zoom_button.isChecked() and self.clip_range_valid():
            start = max(0, self.clip_start - 20000)
            end = min(end, self.clip_end + 20000)
        with QSignalBlocker(self.seek):
            self.seek.setRange(start, end)
            self.seek.setValue(self.player.position())

    def update_seek_controls(self):
        enabled = self.player.isSeekable() and self.player.duration() > 0
        self.seek.setEnabled(enabled)
        self.jump_time.setEnabled(enabled)
        self.jump_button.setEnabled(enabled)

    def clip_range_valid(self):
        return (self.clip_start is not None and self.clip_end is not None and
                0 <= self.clip_start < self.clip_end <= self.player.duration())

    def update_clip_controls(self):
        can_mark = self.player.isSeekable() and self.player.hasVideo() and self.player.duration() > 0
        self.mark_start_button.setEnabled(can_mark)
        self.mark_end_button.setEnabled(can_mark)
        self.clear_clip_button.setEnabled(self.clip_start is not None or self.clip_end is not None)
        self.clear_clip_button.setText('恢复原边界' if self.editing_clip else '清除标记')
        self.zoom_button.setEnabled(can_mark and self.clip_range_valid())
        self.preview_clip_button.setEnabled(can_mark and self.clip_range_valid())
        can_export = (can_mark and self.clip_range_valid() and not self.batch_worker if self.clip_worker is None else
                      not self.clip_worker.isInterruptionRequested())
        self.export_clip_button.setEnabled(can_export)
        self.start_time.setText('—' if self.clip_start is None else timestamp_ms(self.clip_start))
        self.end_time.setText('—' if self.clip_end is None else timestamp_ms(self.clip_end))
        self.start_time.setEnabled(can_mark and self.clip_start is not None)
        self.end_time.setEnabled(can_mark and self.clip_end is not None)
        self.seek.set_marks(self.clip_start, self.clip_end)

    def set_clip_message(self, message):
        self.clip_message.setText(message)
        self.clip_message.setVisible(bool(message))

    def mark_clip(self, start):
        position = min(self.player.position(), self.player.duration())
        if start:
            self.clip_start = position
        else:
            self.clip_end = position
        self.save_clip_bounds()

    def drag_clip_mark(self, index, position, finished):
        if index == 0:
            self.clip_start = min(position, self.clip_end - 1) if self.clip_end is not None else position
            position = self.clip_start
        else:
            self.clip_end = max(position, self.clip_start + 1) if self.clip_start is not None else position
            position = self.clip_end
        if finished:
            self.player.pause()
            self.seek_video(position)
            self.save_clip_bounds()
        else:
            self.update_clip_controls()

    def save_clip_bounds(self, *, reset_parts=False):
        self.update_timeline()
        self.update_clip_controls()
        if self.editing_clip is None:
            self.free_marks = self.clip_start, self.clip_end
        if not self.clip_range_valid():
            self.set_transcript_range()
            if not self.clip_worker and self.clip_start is not None and self.clip_end is not None:
                self.set_clip_message('起点需早于终点，请调整其中一个标记。')
            return
        if self.drafts and self.editing_clip:
            try:
                bounds = (self.clip_start, self.clip_end)
                self.drafts.save(self.editing_clip, bounds=bounds, ranges=[bounds] if reset_parts else None)
            except OSError as error:
                self.set_clip_message(f'边界暂未保存。{error}')
                return
            self.refresh_table()
        elif not self.editing_clip:
            self.set_transcript_range(self.clip_start, self.clip_end)
        if not self.clip_worker:
            duration = timestamp_ms(self.clip_end - self.clip_start)
            if self.editing_clip and not (self.worker or self.batch_worker):
                self.set_clip_message('')
                self.status.setText(f'草稿已保存 · 选段时长 {duration}')
            elif not self.editing_clip:
                self.set_clip_message(f'选段时长 {duration}')

    def clear_marks(self):
        if self.editing_clip:
            self.clip_start, self.clip_end = clip_bounds(self.editing_clip)
            self.save_clip_bounds(reset_parts=True)
            return
        self.clip_start, self.clip_end = self.free_marks = (None, None)
        self.set_transcript_range()
        self.update_timeline()
        self.update_clip_controls()
        if self.clip_worker is None:
            self.set_clip_message('')

    def preview_clip(self):
        if self.clip_range_valid():
            self.set_transcript_range(self.clip_start, self.clip_end, clip=self.editing_clip)
            self.play_sequence(self.current_parts())

    def preview_boundary(self, position):
        if position is not None and self.player.isSeekable():
            self.play_range(max(0, position - 3000), min(self.player.duration(), position + 3000))

    def export_clip(self):
        if self.clip_worker is not None:
            self.cancel_export()
            return
        if not self.source or self.batch_worker or not self.clip_range_valid():
            return
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MoviesLocation)
        dialog = QFileDialog(self, '导出选段', folder, 'MP4 视频 (*.mp4)')
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix('mp4')
        title = self.display_copy(self.editing_clip)['title'] if self.editing_clip else ''
        suggested = filename_part(title,'切片') if title else f'{self.source.stem[:90]}_片段_{timestamp(self.clip_start / 1000).replace(":", "-")}'
        if Path(suggested+'.mp4').is_reserved():
            suggested='切片_'+suggested
        dialog.selectFile(suggested+'.mp4')
        if not dialog.exec():
            return
        output = Path(dialog.selectedFiles()[0])
        if output.suffix.lower() != '.mp4':
            self.set_clip_message('请使用 .mp4 文件扩展名。')
            return
        self.clip_worker = ClipExport(self.source, output, self.clip_start, self.clip_end,
                                      self.player.activeAudioTrack(), self, ranges=self.current_parts(), title=title or None)
        self.clip_worker.progress.connect(self.export_progress)
        self.clip_worker.succeeded.connect(self.export_succeeded)
        self.clip_worker.failed.connect(self.export_failed)
        self.clip_worker.canceled.connect(self.export_canceled)
        self.clip_worker.finished.connect(self.export_finished)
        self.open_button.setEnabled(False)
        self.update_batch_button()
        self.export_clip_button.setText('取消导出')
        self.export_progress(0)
        self.clip_worker.start()

    def cancel_export(self):
        self.export_clip_button.setEnabled(False)
        self.set_clip_message('正在取消导出…')
        self.clip_worker.cancel()

    def export_progress(self, percent):
        if not self.clip_worker.isInterruptionRequested():
            self.set_clip_message(f'正在导出 MP4 · {percent}%')

    def export_succeeded(self, path):
        self.set_clip_message(f'已保存至 {path}')

    def export_failed(self, problem):
        self.set_clip_message(f'导出失败。{problem[:300]}')

    def export_canceled(self):
        self.set_clip_message('已取消导出。')

    def export_finished(self):
        worker, self.clip_worker = self.clip_worker, None
        worker.deleteLater()
        self.export_clip_button.setText('导出 MP4')
        self.open_button.setEnabled(self.worker is None)
        self.update_clip_controls()
        self.update_batch_button()
        if self.closing:
            self.close()

    def toggle_play(self):
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def state_changed(self, state):
        self.play.setText('暂停' if state == QMediaPlayer.PlaybackState.PlayingState else '播放')

    def copy_results(self):
        rows = []
        for clip in self.visible_clips:
            post = self.display_copy(clip)
            effective = self.drafts.effective_clip(clip) if self.drafts else clip
            ranges = ' ＋ '.join(f'{timestamp(a/1000)} – {timestamp(b/1000)}' for a,b in ranges_for(effective))
            rows.append(f'{ranges}  {clip_type(effective)}  {post["title"]}\n{post["summary"]}')
        QApplication.clipboard().setText('\n\n'.join(rows))
        self.status.setText(f'已复制 {len(self.visible_clips)} 个片段的时间和摘要。')

    def closeEvent(self, event):
        self.transcript_timer.stop()
        if self.worker or self.clip_worker or self.batch_worker or self.transcript_worker:
            self.closing = True
            if self.worker:
                self.request_pause()
            if self.clip_worker:
                self.cancel_export()
            if self.batch_worker:
                self.cancel_batch()
            if self.transcript_worker:
                self.transcript_worker.stop.set()
            event.ignore()
            return
        self.player.stop()
        self.player.setSource(QUrl())
        super().closeEvent(event)


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        output = (DATA / 'runtime.log').open('a', encoding='utf-8', buffering=1)
        sys.stdout = sys.stdout or output
        sys.stderr = sys.stderr or output
    logging.basicConfig(filename=DATA / 'app.log', encoding='utf-8', level=logging.WARNING)
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('Cuewing.Desktop')
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setWindowIcon(QIcon(str(APP_ICON)))
    app.setStyle('Fusion')
    app.setFont(QFont(register_chinese_font(), 10))
    app.setStyleSheet(STYLE)
    window = ReplayWindow()
    upkeep = QTimer(window)
    upkeep.setInterval(24*60*60*1000)
    upkeep.timeout.connect(lambda: QThreadPool.globalInstance().start(clean_interrupted_exports))
    upkeep.start()
    QThreadPool.globalInstance().start(clean_interrupted_exports)
    available = app.primaryScreen().availableGeometry()
    window.resize(min(window.width(), available.width()), min(window.height(), available.height() - 30))
    window.show()
    if len(sys.argv) > 1 and sys.argv[1]:
        source = Path(sys.argv[1])
        if source.is_file():
            QTimer.singleShot(0, lambda: window.open_source(source))
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
