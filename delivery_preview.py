from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QImage, QImageReader, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton, QVBoxLayout)

from batch import automatic_cover, selected_cover_bytes
from media import timestamp


class CoverReader(QThread):
    ready = Signal(QImage)
    failed = Signal(str)

    def __init__(self, parent, source, job, clip):
        super().__init__(parent)
        self.source, self.job, self.clip = source, job, clip
        self.font = parent.font()

    def check(self):
        if self.isInterruptionRequested():
            raise InterruptedError()

    def run(self):
        try:
            data = selected_cover_bytes(self.job,self.clip)
            image = QImage.fromData(data) if data else automatic_cover(self.source,self.clip,self.font,self.check)
            self.check()
            self.ready.emit(image)
        except InterruptedError:
            pass
        except Exception as error:
            self.failed.emit(str(error))


class DeliveryPreview(QDialog):
    def __init__(self, parent, source, job, clip, duration):
        super().__init__(parent)
        self.setWindowTitle('投稿卡片预览')
        self.setMinimumWidth(410)
        self.image = QImage()
        self.alternative = QImage()
        hours,minutes,seconds=timestamp(duration).split(':')
        self.duration_text = f'{int(hours)}:{minutes}:{seconds}' if int(hours) else f'{int(minutes)}:{seconds}'
        outer = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.width_choice = QComboBox()
        self.width_choice.addItem('小图 · 176 像素',176)
        self.width_choice.addItem('大图 · 320 像素',320)
        controls.addWidget(self.width_choice)
        self.badges = QCheckBox('预览时长角标')
        self.badges.setChecked(True)
        controls.addWidget(self.badges)
        controls.addStretch()
        controls.addWidget(QLabel('成片 '+timestamp(duration)))
        outer.addLayout(controls)
        self.art = QLabel('正在读取导出封面…')
        self.art.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.art.setTextFormat(Qt.TextFormat.PlainText)
        self.art.setStyleSheet('background:#171820;color:#d4d2de;')
        artwork = QGridLayout()
        artwork.setHorizontalSpacing(8)
        self.alt_art=QLabel()
        self.alt_art.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.alt_art.setStyleSheet(self.art.styleSheet())
        self.alt_art.hide()
        artwork.addWidget(self.art,0,0)
        artwork.addWidget(self.alt_art,0,1)
        outer.addLayout(artwork)
        artwork.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.duration_badges=[]
        for canvas in (self.art,self.alt_art):
            label=QLabel(self.duration_text,canvas)
            label.setStyleSheet('color:white;background:rgba(0,0,0,178);border-radius:3px;padding:1px 3px;font-size:11px;')
            self.duration_badges.append(label)
        self.headline,self.alt_headline=QLabel(clip['title']),QLabel(clip['title'])
        for i,headline in enumerate((self.headline,self.alt_headline)):
            headline.setTextFormat(Qt.TextFormat.PlainText)
            headline.setWordWrap(True)
            headline.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            headline.setAlignment(Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignTop)
            headline.setToolTip(clip['title'])
            artwork.addWidget(headline,1,i)
        self.alt_headline.hide()
        summary=QLabel(clip.get('summary',''))
        summary.setTextFormat(Qt.TextFormat.PlainText)
        summary.setWordWrap(True)
        summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        outer.addWidget(summary)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText('关闭')
        compare=buttons.addButton('对照另一张封面…',QDialogButtonBox.ButtonRole.ActionRole)
        compare.clicked.connect(self.choose_alternative)
        self.compare_note=QLabel()
        self.compare_note.setWordWrap(True)
        self.compare_note.hide()
        outer.addWidget(self.compare_note)
        copy_button=buttons.addButton('复制投稿文案',QDialogButtonBox.ButtonRole.ActionRole)
        self.copy_menu=QMenu(copy_button)
        copy_button.setMenu(self.copy_menu)
        title,description=clip['title'],clip.get('summary','')
        for label,value in [('复制标题',title),('复制简介',description),('复制标题和简介',title+'\n\n'+description)]:
            action=self.copy_menu.addAction(label)
            action.setEnabled(bool(value.strip()))
            action.triggered.connect(lambda checked=False,text=value: QApplication.clipboard().setText(text))
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self.width_choice.currentIndexChanged.connect(self.resize_card)
        self.badges.toggled.connect(self.resize_card)
        self.resize_card()
        self.reader=CoverReader(self,source,job,clip)
        self.reader.ready.connect(self.display)
        self.reader.failed.connect(self.art.setText)

    def display(self, image):
        self.image=image
        self.resize_card()

    def choose_alternative(self):
        path,_=QFileDialog.getOpenFileName(self,'选择另一张成品封面','','封面 (*.png *.jpg *.jpeg *.webp)')
        if path:
            self.read_alternative(path)

    def read_alternative(self,path):
        reader=QImageReader(str(path))
        reader.setAutoTransform(True)
        size=reader.size()
        if size.isValid() and max(size.width(),size.height())>1024:
            reader.setScaledSize(size.scaled(1024,1024,Qt.AspectRatioMode.KeepAspectRatio))
        image=reader.read()
        self.compare_note.show()
        if image.isNull():
            self.compare_note.setText('无法读取所选图片。'+reader.errorString())
            return
        self.alternative=image
        self.alt_art.show()
        self.alt_headline.show()
        self.compare_note.setText('左边是当前导出封面，右边是所选图片。两张图使用相同预览尺寸。')
        self.resize_card()
        self.adjustSize()

    def resize_card(self):
        width=self.width_choice.currentData()
        for canvas,image,badge in zip((self.art,self.alt_art),(self.image,self.alternative),self.duration_badges):
            canvas.setFixedSize(width,round(width*9/16))
            if not image.isNull():
                canvas.setPixmap(QPixmap.fromImage(image).scaled(canvas.size(),
                                 Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
            badge.adjustSize()
            badge.move(width-badge.width()-3,canvas.height()-badge.height()-3)
            badge.setVisible(self.badges.isChecked() and not image.isNull())
        for headline in (self.headline,self.alt_headline):
            headline.setFixedWidth(width)
            headline.setFixedHeight(headline.fontMetrics().lineSpacing()*2+4)

    def show_preview(self):
        self.reader.start()
        try:
            self.exec()
        finally:
            self.reader.requestInterruption()
            self.reader.wait()
            self.deleteLater()

