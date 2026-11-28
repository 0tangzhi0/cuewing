import base64
import json
import os

from PySide6.QtCore import QBuffer, QIODevice, QSize, Qt, QUrl
from PySide6.QtGui import QImage, QImageReader, QPixmap
from PySide6.QtNetwork import QNetworkRequest
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout)


IMAGE_MODEL = 'gpt-image-2.6-flare'
IMAGE_EDIT_URL = 'https://api.openai.com/v1/images/edits'


def read_cover_art(path):
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid():
        reader.setScaledSize(size.scaled(QSize(1920, 1080), Qt.AspectRatioMode.KeepAspectRatio)
                             if size.width() > 1920 or size.height() > 1080 else size)
    return reader.read()


def image_data_uri(image):
    scaled = image.scaled(1280, 960, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    buffer = QBuffer()
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not scaled.save(buffer, 'JPEG', 88):
        raise ValueError('无法读取一张参考图。')
    return 'data:image/jpeg;base64,' + base64.b64encode(bytes(buffer.data())).decode('ascii')


COVER_SCENES = {
    'game': '左侧画参考帧里的游戏事件，右侧突出主播对事件的反应。',
    'chat': '用对话里的具体话题和主播的表情构图，按原片环境绘制闲聊场景。',
    'song': '以演唱时的主播神态和原片舞台气氛构图。'
}


def illustration_request(api_key, scene, quality, frame, portrait=None, reference=None, *, category='game', reaction=None):
    images = [{'image_url': image_data_uri(frame)}]
    sources = ['第 1 张图是原视频场景参考。']
    if reaction is not None:
        images.append({'image_url': image_data_uri(reaction)})
        sources.append('第 2 张图提供事件后的主播反应，参考其神态。')
    if portrait is not None:
        images.append({'image_url': image_data_uri(portrait)})
        sources.append(f'第 {len(images)} 张图是主播外观参考。保持发色、五官和服装辨识特征。')
    if reference is not None:
        images.append({'image_url': image_data_uri(reference)})
        sources.append(f'第 {len(images)} 张图只参考构图、光线和绘画语言，主体、游戏事件和文字以本次描述为准。')
    image_roles = '\n'.join(sources)
    prompt = f'''重新绘制一张 16:9 中文直播切片的无字封面底图，画出同一个完整场景，别拼接截图。
{COVER_SCENES.get(category, COVER_SCENES['chat'])}右侧安排主播的夸张表情近景，占画面约四成，人物边缘与场景光线自然融合。只在场景描述或素材能辨认主播时绘制对应人物，保持角色身份特征。
采用清晰的动漫插画边线和饱和、有对比的场景光。左上预留约四成画宽、三成画高的干净空间供后期加大字。全图不出现文字、字幕、水印、平台角标、聊天栏或游戏 HUD。
{image_roles}
需要表达的具体场景与画面要求
{scene.strip()[:1600]}'''
    payload = {'model': IMAGE_MODEL, 'images': images, 'prompt': prompt, 'size': '1536x864',
               'quality': quality, 'output_format': 'png', 'n': 1}
    request = QNetworkRequest(QUrl(IMAGE_EDIT_URL))
    request.setRawHeader(b'Authorization', b'Bearer ' + api_key.encode('ascii'))
    request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, 'application/json')
    request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                         QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
    request.setTransferTimeout(240_000)
    return request, json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def illustration_response(status, data):
    messages = {
        0: '连不上 OpenAI 或请求已超时，请检查网络后重试。',
        400: '图像请求无法处理，请检查参考图或修改场景描述。',
        401: 'API 密钥无效，请检查后重试。',
        403: '这个 API 项目暂无使用图像模型的权限。',
        429: 'API 额度不足或请求过于频繁，请检查 API 账户。',
    }
    if status != 200:
        raise ValueError(messages.get(status, f'OpenAI 图像服务暂时无法完成请求（HTTP {status}）。'))
    try:
        encoded = json.loads(data)['data'][0]['b64_json']
        image = QImage.fromData(base64.b64decode(encoded, validate=True))
    except (ValueError, TypeError, KeyError, IndexError):
        raise ValueError('图像接口没有返回可读取的图片。') from None
    if image.isNull():
        raise ValueError('图像接口没有返回可读取的图片。')
    return image


class IllustrationDialog(QDialog):
    def __init__(self, parent, scene, frame, portrait, *, previous_instruction='', category='game', frames=(), peak=None, frame_time=None):
        super().__init__(parent, objectName='main', windowTitle='AI 插画封面')
        self.reference = None
        self.imported = None
        self.resize(580, 445)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        materials = QHBoxLayout()
        self.frame, self.reaction = frame, None
        self.original_frame, self.frame_choices = frame, frames
        self.material_boxes = {}
        frame_label = self.add_material(materials, frame, '游戏事件' if category == 'game' else '话题场景')
        if category == 'game' and frames:
            reaction_label = self.add_material(materials, None, '主播反应')
            selectors = QHBoxLayout()
            moments = [time for time, image in frames]
            for role, caption, preview in [('frame', '事件帧', frame_label), ('reaction', '反应帧', reaction_label)]:
                box = QComboBox()
                box.addItem('当前选帧' if role == 'frame' else '无')
                for time in moments:
                    box.addItem(f'{int(time//3600):02d}:{int(time//60)%60:02d}:{time%60:05.2f}')
                self.material_boxes[box] = (role, preview)
                box.currentIndexChanged.connect(self.select_material)
                if peak is not None or role == 'reaction':
                    anchor = peak if peak is not None else frame_time
                    if anchor is None:
                        anchor = moments[len(moments)//2]
                    indices = range(len(frames))
                    target = anchor
                    if role == 'reaction':
                        later = [i for i, time in enumerate(moments) if time > anchor + 0.2]
                        indices = later or indices
                        target += 1.5
                    box.setCurrentIndex(1 + min(indices, key=lambda i: abs(moments[i]-target)))
                selectors.addWidget(QLabel(caption))
                selectors.addWidget(box)
            layout.addLayout(selectors)
        if portrait is not None:
            self.add_material(materials, portrait, '人物参考')
        self.reference_preview = self.add_material(materials, None, '风格参考（可选）')
        materials.addStretch()
        attach = QPushButton('选参考图')
        attach.clicked.connect(self.choose_reference)
        materials.addWidget(attach)
        layout.addLayout(materials)

        form = QFormLayout()
        self.channel = QComboBox()
        self.channel.addItem('Codex 项目', 'codex')
        self.channel.addItem('OpenAI API', 'api')
        self.channel.currentIndexChanged.connect(self.update_channel)
        form.addRow('生成渠道', self.channel)
        self.scene = QPlainTextEdit(scene)
        self.scene.setFixedHeight(85)
        self.scene.setStyleSheet('background:#252838;color:#f2edf9;border:1px solid #3c4057;padding:5px;')
        self.scene.setAccessibleName('插画场景描述')
        form.addRow('要画的场景', self.scene)
        self.key = QLineEdit(QApplication.instance().property('imageApiSessionKey') or os.environ.get('OPENAI_API_KEY', ''))
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText('在这里填入你的 API 密钥')
        self.key.setStyleSheet('background:#252838;color:#f2edf9;border:1px solid #3c4057;padding:6px;')
        self.key.setAccessibleName('OpenAI API 密钥')
        self.key_label = QLabel('API 密钥')
        form.addRow(self.key_label, self.key)
        self.quality = QComboBox()
        self.quality.addItem('标准', 'medium')
        self.quality.addItem('精细', 'high')
        form.addRow('出图质量', self.quality)
        layout.addLayout(form)

        self.message = QLabel('', objectName='muted')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        buttons = QHBoxLayout()
        load = QPushButton('导入现成插画')
        load.setToolTip('把在聊天里或其他工具生成的图片用作完整底图。')
        load.clicked.connect(self.import_artwork)
        buttons.addWidget(load)
        self.copy_previous = QPushButton('复制上次 Codex 指令')
        self.copy_previous.setVisible(bool(previous_instruction))
        self.copy_previous.clicked.connect(lambda: self.copy_instruction(previous_instruction))
        buttons.addWidget(self.copy_previous)
        buttons.addStretch()
        cancel = QPushButton('取消')
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.generate = QPushButton('', objectName='primary')
        self.generate.clicked.connect(self.confirm)
        buttons.addWidget(self.generate)
        layout.addLayout(buttons)
        self.update_channel()

    def select_material(self, index):
        role, preview = self.material_boxes[self.sender()]
        image = self.frame_choices[index-1][1] if index else self.original_frame if role == 'frame' else None
        setattr(self, role, image)
        preview.clear()
        if image is not None:
            preview.setPixmap(QPixmap.fromImage(image).scaled(preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                              Qt.TransformationMode.SmoothTransformation))

    def update_channel(self):
        api = self.channel.currentData() == 'api'
        self.key.setVisible(api)
        self.key_label.setVisible(api)
        self.generate.setText('联网生成 1 张' if api else '准备 Codex 任务')
        self.message.setText(
            '点生成后会把上面的参考图和描述发给 OpenAI，按 API 计费。密钥仅在本次 App 会话使用。' if api
            else '素材和描述会保存到当前项目。把复制好的指令发到这个项目的 Codex 对话，出图后 App 会自动导入。'
        )

    def copy_instruction(self, instruction):
        QApplication.clipboard().setText(instruction)
        self.message.setText('已复制指令。请粘贴到当前 Codex 项目对话。')

    def add_material(self, row, image, caption):
        column = QVBoxLayout()
        preview = QLabel('未选择' if image is None else '', objectName='videoPlaceholder')
        preview.setFixedSize(112, 65)
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if image is not None:
            preview.setPixmap(QPixmap.fromImage(image).scaled(preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                               Qt.TransformationMode.SmoothTransformation))
        column.addWidget(preview)
        name = QLabel(caption, objectName='muted')
        name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(name)
        row.addLayout(column)
        return preview

    def pick_art(self, title):
        path, _ = QFileDialog.getOpenFileName(self, title, '', '图片 (*.png *.jpg *.jpeg *.webp *.bmp)')
        if not path:
            return None
        image = read_cover_art(path)
        if image.isNull():
            self.message.setText('这张图无法读取，请换一张图片。')
            return None
        return image

    def choose_reference(self):
        image = self.pick_art('选择插画风格参考图')
        if image is not None:
            self.reference = image
            self.reference_preview.setPixmap(QPixmap.fromImage(image).scaled(
                self.reference_preview.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def import_artwork(self):
        image = self.pick_art('导入完整封面底图')
        if image is not None:
            self.imported = image
            self.accept()

    def confirm(self):
        if not self.scene.toPlainText().strip():
            self.message.setText('请先写一句画面描述。')
            self.scene.setFocus()
            return
        if self.channel.currentData() == 'api':
            key = self.key.text().strip()
            if not key or not key.isascii() or any(character.isspace() for character in key):
                self.message.setText('请在本机填入有效的 OpenAI API 密钥。')
                self.key.setFocus()
                return
            QApplication.instance().setProperty('imageApiSessionKey', key)
        self.accept()
