import re
import unicodedata

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QVBoxLayout)
from editorial import corrected_rows
from media import timestamp
from storage import read_json


def normalized(text):
    text = unicodedata.normalize('NFKC',text).casefold().replace('’',"'")
    return ' '.join(re.findall(r"[^\W_]+(?:'[^\W_]+)*",text,re.UNICODE))


def searchable_rows(job, track):
    rows={}
    if track == 0:
        for file in job.glob('audio-*.json'):
            for a,b,en in (read_json(file) or {}).get('lines',[]):
                rows[(round(a*1000),round(b*1000),en)] = ''
    pattern = re.compile(rf'transcript-{track}-\d+-\d+-v\d+\.json')
    for file in sorted(job.glob(f'transcript-{track}-*.json')):
        if not pattern.fullmatch(file.name):
            continue
        cached=read_json(file)
        if not isinstance(cached,list):
            continue
        for a,b,en,zh in cached:
            key=(round(a*1000),round(b*1000),en)
            if zh or key not in rows:
                rows[key]=zh
    combined=[(a/1000,b/1000,en,zh) for (a,b,en),zh in rows.items() if a < b]
    return sorted((round(a*1000),round(b*1000),en,zh,normalized(en+' '+zh))
                  for a,b,en,zh in corrected_rows(job,track,combined))


def search(rows, query):
    terms=normalized(query).split()
    if not terms:
        return []
    hits=[]
    for i,(a,b,en,zh,key) in enumerate(rows):
        if all(term in key for term in terms):
            hits.append((a,b,en,zh))
        elif i+1 < len(rows) and 0 <= rows[i+1][0]-b <= 1500:
            _,end,following,translation,next_key=rows[i+1]
            if not all(term in next_key for term in terms) and all(term in key+' '+next_key for term in terms):
                hits.append((a,end,en+' '+following,' '.join(filter(None,(zh,translation)))))
    return hits


class TranscriptSearch(QDialog):
    def __init__(self, parent, rows, duration):
        super().__init__(parent)
        self.host,self.rows,self.duration=parent,rows,duration
        self.chosen=None
        self.setWindowTitle('搜索整场台词')
        self.resize(660,430)
        outer=QVBoxLayout(self)
        self.query=QLineEdit()
        self.query.setPlaceholderText('输入原文关键词，或搜索已翻译过的中文台词')
        self.query.setClearButtonEnabled(True)
        outer.addWidget(self.query)
        self.status=QLabel()
        outer.addWidget(self.status)
        self.results=QListWidget()
        self.results.setWordWrap(True)
        outer.addWidget(self.results)
        row=QHBoxLayout()
        self.play=QPushButton('试听前后文')
        self.take=QPushButton('取作自由选段')
        self.play.clicked.connect(self.preview)
        self.take.clicked.connect(self.choose)
        row.addWidget(self.play)
        row.addWidget(self.take)
        outer.addLayout(row)
        self.timer=QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(120)
        self.timer.timeout.connect(self.refresh)
        self.query.textChanged.connect(lambda _:self.timer.start())
        self.results.itemDoubleClicked.connect(self.preview)
        self.results.currentRowChanged.connect(self.selection)
        self.refresh()
        self.query.setFocus()

    def refresh(self):
        self.results.clear()
        found=search(self.rows,self.query.text())
        for a,b,en,zh in found[:150]:
            item=QListWidgetItem(f'{timestamp(a/1000)}   {en}'+('\n'+zh if zh else ''))
            item.setData(Qt.ItemDataRole.UserRole,(a,b))
            self.results.addItem(item)
        if found:
            self.results.setCurrentRow(0)
        message=f'找到 {len(found)} 处' + ('，显示前 150 处' if len(found)>150 else '')
        self.status.setText(message if self.query.text().strip() else
                            f'当前音轨可检索 {len(self.rows)} 行' if self.rows else
                            '当前音轨还没有台词，可先分析回放或转写选段。')
        self.selection()

    def selection(self,*_):
        enabled=self.results.currentItem() is not None
        self.play.setEnabled(enabled)
        self.take.setEnabled(enabled)

    def preview(self,*_):
        item=self.results.currentItem()
        if item:
            a,b=item.data(Qt.ItemDataRole.UserRole)
            self.host.play_range(max(0,a-3500),min(self.duration,b+3500))

    def choose(self):
        item=self.results.currentItem()
        if item:
            self.chosen=tuple(item.data(Qt.ItemDataRole.UserRole))
            self.accept()

