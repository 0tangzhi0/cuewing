from PySide6.QtCore import QSize, Qt, QThread, Signal
from PySide6.QtGui import QIcon, QImageReader, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
                               QListView, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout)
from PIL.ImageQt import ImageQt

from codex_cover import latest_task, result_tasks
from cover import image_bytes
from media import event_moments, motion_peaks, timestamp, video_frames
from storage import read_json


def cover_info(path, cache):
    """Read large artwork only when the files that feed this row change."""
    task = latest_task(path)
    try:
        stamp = path.stat().st_mtime_ns
    except FileNotFoundError:
        stamp = None
    versions = [(candidate, candidate.revision()) for candidate in result_tasks(task)] if task else []
    signature = stamp, tuple(versions)
    if path in cache and cache[path][0] == signature:
        return cache[path][1]
    record = read_json(path) if stamp else None
    pix = QPixmap()
    active = bool(record and record.get('use_in_batch', True) and pix.loadFromData(image_bytes(record, 'image')))
    ready = []
    for candidate, revision in versions:
        if revision:
            reader = QImageReader(str(candidate.result))
            reader.setScaledSize(QSize(144, 81))
            thumb = reader.read()
            if not thumb.isNull() and candidate.image() is not None:
                ready.append((candidate, QIcon(QPixmap.fromImage(thumb))))
    pending = task is not None and all(candidate != task for candidate, _ in ready)
    state = '已用于成片' if active else '已出图' if ready else '等待 Codex' if pending else '自动封面'
    if pending and (active or ready):
        state += ' · 等待新版'
    icon = QIcon(pix.scaled(144, 81, Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation)) if active else ready[0][1] if ready else QIcon()
    info = state, icon, task, ready, pending
    cache[path] = signature, info
    return info


def choose_art(parent, versions):
    dialog = QDialog(parent)
    dialog.setWindowTitle('选择封面版本')
    layout = QVBoxLayout(dialog)
    gallery = QListWidget()
    gallery.setViewMode(QListView.ViewMode.IconMode)
    gallery.setIconSize(QSize(144, 81))
    gallery.setResizeMode(QListView.ResizeMode.Adjust)
    for i, (_, icon) in enumerate(versions, 1):
        gallery.addItem(QListWidgetItem(icon, f'插画 {i}'))
    gallery.setCurrentRow(0)
    layout.addWidget(gallery)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText('预览这一版')
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    gallery.itemDoubleClicked.connect(lambda _: dialog.accept())
    layout.addWidget(buttons)
    dialog.resize(520, 240)
    if dialog.exec():
        return versions[gallery.currentRow()][0].image()


def package_dialog(parent, count, waiting):
    dialog = QDialog(parent)
    dialog.setWindowTitle(f'导出投稿包 · {count} 条已保留')
    layout = QVBoxLayout(dialog)
    checks = {}
    for key, name in [('video', '切片视频 MP4'), ('cover', '最终封面 PNG'), ('srt', '字幕 SRT'),
                      ('copy', '投稿文案（标题和简介）')]:
        check = QCheckBox(name)
        check.setChecked(True)
        layout.addWidget(check)
        checks[key] = check
        if key == 'video':
            captions = QComboBox()
            captions.addItem('画面保留原样', '')
            captions.addItem('画面叠加中文字幕', 'burn_zh')
            captions.addItem('画面叠加中英双语字幕', 'burn_bilingual')
            captions.setAccessibleName('视频画面字幕')
            check.toggled.connect(captions.setEnabled)
            layout.addWidget(captions)
        if key == 'srt':
            languages = QComboBox()
            for name, keys in [('中英双语', ['srt']), ('仅中文', ['srt_zh']), ('仅原文', ['srt_en']),
                               ('中文和双语各一份', ['srt_zh','srt']),
                               ('中英双语、中文、原文各一份', ['srt','srt_zh','srt_en'])]:
                languages.addItem(name, keys)
            languages.setAccessibleName('SRT 字幕语言')
            check.toggled.connect(languages.setEnabled)
            layout.addWidget(languages)
    if waiting:
        note = QLabel('以下切片有待处理的插画。本次使用已选封面或自动封面。\n' + '\n'.join(waiting))
        note.setTextFormat(Qt.TextFormat.PlainText)
        note.setWordWrap(True)
        layout.addWidget(note)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
    submit = buttons.button(QDialogButtonBox.StandardButton.Save)
    submit.setText('导出投稿包')
    for check in checks.values():
        check.toggled.connect(lambda: submit.setEnabled(any(c.isChecked() for c in checks.values())))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if dialog.exec():
        files = {key for key, check in checks.items() if check.isChecked()}
        if 'video' in files and captions.currentData():
            files.add(captions.currentData())
        if 'srt' in files:
            files.remove('srt')
            files.update(languages.currentData())
        return files


class StoryFrames(QThread):
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, source, start, end, peak, parent):
        super().__init__(parent)
        self.source, self.start_s, self.end_s, self.peak = source, start, end, peak

    def check(self):
        if self.isInterruptionRequested():
            raise InterruptedError()

    def run(self):
        try:
            start, end = self.start_s, self.end_s
            peak = self.peak
            if peak is None or not start <= peak <= end:
                peaks = motion_peaks(self.source, start, end, self.check)
                peak = peaks[0] if peaks else (start + end) / 2
            frames = video_frames(self.source, event_moments(start, end, peak), self.check, (320, 180), lead_in=0)
            self.ready.emit([(t, ImageQt(image).copy()) for t, image in frames])
        except InterruptedError:
            pass
        except Exception as error:
            self.failed.emit(str(error))


def show_story(parent, source, start, end, peak):
    dialog = QDialog(parent)
    dialog.setWindowTitle('游戏瞬间')
    layout = QVBoxLayout(dialog)
    status = QLabel('正在读取动作前后的画面…')
    layout.addWidget(status)
    strip = QHBoxLayout()
    layout.addLayout(strip)
    worker = StoryFrames(source, start, end, peak, dialog)
    chosen = []

    def show(frames):
        status.setText('点画面跳到原片' if frames else '这个范围内没有读到画面。')
        for name, (when, image) in zip(('动作前', '瞬间', '动作后'), frames):
            button = QPushButton(f'{name}  {timestamp(when)}')
            button.setIcon(QIcon(QPixmap.fromImage(image)))
            button.setIconSize(QSize(140, 79))
            button.clicked.connect(lambda _, t=when: (chosen.append(round(t * 1000)), dialog.accept()))
            strip.addWidget(button)

    worker.ready.connect(show)
    worker.failed.connect(status.setText)
    worker.start()
    dialog.exec()
    worker.requestInterruption()
    worker.wait()
    return chosen[0] if chosen else None

