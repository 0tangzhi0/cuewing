import base64
import hashlib
import io
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageStat
from PIL.ImageQt import ImageQt
from PySide6.QtCore import (QBuffer, QIODevice, QLockFile, QPoint, QPointF, QRect, QRectF, QSaveFile, QSize,
                            QSignalBlocker, QThread, QTimer, Qt, Signal)
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QFontMetricsF, QIcon, QImage, QImageReader, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QRubberBand,
                               QScrollArea, QSizePolicy, QSlider, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from analysis import WINDOW
from cut_plan import ranges_for, sample_parts
from cloud_cover import IllustrationDialog, illustration_request, illustration_response
from codex_cover import latest_task, prepare_task, result_tasks
from inference import PROJECTOR, RELEASE, WEIGHTS, LocalAnalyzer
from media import timestamp, video_frames
from storage import DATA, MODELS, TOOLS, read_json, write_json


COVER_SIZE = QSize(1280, 720)
CLOSING_PUNCTUATION = '，。！？、：；…）》】〕」』”’!?.,:;)]}'
OPENING_PUNCTUATION = '（《【〔「『“‘([{'
STYLES = {'clean': ('白字', '#fffefa', '#13101a'), 'moment': ('暖黄', '#ffe17a', '#2c1420'),
          'music': ('浅紫', '#f3dbff', '#200f32')}
POSITIONS = {'bottom_left': '左下', 'top_left': '左上', 'bottom_right': '右下', 'top_right': '右上'}
LAYOUTS = {'overlay': '原片叠字', 'split': '游戏＋人物'}
TITLE_SCHEMA = {'type': 'object', 'properties': {'titles': {'type': 'array', 'maxItems': 3,
                'items': {'type': 'string'}}}, 'required': ['titles'], 'additionalProperties': False}
CROP_FIELDS = ('x1', 'y1', 'x2', 'y2')
DESIGN_SCHEMA = {'type': 'object', 'properties': {
    **TITLE_SCHEMA['properties'], 'frame': {'type': 'integer'}, 'portrait_frame': {'type': 'integer'},
    **{field: {'type': 'integer'} for field in CROP_FIELDS}},
    'required': ['titles', 'frame', 'portrait_frame', *CROP_FIELDS], 'additionalProperties': False}
PORTRAIT_SCHEMA = {'type': 'object', 'properties': {'choice': {'type': 'integer'}},
                   'required': ['choice'], 'additionalProperties': False}


@dataclass(frozen=True)
class CoverOption:
    label: str
    when: float
    background: QImage
    title: str
    style: str
    position: str
    scale: int
    portrait: QImage | None = None
    layout: str = 'overlay'
    artwork: QImage | None = None

    def render(self):
        image = self.artwork if self.artwork is not None else self.background
        return render_cover(image, self.title, self.portrait, style=self.style,
                            position=self.position, scale=self.scale, layout=self.layout)


def frame_quality(image):
    gray = image.convert('L').resize((160, 90), Image.Resampling.LANCZOS)
    tone = ImageStat.Stat(gray)
    edges = gray.filter(ImageFilter.FIND_EDGES).crop((2, 2, 158, 88))
    return ImageStat.Stat(edges).mean[0] + tone.stddev[0] / 5 - abs(tone.mean[0] - 127) / 8


def small_frame(image, width=352, height=198):
    rgb = image.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatio,
                       Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_RGB888)
    return Image.frombytes('RGB', (rgb.width(), rgb.height()), bytes(rgb.constBits()), 'raw', 'RGB', rgb.bytesPerLine())


def jpeg_bytes(image):
    buffer = io.BytesIO()
    image.save(buffer, 'JPEG', quality=86)
    return buffer.getvalue()


def frame_sheet(images, size=(352, 198), label='FRAME'):
    width, height = size
    cell_width, cell_height = width + 8, height + 30
    sheet = Image.new('RGB', (3 * cell_width, ((len(images) + 2) // 3) * cell_height), '#151620')
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=18)
    for index, image in enumerate(images):
        x, y = (index % 3) * cell_width + 4, (index // 3) * cell_height + 4
        sheet.paste(image, (x + (width - image.width) // 2, y + (height - image.height) // 2))
        draw.text((x + 6, y + height + 2), f'{label} {index + 1}', fill='white', font=font)
    return jpeg_bytes(sheet)


def crop_region(image, notes):
    bounds = [notes.get(field) for field in CROP_FIELDS]
    if any(type(value) is not int for value in bounds):
        return None, 'bottom_left'
    scale = 1000 if max(bounds) > 100 else 100
    left, top, right, bottom = (value / scale for value in bounds)
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1
            and 0.055 <= right - left <= 0.78 and 0.075 <= bottom - top <= 0.94):
        return None, 'bottom_left'
    center_x, center_y = (left + right) / 2, (top + bottom) / 2
    height = round(min(image.height(), max((bottom - top) * image.height() * 1.22,
                                           (right - left) * image.width() * 1.6)))
    width = min(image.width(), round(height * 0.72))
    x = max(0, min(image.width() - width, round(image.width() * center_x - width / 2)))
    y = max(0, min(image.height() - height, round(image.height() * center_y - height / 2)))
    vertical = 'top' if top >= 0.41 else 'bottom'
    side = 'right' if center_x < 0.45 else 'left'
    return image.copy(x, y, width, height), f'{vertical}_{side}'


def portrait_choices(image, notes):
    possible = []
    width, height = image.width(), image.height()
    crop_width = min(width, round(height * 0.55 * 0.72))
    crop_height = min(height, round(height * 0.55))
    for x, y, text_position in (
        (0.04, 0.40, 'top_right'), (0.96, 0.40, 'top_left'),
        (0.04, 0.01, 'bottom_right'), (0.96, 0.01, 'bottom_left'),
        (0.50, 0.26, 'bottom_left'),
    ):
        left = max(0, min(width - crop_width, round(width * x - crop_width * x)))
        top = min(height - crop_height, round(height * y))
        possible.append((image.copy(left, top, crop_width, crop_height), text_position))
    suggested, position = crop_region(image, notes)
    if suggested is not None:
        possible.append((suggested, position))
    return possible


def generated_options(frames, ranked, notes, clip, existing_portrait=None):
    index = notes.get('frame', 0)
    main = index - 1 if type(index) is int and 1 <= index <= len(frames) else ranked[0]
    other = next((item for item in ranked if item != main), main)
    when, image = frames[main]
    other_when, other_image = frames[other]
    person_index = notes.get('portrait_frame')
    portrait, position = None, 'bottom_left'
    if 'portrait_image' in notes:
        portrait, position = notes['portrait_image'], notes.get('text_position', position)
    elif type(person_index) is int and 1 <= person_index <= len(frames):
        portrait, position = crop_region(frames[person_index - 1][1], notes)
    if existing_portrait is not None:
        portrait = existing_portrait
    default = ' '.join(clip['title'].split())[:42]
    if not default or default == '歌名待确认':
        default = '直播歌回' if clip['category'] == 'song' else '直播片段'
    titles = notes.get('titles', [])
    titles = (list(dict.fromkeys(' '.join(title.split())[:28] for title in titles
                                 if isinstance(title, str) and title.strip()))
              if isinstance(titles, list) else [])
    titles = (titles + [default] * 3)[:3]
    accent = 'music' if clip['category'] == 'song' else 'moment'
    return [
        CoverOption('游戏＋人物' if portrait is not None else '白字黑边', when, image, titles[0],
                    'clean', 'bottom_left', 108, portrait, 'split' if portrait is not None else 'overlay'),
        CoverOption('反应大字', when, image, titles[1], accent, position, 104),
        CoverOption('简洁版', other_when, other_image, titles[2], 'music' if accent == 'music' else 'clean',
                    'bottom_left', 80),
    ]


def cover_dialogue(job, clip):
    if job is None:
        return ''
    lines = []
    first = max(0, int(clip['start']) // WINDOW - 1)
    last = int(clip['end']) // WINDOW + 1
    for index in range(first, last + 1):
        evidence = read_json(job / f'audio-{index:03d}.json')
        if isinstance(evidence, dict):
            lines.extend(text for start, end, text in evidence.get('lines', [])
                         if start < clip['end'] and end > clip['start'])
    if len(lines) > 18:
        lines = [lines[i * (len(lines) - 1) // 17] for i in range(18)]
    return '\n'.join(line[:180] for line in lines)


def cover_notes(images, frames, clip, job, check, status, find_portrait=True):
    for name, size, _ in (WEIGHTS, PROJECTOR):
        model_file = MODELS / 'vision' / name
        if not model_file.is_file() or model_file.stat().st_size != size:
            return {}
    if not any((TOOLS / f'llama-{RELEASE}').rglob('llama-server.exe')):
        return {}
    lock = QLockFile(str(DATA / 'analysis.lock'))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        return {}
    try:
        with LocalAnalyzer(check, lambda text, _: status(text), True) as model:
            dialogue = cover_dialogue(job, clip)
            result = model.ask(f'''为直播切片配封面。frame 选最能看懂动作或事件的画面，portrait_frame 单独选主播表情最清楚的一帧。编号对应图上的 FRAME，两帧可以相同。x1、y1、x2、y2 是在 portrait_frame 单帧内部圈出主播面部和头部的矩形角点坐标，统一用 0–1000，左上角为 (0,0)，右下角为 (1000,1000)。留意画面四角的主播小窗和叠在游戏画面上的虚拟角色。没有看到主播时，portrait_frame 和四个坐标都填 0。
给最多三个简体中文标题，短一点，尽量 6 到 14 字。优先用自然的口语问句，把动作里的反差点出来。标题依据原话；没有原话时根据提供的片段标题组织，别编造事件、人名或输赢。不要套用样板话或夸张效果词。
片段标题：{clip["title"]}
片段类型：{clip["category"]}
原话：{dialogue or '无已缓存的转写'}''', DESIGN_SCHEMA, frame_sheet(images))
            if not isinstance(result, dict):
                return {}
            if not find_portrait:
                return {**result, 'portrait_image': None}
            person = result.get('portrait_frame')
            main = result.get('frame')
            if type(main) is not int or not 1 <= main <= len(frames):
                main = len(frames) // 2 + 1
            selected = person if type(person) is int and 1 <= person <= len(frames) else main
            choices = portrait_choices(frames[selected - 1][1], result)
            portraits = [small_frame(image, 224, 310) for image, _ in choices]
            status('正在核对主播近景…')
            try:
                region = model.ask('从放大的编号图中选一张真正显示主播完整面部的近景，'
                                   '真人、虚拟主播都可以，选中能看到眼睛和表情的那张。'
                                   '忽略游戏主视角、武器、HUD、只有头顶或半张脸的图。'
                                   'choice 填图片编号。没有一张符合就填 0。',
                                   PORTRAIT_SCHEMA, frame_sheet(portraits, (224, 310), 'CROP'))
            except InterruptedError:
                raise
            except (OSError, RuntimeError) as error:
                logging.warning('Could not locate an automatic portrait: %s', error)
                return {**result, 'portrait_image': None}
            choice = region.get('choice') if isinstance(region, dict) else None
            if type(choice) is int and 1 <= choice <= len(choices):
                image, position = choices[choice - 1]
                return {**result, 'portrait_image': image, 'text_position': position}
        return {**result, 'portrait_image': None}
    except InterruptedError:
        raise
    except (OSError, RuntimeError) as error:
        logging.warning('Falling back to a local cover layout: %s', error)
        return {}
    finally:
        lock.unlock()


def draw_image_fill(painter, image, destination):
    scale = max(destination.width() / image.width(), destination.height() / image.height())
    width, height = destination.width() / scale, destination.height() / scale
    source = QRectF((image.width() - width) / 2, (image.height() - height) / 2, width, height)
    painter.drawImage(destination, image, source)


def register_chinese_font():
    """Load the local YaHei faces when Qt cannot discover Chinese glyphs on Windows."""
    family = 'Microsoft YaHei UI'
    if os.name == 'nt' and not QFontMetricsF(QFont(family)).inFont('剪'):
        folder = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
        for name in ('msyh.ttc', 'msyhbd.ttc'):
            path = folder / name
            if path.is_file():
                QFontDatabase.addApplicationFont(str(path))
    return family


def headline_lines(title, metrics, limit):
    title = title.strip()
    if len(title) < 2 or metrics.horizontalAdvance(title) <= limit:
        return [title]
    pairs = [(title[:i].rstrip(), title[i:].lstrip()) for i in range(1, len(title))]
    valid = [(first, last) for first, last in pairs
             if first[-1] not in OPENING_PUNCTUATION and last[0] not in CLOSING_PUNCTUATION]
    return min(valid or pairs, key=lambda pair: abs(metrics.horizontalAdvance(pair[0]) -
                                                   metrics.horizontalAdvance(pair[1])))


def render_cover(background, title, portrait=None, font=None, *, style='clean', position='top_left', scale=100,
                 layout='overlay'):
    _, ink, tone = STYLES[style]
    on_right = position.endswith('right')
    at_bottom = position.startswith('bottom')
    result = QImage(COVER_SIZE, QImage.Format.Format_RGB32)
    result.fill(QColor('#12131a'))
    with QPainter(result) as painter:
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        if layout == 'split' and portrait is not None:
            game = QRectF(472 if on_right else 0, 0, 808, 720)
            subject = QRectF(0 if on_right else 808, 0, 472, 720)
            draw_image_fill(painter, background, game)
            painter.fillRect(subject, QColor(tone))
            if portrait.hasAlphaChannel():
                fitted = portrait.size().scaled(subject.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
                box = QRectF(subject.center().x() - fitted.width() / 2, subject.bottom() - fitted.height(),
                             fitted.width(), fitted.height())
                painter.drawImage(box, portrait)
            else:
                draw_image_fill(painter, portrait, subject)
            seam = subject.right() if on_right else subject.left()
            edge = QLinearGradient(seam - 17, 0, seam + 17, 0)
            edge.setColorAt(0, QColor(13, 10, 20, 0))
            edge.setColorAt(0.5, QColor(13, 10, 20, 180))
            edge.setColorAt(1, QColor(13, 10, 20, 0))
            painter.fillRect(QRectF(seam - 17, 0, 34, 720), edge)
        else:
            draw_image_fill(painter, background, QRectF(result.rect()))
        if portrait is not None and layout == 'overlay':
            # Fit the entire user selection into its card.
            region = QRectF(46 if on_right else 794, 50, 440, 620)
            fitted = portrait.size().scaled(region.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
            box = QRectF(region.center().x() - fitted.width() / 2, region.center().y() - fitted.height() / 2,
                         fitted.width(), fitted.height())
            if not portrait.hasAlphaChannel():
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(12, 9, 18, 160))
                painter.drawRoundedRect(box.adjusted(-9, -5, 10, 15), 18, 18)
            painter.drawImage(box, portrait)
        if title:
            # Shade only the title side, keeping the subject on the opposite side visible.
            x = 1280 if on_right else 0
            y = 720 if at_bottom else 0
            shade = QLinearGradient(x, y, x + (-780 if on_right else 780), y + (-310 if at_bottom else 310))
            dark = QColor(tone)
            dark.setAlpha(175)
            shade.setColorAt(0, dark)
            dark.setAlpha(0)
            shade.setColorAt(1, dark)
            width = 754 if portrait is not None else 1280
            painter.fillRect(QRectF(1280 - width if on_right else 0, 0, width, 720), shade)
            font = QFont(font) if font is not None else QApplication.font()
            font.setBold(True)
            limit = 640 if portrait is not None else 1000
            explicit = [line.strip() for line in title.splitlines() if line.strip()][:2]
            for size in range(scale, 19, -2):
                font.setPixelSize(size)
                metrics = QFontMetricsF(font)
                lines = explicit if len(explicit) > 1 else headline_lines(title, metrics, limit)
                if all(metrics.horizontalAdvance(line) <= limit for line in lines):
                    break
            path = QPainterPath()
            top = (676 - metrics.height() - (len(lines) - 1) * size * 1.13) if at_bottom else 42
            for index, line in enumerate(lines):
                line = metrics.elidedText(line, Qt.TextElideMode.ElideRight, limit)
                x = 1224 - metrics.horizontalAdvance(line) if on_right else 56
                path.addText(QPointF(x, top + metrics.ascent() + index * size * 1.13), font, line)
            stroke = QPen(QColor('#0a090c'), max(4, size * 0.105))
            stroke.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.strokePath(path, stroke)
            painter.fillPath(path, QColor(ink))
    return result


def cover_record_path(job, key):
    digest = hashlib.sha256(key.encode('utf-8')).hexdigest()[:20]
    return job.parent.parent / 'drafts' / f'{job.name}-covers' / f'{digest}.json'


def encode_image(image):
    buffer = QBuffer()
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(buffer, 'PNG'):
        raise OSError('无法生成封面图像。')
    return base64.b64encode(bytes(buffer.data())).decode('ascii')


def image_bytes(record, field):
    try:
        return base64.b64decode(record.get(field, ''), validate=True)
    except (ValueError, TypeError):
        return b''


class CoverPreview(QLabel):
    def __init__(self, text, name):
        super().__init__(text, objectName='videoPlaceholder')
        self.image = None
        self.setAccessibleName(name)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

    def set_image(self, image):
        self.image = image
        self.fit_image()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_image()

    def fit_image(self):
        if self.image is not None and self.width() and self.height():
            self.setPixmap(QPixmap.fromImage(self.image).scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                              Qt.TransformationMode.SmoothTransformation))


class FrameCrop(QWidget):
    changed = Signal(bool)

    def __init__(self, frame):
        super().__init__()
        self.frame = frame
        self.origin = None
        self.selection = QRubberBand(QRubberBand.Shape.Rectangle, self)
        self.setMinimumSize(470, 270)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def image_rect(self):
        size = self.frame.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRect(QPoint((self.width() - size.width()) // 2, (self.height() - size.height()) // 2), size)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor('#101219'))
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(self.image_rect(), self.frame)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.selection.hide()
        self.changed.emit(False)

    def mousePressEvent(self, event):
        position = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton and self.image_rect().contains(position):
            self.origin = position
            self.selection.setGeometry(QRect(position, position))
            self.selection.show()
            self.changed.emit(False)

    def mouseMoveEvent(self, event):
        if self.origin is not None:
            box = QRect(self.origin, event.position().toPoint()).normalized().intersected(self.image_rect())
            self.selection.setGeometry(box)
            self.changed.emit(box.width() >= 12 and box.height() >= 12)

    def mouseReleaseEvent(self, event):
        if self.origin is not None and event.button() == Qt.MouseButton.LeftButton:
            self.mouseMoveEvent(event)
            self.origin = None
            box = self.selection.geometry()
            self.changed.emit(box.width() >= 12 and box.height() >= 12)

    def crop(self):
        box, image = self.selection.geometry(), self.image_rect()
        x_scale = self.frame.width() / image.width()
        y_scale = self.frame.height() / image.height()
        return self.frame.copy(round((box.x() - image.x()) * x_scale), round((box.y() - image.y()) * y_scale),
                               round(box.width() * x_scale), round(box.height() * y_scale))


class CoverWorker(QThread):
    succeeded = Signal(object)
    failed = Signal(str)
    status = Signal(str)

    def __init__(self, action, parent):
        super().__init__(parent)
        self.action = action

    def check(self):
        if self.isInterruptionRequested():
            raise InterruptedError()

    def run(self):
        try:
            result = self.action(self.check, self.status.emit)
            self.check()
            self.succeeded.emit(result)
        except InterruptedError:
            return
        except Exception as error:
            logging.exception('Cover action failed')
            self.failed.emit(str(error))


class CoverDialog(QDialog):
    def __init__(self, source, clip, parent, *, job=None, key=None, current_time=None):
        super().__init__(parent)
        self.setWindowTitle('制作封面')
        self.setObjectName('main')
        self.source = Path(source)
        self.clip = clip
        self.job = job
        self.record_path = cover_record_path(job, key) if job is not None and key is not None else None
        self.saved = read_json(self.record_path) if self.record_path else None
        self.saved = self.saved if isinstance(self.saved, dict) else {}
        self.start_ms = round(clip['start'] * 1000)
        self.end_ms = max(self.start_ms, round(clip['end'] * 1000) - 1)
        saved_time = self.saved.get('time', current_time)
        self.preferred_time = saved_time if type(saved_time) is int and self.start_ms <= saved_time <= self.end_ms else None
        self.background = None
        attached = QImage.fromData(image_bytes(self.saved, 'portrait'))
        self.portrait = attached if not attached.isNull() else None
        art = QImage.fromData(image_bytes(self.saved, 'artwork'))
        self.artwork = art if not art.isNull() else None
        self.cover = None
        self.worker = None
        self.cloud_network = QNetworkAccessManager(self)
        self.cloud_reply = None
        self.codex_task = latest_task(self.record_path)
        self.codex_revision = None
        self.codex_preview_on_return = False
        self.codex_timer = QTimer(self)
        self.codex_timer.setInterval(650)
        self.codex_timer.timeout.connect(self.check_codex_result)
        self.closing = False
        self.pending_frame = None
        self.frame_when = (self.preferred_time if self.preferred_time is not None else self.start_ms) / 1000
        self.frame_loading = False
        self.source_frames = []
        self.scrub_timer = QTimer(self)
        self.scrub_timer.setSingleShot(True)
        self.scrub_timer.timeout.connect(self.load_scrubbed_frame)
        self.frame_buttons = QButtonGroup(self)
        self.setMinimumSize(790, 510)
        self.resize(1040, 680)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(10)
        columns = QHBoxLayout()
        columns.setSpacing(12)
        columns.addWidget(self.build_source_panel(), 1)
        columns.addWidget(self.build_design_panel(), 0)
        outer.addLayout(columns, 1)
        footer = QHBoxLayout()
        self.message = QLabel('正在读取选中片段。', objectName='muted')
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        footer.addWidget(self.message, 1)
        self.save_button = QPushButton('另存 PNG')
        self.save_button.clicked.connect(self.save_cover)
        footer.addWidget(self.save_button)
        self.auto_button = QPushButton('改用自动封面')
        self.auto_button.setVisible(bool(self.saved.get('use_in_batch')))
        self.auto_button.clicked.connect(self.use_automatic_cover)
        footer.addWidget(self.auto_button)
        self.apply_button = QPushButton('用于成片', objectName='primary')
        self.apply_button.setToolTip('保存此封面和编辑设置，下次导出该片段时使用。')
        self.apply_button.setVisible(self.record_path is not None)
        self.apply_button.clicked.connect(self.apply_cover)
        footer.addWidget(self.apply_button)
        outer.addLayout(footer)
        self.title.textChanged.connect(self.refresh)
        self.layout_box.currentIndexChanged.connect(self.refresh)
        self.style_box.currentIndexChanged.connect(self.refresh)
        self.position_box.currentIndexChanged.connect(self.refresh)
        self.size_slider.valueChanged.connect(self.refresh)
        self.refresh()
        self.start_worker(self.get_frames, self.show_frames)
        if self.codex_task is not None:
            self.codex_timer.start()

    def build_source_panel(self):
        panel = QFrame(objectName='panel')
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(7)
        header = QHBoxLayout()
        header.addWidget(QLabel('封面预览', objectName='section'))
        header.addStretch()
        self.gallery = QComboBox()
        self.gallery.setAccessibleName('显示原片画面或封面方案')
        self.gallery.addItem('原片画面')
        self.gallery.addItem('封面方案')
        self.gallery.setEnabled(False)
        header.addWidget(self.gallery)
        self.generate_cover_button = QPushButton('一键生成封面', objectName='primary')
        self.generate_cover_button.setEnabled(False)
        self.generate_cover_button.clicked.connect(self.generate_covers)
        header.addWidget(self.generate_cover_button)
        self.illustrate_button = QPushButton('AI 插画封面')
        self.illustrate_button.setToolTip('交给当前 Codex 项目、用 OpenAI API 重绘，或导入现成插画。')
        self.illustrate_button.clicked.connect(self.open_illustration)
        header.addWidget(self.illustrate_button)
        layout.addLayout(header)
        self.preview = CoverPreview('正在抽取片段画面…', '封面预览')
        self.preview.setMinimumHeight(155)
        layout.addWidget(self.preview, 1)
        frame_controls = QHBoxLayout()
        self.previous_frame = QPushButton('−0.5 秒')
        self.next_frame = QPushButton('+0.5 秒')
        frame_controls.addWidget(self.previous_frame)
        self.frame_slider = QSlider(Qt.Orientation.Horizontal)
        self.frame_slider.setRange(self.start_ms, self.end_ms)
        self.frame_slider.setValue(self.preferred_time if self.preferred_time is not None else
                                   (self.start_ms + self.end_ms) // 2)
        self.frame_slider.setSingleStep(100)
        self.frame_slider.setPageStep(500)
        self.frame_slider.setAccessibleName('封面取帧时间')
        self.frame_slider.valueChanged.connect(self.frame_position_changed)
        self.previous_frame.clicked.connect(lambda: self.frame_slider.setValue(self.frame_slider.value() - 500))
        self.next_frame.clicked.connect(lambda: self.frame_slider.setValue(self.frame_slider.value() + 500))
        frame_controls.addWidget(self.frame_slider, 1)
        frame_controls.addWidget(self.next_frame)
        self.frame_time = QLabel('', objectName='muted')
        frame_controls.addWidget(self.frame_time)
        layout.addLayout(frame_controls)

        self.galleries = QStackedWidget()
        self.galleries.setFixedHeight(92)
        source_strip, self.frames = self.build_gallery()
        design_strip, self.options = self.build_gallery()
        self.galleries.addWidget(source_strip)
        self.galleries.addWidget(design_strip)
        self.gallery.currentIndexChanged.connect(self.galleries.setCurrentIndex)
        layout.addWidget(self.galleries)
        return panel

    def build_gallery(self):
        strip = QScrollArea()
        strip.setFrameShape(QFrame.Shape.NoFrame)
        strip.setWidgetResizable(True)
        strip.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        strip.setStyleSheet('QScrollArea{background:#1a1d28;} QWidget#coverFrames{background:#1a1d28;}'
                            'QScrollBar:horizontal{height:7px;background:#242637;}'
                            'QScrollBar::handle:horizontal{background:#62557c;min-width:24px;border-radius:3px;}'
                            'QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal{width:0px;}')
        frames = QWidget(objectName='coverFrames')
        layout = QHBoxLayout(frames)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        layout.setSpacing(5)
        strip.setWidget(frames)
        return strip, layout

    def build_design_panel(self):
        side = QFrame(objectName='panel')
        side.setMinimumWidth(230)
        side.setMaximumWidth(300)
        layout = QVBoxLayout(side)
        layout.setContentsMargins(11, 10, 11, 10)
        layout.setSpacing(6)
        title_row = QHBoxLayout()
        title_row.addWidget(QLabel('封面标题', objectName='section'))
        title_row.addStretch()
        self.generate = QPushButton('拟标题')
        self.generate.clicked.connect(self.generate_titles)
        title_row.addWidget(self.generate)
        layout.addLayout(title_row)
        default_title = ' '.join(self.clip['title'].split())
        if default_title == '歌名待确认' and self.clip['category'] == 'song':
            default_title = '直播歌回'
        self.title = QPlainTextEdit(self.saved.get('title', default_title), objectName='coverTitle')
        self.title.setToolTip('可手动换行，封面最多显示两行。')
        self.title.setFixedHeight(64)
        self.title.setAccessibleName('封面标题')
        self.title.setStyleSheet('QPlainTextEdit{background:#252838;color:#f2edf9;border:1px solid #3c4057;'
                                 'border-radius:7px;padding:5px;}')
        layout.addWidget(self.title)
        self.suggestions = QComboBox()
        self.suggestions.hide()
        self.suggestions.activated.connect(self.choose_title)
        layout.addWidget(self.suggestions)

        controls = QFormLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setVerticalSpacing(4)
        self.layout_box = QComboBox()
        for key, caption in LAYOUTS.items():
            self.layout_box.addItem(caption, key)
        self.layout_box.setCurrentIndex(max(0, self.layout_box.findData(self.saved.get('layout', 'overlay'))))
        controls.addRow('构图', self.layout_box)
        self.style_box = QComboBox()
        for key, (caption, _, _) in STYLES.items():
            self.style_box.addItem(caption, key)
        style = self.saved.get('style', {'game': 'moment', 'song': 'music'}.get(self.clip['category'], 'clean'))
        self.style_box.setCurrentIndex(max(0, self.style_box.findData(style)))
        controls.addRow('配色', self.style_box)
        self.position_box = QComboBox()
        for key, caption in POSITIONS.items():
            self.position_box.addItem(caption, key)
        self.position_box.setCurrentIndex(max(0, self.position_box.findData(self.saved.get('position', 'bottom_left'))))
        controls.addRow('位置', self.position_box)
        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setRange(55, 120)
        self.size_slider.setValue(int(self.saved.get('scale', 100)))
        controls.addRow('字号', self.size_slider)
        layout.addLayout(controls)

        tools = QHBoxLayout()
        self.crop_button = QPushButton('框选主体')
        self.crop_button.clicked.connect(self.crop_portrait)
        tools.addWidget(self.crop_button)
        self.import_button = QPushButton('导入图')
        self.import_button.clicked.connect(self.import_portrait)
        tools.addWidget(self.import_button)
        self.remove_button = QPushButton('移除')
        self.remove_button.clicked.connect(self.remove_portrait)
        tools.addWidget(self.remove_button)
        layout.addLayout(tools)
        layout.addStretch()
        layout.addWidget(QLabel('缩略图', objectName='muted'))
        self.thumbnail = CoverPreview('', '手机列表缩略图预览')
        self.thumbnail.setFixedSize(160, 90)
        self.thumbnail.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.thumbnail, 0, Qt.AlignmentFlag.AlignLeft)
        return side

    def start_worker(self, action, completed):
        self.worker = CoverWorker(action, self)
        self.worker.succeeded.connect(completed)
        self.worker.status.connect(self.message.setText)
        self.worker.failed.connect(self.show_error)
        self.worker.finished.connect(self.worker_finished)
        self.generate.setEnabled(False)
        self.generate_cover_button.setEnabled(False)
        self.illustrate_button.setEnabled(False)
        self.worker.start()

    def worker_finished(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        if self.frame_loading:
            self.frame_loading = False
            if self.pending_frame is None and self.frame_when is not None:
                with QSignalBlocker(self.frame_slider):
                    self.frame_slider.setValue(round(self.frame_when * 1000))
                self.frame_time.setText(self.frame_label(self.frame_when))
            self.refresh()
        if self.closing:
            super().reject()
        else:
            self.generate.setEnabled(self.background is not None)
            self.update_generation_buttons()
            if self.pending_frame is not None:
                self.load_scrubbed_frame()

    def show_error(self, error):
        self.message.setText(f'操作失败。{error[:260]}')

    def reject(self):
        self.codex_timer.stop()
        self.cancel_illustration()
        self.scrub_timer.stop()
        self.pending_frame = None
        if self.worker is not None:
            self.closing = True
            self.worker.requestInterruption()
            self.message.setText('正在关闭…')
            return
        super().reject()

    def get_frames(self, check, status):
        start, end = self.clip['start'], self.clip['end']
        parts = ranges_for(self.clip)
        moments = sample_parts(parts, (0.06, 0.2, 0.36, 0.52, 0.68, 0.84, 0.95))
        if self.clip.get('visual_peak') is not None:
            peak = self.clip['visual_peak']
            moments.extend(t for t in (peak, peak+1.5) if any(a <= t*1000 < b for a,b in parts))
        if self.preferred_time is not None:
            moments.append(self.preferred_time / 1000)
        frames = video_frames(self.source, sorted(set(moments)), check, (1920, 1080), lead_in=0)
        frames = [(when, ImageQt(frame).copy()) for when, frame in frames if start - 0.01 <= when <= end]
        if not frames:
            raise ValueError('这段回放里没有读到可用于封面的画面。')
        return frames

    def show_frames(self, frames):
        self.source_frames = frames
        for index, (when, frame) in enumerate(frames):
            button = self.gallery_button(timestamp(when), frame)
            button.setAccessibleName(f'封面候选画面 {timestamp(when)}')
            button.clicked.connect(lambda checked=False, time=when, picked=frame: self.select_frame(time, picked))
            self.frame_buttons.addButton(button, index)
            self.frames.addWidget(button)
        preferred = self.preferred_time / 1000 if self.preferred_time is not None else None
        default = (min(range(len(frames)), key=lambda index: abs(frames[index][0] - preferred))
                   if preferred is not None else len(frames) // 2)
        self.frame_buttons.button(default).setChecked(True)
        self.select_frame(*frames[default], keep_artwork=True)
        if self.codex_task is not None:
            self.message.setText('上次的 Codex 任务已恢复，可在「AI 插画封面」里复制指令。')
        else:
            self.message.setText('已恢复上次保存的设置。' if self.saved else '拖时间轴或用下方候选图选帧。')

    @staticmethod
    def gallery_button(text, image):
        button = QToolButton(checkable=True)
        button.setText(text)
        button.setIcon(QIcon(QPixmap.fromImage(image)))
        button.setIconSize(QSize(96, 54))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        button.setStyleSheet('QToolButton{color:#f2edf9;background:#252838;border:1px solid #3c4057;'
                             'border-radius:6px;padding:4px;} QToolButton:checked{border:2px solid #bd9cfa;}')
        return button

    def generate_covers(self):
        if self.worker is not None or self.cloud_reply is not None or self.background is None or self.pending_frame is not None:
            return
        frames = sorted(dict(self.source_frames + [(self.frame_when, self.background)]).items())
        if len(frames) > 6:
            samples = {i * (len(frames) - 1) // 4 for i in range(5)}
            samples.add(next(i for i, (when, _) in enumerate(frames) if when == self.frame_when))
            frames = [frames[i] for i in sorted(samples)]
        portrait = self.portrait

        def generate(check, status):
            status('正在根据原片设计封面…')
            images = [small_frame(image) for _, image in frames]
            ranked = sorted(range(len(images)), key=lambda index: frame_quality(images[index]), reverse=True)
            notes = cover_notes(images, frames, self.clip, self.job, check, status, portrait is None)
            check()
            return generated_options(frames, ranked, notes, self.clip, portrait)

        self.start_worker(generate, self.show_cover_options)

    def show_cover_options(self, options, message='已生成三款封面。点选方案后可继续调整。'):
        if self.closing:
            return
        while self.options.count():
            item = self.options.takeAt(0)
            item.widget().deleteLater()
        before = CoverOption('生成前', self.frame_when, self.background, portrait=self.portrait,
                             artwork=self.artwork, **self.design())
        group = QButtonGroup(self)
        for option in [before, *options]:
            button = self.gallery_button(option.label, option.render())
            group.addButton(button)
            self.options.addWidget(button)
            button.clicked.connect(lambda _, selected=option: self.select_cover_option(selected))
        if hasattr(self, 'option_buttons'):
            self.option_buttons.deleteLater()
        self.option_buttons = group
        self.gallery.setEnabled(True)
        self.gallery.setCurrentIndex(1)
        self.message.setText(message)

    def select_cover_option(self, option):
        with (QSignalBlocker(self.title), QSignalBlocker(self.style_box), QSignalBlocker(self.position_box),
              QSignalBlocker(self.layout_box), QSignalBlocker(self.size_slider)):
            self.title.setPlainText(option.title)
            self.style_box.setCurrentIndex(self.style_box.findData(option.style))
            self.position_box.setCurrentIndex(self.position_box.findData(option.position))
            self.layout_box.setCurrentIndex(self.layout_box.findData(option.layout))
            self.size_slider.setValue(option.scale)
        self.portrait = option.portrait
        self.artwork = option.artwork
        self.select_frame(option.when, option.background, keep_artwork=True)
        self.message.setText('已恢复生成前的编辑。' if option.label == '生成前' else f'正在编辑「{option.label}」方案。')

    def select_frame(self, when, frame, *, keep_artwork=False):
        self.scrub_timer.stop()
        self.pending_frame = None
        self.background = frame
        if not keep_artwork:
            self.artwork = None
        self.frame_when = when
        with QSignalBlocker(self.frame_slider):
            self.frame_slider.setValue(round(when * 1000))
        self.frame_time.setText(self.frame_label(when))
        self.refresh()

    def open_illustration(self):
        if self.cloud_reply is not None:
            self.cancel_illustration()
            self.message.setText('已停止等待云端出图。')
            return
        if self.worker is not None or self.background is None or self.pending_frame is not None:
            return
        scene = self.clip.get('summary', '').strip()
        if scene.startswith('中文简介暂缺'):
            scene = ''
        previous = self.codex_task.instruction() if self.codex_task is not None else ''
        dialog = IllustrationDialog(self, scene or self.clip['title'], self.background, self.portrait,
                                    previous_instruction=previous, category=self.clip['category'],
                                    frames=self.source_frames, peak=self.clip.get('visual_peak'), frame_time=self.frame_when)
        accepted = dialog.exec()
        if accepted:
            if dialog.imported is not None:
                self.show_illustration(dialog.imported, '导入底图')
            elif dialog.channel.currentData() == 'codex':
                self.queue_codex_illustration(dialog.scene.toPlainText(), dialog.quality.currentData(), dialog.reference,
                                              dialog.frame, dialog.reaction)
            else:
                try:
                    request, body = illustration_request(dialog.key.text().strip(), dialog.scene.toPlainText(),
                                                         dialog.quality.currentData(), dialog.frame,
                                                         self.portrait, dialog.reference, category=self.clip['category'],
                                                         reaction=dialog.reaction)
                    self.cloud_reply = self.cloud_network.post(request, body)
                    self.cloud_reply.finished.connect(self.illustration_finished)
                    self.message.setText('OpenAI 正在重绘插画，请稍候…')
                    self.refresh()
                except (ValueError, UnicodeError) as error:
                    self.show_error(str(error))
        dialog.deleteLater()

    def queue_codex_illustration(self, scene, quality, reference, frame, reaction):
        try:
            self.codex_task = prepare_task(self.record_path, scene, self.design()['title'], quality,
                                           frame, self.portrait, reference, category=self.clip['category'], reaction=reaction)
        except OSError as error:
            self.show_error(str(error))
            return
        QApplication.clipboard().setText(self.codex_task.instruction())
        self.codex_preview_on_return = True
        self.codex_timer.start()
        self.message.setText('已保存到当前项目并复制指令。贴到 Codex 对话后，出图会自动导入。')

    def check_codex_result(self):
        if (self.codex_task is None or self.background is None or self.worker is not None or
                self.cloud_reply is not None or self.closing or QApplication.activeModalWidget() not in (self, None)):
            return
        for task in result_tasks(self.codex_task):
            revision = task.revision()
            if revision is None:
                continue
            result_version = (task, revision)
            if result_version == self.codex_revision:
                return
            image = task.image()
            if image is None:
                continue
            self.codex_revision = result_version
            current = task == self.codex_task
            self.show_illustration(image, 'Codex 插画' if current else '上次 Codex 插画',
                                   preview=current and self.codex_preview_on_return)
            if current:
                self.codex_preview_on_return = False
            return

    def cancel_illustration(self):
        if self.cloud_reply is not None:
            reply, self.cloud_reply = self.cloud_reply, None
            reply.abort()
            reply.deleteLater()
            self.refresh()

    def illustration_finished(self):
        reply = self.sender()
        if reply is not self.cloud_reply:
            return
        self.cloud_reply = None
        data = bytes(reply.readAll())
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) or 0
        reply.deleteLater()
        try:
            image = illustration_response(status, data)
        except ValueError as error:
            self.refresh()
            self.show_error(str(error))
            return
        self.show_illustration(image, 'AI 插画')

    def show_illustration(self, image, caption, *, preview=True):
        option = CoverOption(caption, self.frame_when, self.background, self.design()['title'],
                             'clean', 'top_left', 108, artwork=image)
        self.show_cover_options([option], f'{caption}已就绪。可在下方点选后继续编辑。')
        if preview:
            self.options.itemAt(1).widget().click()
            self.message.setText('插画底图已就绪。可继续改标题，满意后点「用于成片」。')

    def frame_label(self, seconds):
        millis = round(seconds * 1000)
        return f'{timestamp(millis / 1000)}.{millis % 1000:03d}'

    def frame_position_changed(self, position):
        self.frame_time.setText(self.frame_label(position / 1000))
        self.pending_frame = position
        self.scrub_timer.start(130)
        self.refresh()

    def load_scrubbed_frame(self):
        if self.worker is not None or self.pending_frame is None:
            return
        position, self.pending_frame = self.pending_frame, None
        self.frame_loading = True
        self.message.setText('正在读取封面帧…')
        self.save_button.setEnabled(False)
        self.apply_button.setEnabled(False)

        def read_frame(check, _):
            frames = video_frames(self.source, [position / 1000], check, (1920, 1080), lead_in=0)
            if not frames or frames[0][0] > self.clip['end']:
                frames = video_frames(self.source, [position / 1000], check, (1920, 1080))
            if not frames or not self.clip['start'] - 0.01 <= frames[0][0] <= self.clip['end']:
                raise ValueError('此处没有可用画面，请稍微往前选。')
            when, frame = frames[0]
            return when, ImageQt(frame).copy()

        def show_frame(result):
            if self.frame_slider.value() == position:
                self.frame_buttons.setExclusive(False)
                for button in self.frame_buttons.buttons():
                    button.setChecked(False)
                self.frame_buttons.setExclusive(True)
                self.select_frame(*result)
                self.message.clear()

        self.start_worker(read_frame, show_frame)

    def design(self):
        title = self.title.toPlainText().strip()
        lines = [line.strip() for line in title.splitlines() if line.strip()]
        # Keep the second line editable by folding leftover text into it.
        title = '\n'.join((lines[0], ' '.join(lines[1:]))) if len(lines) > 1 else title
        return {'title': title, 'style': self.style_box.currentData(), 'layout': self.layout_box.currentData(),
                'position': self.position_box.currentData(), 'scale': self.size_slider.value()}

    def refresh(self):
        background = self.artwork if self.artwork is not None else self.background
        has_frame = self.background is not None
        self.frame_slider.setEnabled(has_frame and self.cloud_reply is None)
        self.previous_frame.setEnabled(has_frame and self.cloud_reply is None)
        self.next_frame.setEnabled(has_frame and self.cloud_reply is None)
        self.crop_button.setEnabled(background is not None)
        self.import_button.setEnabled(background is not None)
        self.remove_button.setEnabled(self.portrait is not None)
        self.update_generation_buttons()
        save_ready = background is not None and self.pending_frame is None and not self.frame_loading and self.cloud_reply is None
        self.save_button.setEnabled(save_ready)
        self.apply_button.setEnabled(save_ready)
        if background is not None:
            design = self.design()
            title = design.pop('title')
            self.cover = render_cover(background, title, self.portrait, **design)
            self.preview.set_image(self.cover)
            self.thumbnail.set_image(self.cover)

    def update_generation_buttons(self):
        busy = self.cloud_reply is not None
        available = self.background is not None and self.worker is None and self.pending_frame is None
        self.generate_cover_button.setEnabled(available and not busy)
        self.generate.setEnabled(available and not busy)
        for button in self.frame_buttons.buttons():
            button.setEnabled(not busy)
        self.illustrate_button.setEnabled(available or busy)
        self.illustrate_button.setText('停止等待' if busy else 'AI 插画封面')

    def crop_portrait(self):
        dialog = QDialog(self, objectName='main', windowTitle='框选主播近景')
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel('在左边拖出选区，右边预览实际裁切。'))
        content = QHBoxLayout()
        view = FrameCrop(self.artwork if self.artwork is not None else self.background)
        content.addWidget(view, 1)
        crop_preview = CoverPreview('拖动选区', '近景裁切预览')
        crop_preview.setFixedSize(174, 205)
        crop_preview.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        content.addWidget(crop_preview)
        layout.addLayout(content, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        select = buttons.button(QDialogButtonBox.StandardButton.Ok)
        select.setText('使用选区')
        select.setEnabled(False)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        def show_selection(valid):
            select.setEnabled(valid)
            if valid:
                crop_preview.set_image(view.crop())
            else:
                crop_preview.image = None
                crop_preview.setText('拖动选区')

        view.changed.connect(show_selection)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(820, 528)
        if dialog.exec():
            self.portrait = view.crop()
            self.refresh()

    def import_portrait(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择近景图片', '', '图片 (*.png *.jpg *.jpeg *.webp *.bmp)')
        if path:
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            size = reader.size()
            if size.width() > 1920 or size.height() > 1920:
                reader.setScaledSize(size.scaled(QSize(1920, 1920), Qt.AspectRatioMode.KeepAspectRatio))
            picture = reader.read()
            if picture.isNull():
                self.show_error('无法读取这张图片。')
            else:
                self.portrait = picture
                self.refresh()

    def remove_portrait(self):
        self.portrait = None
        self.refresh()

    def generate_titles(self):
        self.message.setText('正在本机拟标题…')
        self.start_worker(self.get_titles, self.show_titles)

    def get_titles(self, check, status):
        lock = QLockFile(str(DATA / 'analysis.lock'))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            raise RuntimeError('本机模型正忙，片段分析完成或暂停后可重试。')
        try:
            with LocalAnalyzer(check, lambda text, _percent: status(text), False) as model:
                source = json.dumps({key: self.clip[key] for key in ('title', 'summary', 'category')}, ensure_ascii=False)
                result = model.ask('为这条直播精华拟最多三个简体中文封面标题，每条约 6 到 14 个字。'
                                   '写出具体冲突、反差或片段主题，允许轻松口语。只依据给定素材，不编造引语或结果。'
                                   f'素材：{source}', TITLE_SCHEMA)
        finally:
            lock.unlock()
        return list(dict.fromkeys(' '.join(name.split())[:42] for name in result['titles'] if name.strip()))

    def show_titles(self, titles):
        if not titles:
            self.message.setText('这次没有生成可用的候选标题。')
            return
        self.suggestions.clear()
        self.suggestions.addItem('选择一个候选标题')
        self.suggestions.addItems(titles)
        self.suggestions.show()
        self.message.setText('选用一个候选标题，或继续手动修改。')

    def choose_title(self, index):
        if index > 0:
            self.title.setPlainText(self.suggestions.itemText(index))

    def apply_cover(self):
        if self.record_path is None or self.cover is None:
            return
        try:
            record = {**self.design(), 'time': round(self.frame_when * 1000), 'image': encode_image(self.cover),
                      'use_in_batch': True}
            if self.portrait is not None:
                record['portrait'] = encode_image(self.portrait)
            if self.artwork is not None:
                record['artwork'] = encode_image(self.artwork)
            write_json(self.record_path, record)
            self.saved = record
            self.auto_button.show()
            self.message.setText('已保存。导出这条切片时会使用这张封面。')
        except OSError as error:
            self.show_error(str(error))

    def use_automatic_cover(self):
        try:
            record = {**self.saved, 'use_in_batch': False}
            write_json(self.record_path, record)
            self.saved = record
            self.auto_button.hide()
            self.message.setText('已改用自动封面。当前编辑设置可继续修改。')
        except OSError as error:
            self.show_error(str(error))

    def save_cover(self):
        name = f'回放封面_{timestamp(self.clip["start"]).replace(":", "-")}'
        file_dialog = QFileDialog(self, '保存封面', str(self.source.parent), 'PNG 图片 (*.png)')
        file_dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        file_dialog.setDefaultSuffix('png')
        file_dialog.selectFile(name)
        if file_dialog.exec():
            path = Path(file_dialog.selectedFiles()[0])
            if path.suffix.lower() != '.png':
                self.show_error('请使用 .png 文件扩展名。')
                return
            output = QSaveFile(str(path))
            if (output.open(QIODevice.OpenModeFlag.WriteOnly) and self.cover.save(output, 'PNG') and output.commit()):
                self.message.setText(f'已保存至 {path}')
            else:
                self.show_error('无法保存到所选位置。')
