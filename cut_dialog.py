from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)
from cut_plan import ranges_for, validated_ranges


class CutDialog(QDialog):
    def __init__(self, window, parts, label_time, parse_time, related, marks, callbacks=(), proposal=None):
        super().__init__(window)
        self.setWindowTitle('多段精剪')
        self.resize(620, 440)
        self.host, self.label_time, self.parse_time = window, label_time, parse_time
        self.duration = window.player.duration()
        self.parts = []
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('按原片时间保留以下区间。双击时间可修改。'))
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(['保留起点', '保留终点'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        layout.addWidget(self.table)
        for part in parts:
            self.add_part(*part)
        controls = QHBoxLayout()
        self.button(controls, '添加区间', self.add_current)
        self.button(controls, '移除选中段', self.remove)
        self.button(controls, '试听拼接处', self.listen)
        self.button(controls, '暂停 / 继续', window.toggle_play)
        layout.addLayout(controls)
        marks_row = QHBoxLayout()
        for column, name in enumerate(('用播放位置设起点', '用播放位置设终点')):
            self.button(marks_row, name, lambda _, col=column: self.set_playhead(col))
        marks_row.addStretch()
        layout.addLayout(marks_row)
        if related:
            row = QHBoxLayout()
            choices = QComboBox()
            for clip in related:
                choices.addItem(f'{label_time(round(clip["start"]*1000))}  {clip["title"]}', clip)
            row.addWidget(choices, 1)
            self.button(row, '试听同梗候选', lambda: window.play_sequence(ranges_for(choices.currentData())))
            self.button(row, '加入此段', lambda: self.add_related(choices.currentData()))
            layout.addLayout(row)
        if proposal:
            proposed = proposal['ranges']
            length = sum(b-a for a,b in proposed)/1000
            row = QHBoxLayout()
            listen = QPushButton(f'试听铺垫＋回扣 · {length:.0f} 秒')
            listen.setToolTip(proposal['opening']+'\n'+proposal['callback'])
            listen.clicked.connect(lambda: window.play_sequence(proposed))
            row.addWidget(listen)
            def use_proposal():
                self.table.setRowCount(0)
                for a,b in proposed:
                    self.add_part(a,b)
            self.button(row, '用建议替换表内区间', use_proposal)
            layout.addLayout(row)
        if callbacks:
            row = QHBoxLayout()
            choices_after = QComboBox()
            choices_after.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            for clip in callbacks:
                choices_after.addItem(f'{label_time(round(clip["start"]*1000))}  {clip["phrase"]}', clip)
                choices_after.setItemData(choices_after.count()-1, clip['title'], Qt.ItemDataRole.ToolTipRole)
            row.addWidget(choices_after, 1)
            self.button(row, '试听后文原话', lambda: window.play_sequence(ranges_for(choices_after.currentData())))
            self.button(row, '加入后文', lambda: self.add_related(choices_after.currentData()))
            layout.addLayout(row)
        if marks:
            if '疑似起唱' in marks and '疑似尾奏结束' in marks:
                trim = QPushButton('仅保留起唱至尾奏')
                def singing_only():
                    self.table.setRowCount(0)
                    self.add_part(marks['疑似起唱'], marks['疑似尾奏结束'])
                trim.clicked.connect(singing_only)
                layout.addWidget(trim)
            row = QHBoxLayout()
            for name, when in marks.items():
                self.button(row, f'{name} {label_time(when)}', lambda _, t=when: window.preview_boundary(t))
            layout.addLayout(row)
        self.message = QLabel('')
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.message)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText('保存保留区间')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def button(self, row, text, callback):
        button = QPushButton(text)
        button.clicked.connect(callback)
        row.addWidget(button)

    def add_part(self, a, b):
        i = self.table.rowCount()
        self.table.insertRow(i)
        for column, ms in enumerate((a,b)):
            self.table.setItem(i, column, QTableWidgetItem(self.label_time(ms)))
        self.table.setCurrentCell(i, 0)

    def set_playhead(self, column):
        row = self.table.currentRow()
        if row >= 0:
            self.table.item(row, column).setText(self.label_time(self.host.player.position()))

    def add_current(self):
        start = min(max(0, self.duration-1000), self.host.player.position())
        self.add_part(start, min(self.duration, start+5000))

    def add_related(self, clip):
        for a, b in ranges_for(clip):
            self.add_part(a,b)

    def remove(self):
        if self.table.currentRow() >= 0:
            self.table.removeRow(self.table.currentRow())

    def read(self):
        rows = [(self.parse_time(self.table.item(i,0).text()), self.parse_time(self.table.item(i,1).text()))
                for i in range(self.table.rowCount())]
        if any(a is None or b is None for a,b in rows):
            raise ValueError('时间格式可用 00:01:23.500 或秒数。')
        return validated_ranges(sorted(rows), self.duration)

    def listen(self):
        try:
            parts = self.read()
        except ValueError as error:
            self.message.setText(str(error))
            return
        if len(parts) == 1:
            self.host.play_sequence(parts)
        else:
            selected = self.table.item(max(0, self.table.currentRow()), 0)
            when = self.parse_time(selected.text()) if selected else parts[0][0]
            index = next((i for i, (a, b) in enumerate(parts) if a <= when < b), 0)
            index = min(index, len(parts)-2)
            a,b = parts[index]
            c,d = parts[index+1]
            self.host.play_sequence([(max(a,b-4000),b),(c,min(d,c+4000))])

    def save(self):
        try:
            self.parts = self.read()
            self.accept()
        except ValueError as error:
            self.message.setText(str(error))

