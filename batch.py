import hashlib
import json
import logging
import os
import re
from pathlib import Path
from threading import Event, Lock

from PIL.ImageQt import ImageQt
from PySide6.QtCore import QLockFile, QThread, Signal
from PySide6.QtGui import QImage

from analysis import Paused, analyze, completed_result, recommendation_order
from clip_export import ClipEncoder
from burned_captions import render_overlay
from export_temps import temporary_export
from cut_plan import ranges_for, sample_parts, timeline_rows
from cover import cover_record_path, frame_quality, image_bytes, render_cover
from media import probe, video_frames
from editorial import corrected_rows, corrections_path, glossary_path
from transcript import TranscriptRequest, bilingual_transcript, collect_lines, render_srt
from review import ReviewStore, clip_id
from publication import publication_copy
from storage import job_directory, read_json, write_json


def filename_part(name, fallback):
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', name)
    return ' '.join(clean.split())[:54].rstrip(' .') or fallback


SUBTITLE_MODES = {'srt': 'bilingual', 'srt_zh': 'chinese', 'srt_en': 'original'}
PACKAGE_FILES = {'video': '视频.mp4', 'cover': '封面.png', 'srt': '字幕.srt', 'srt_zh': '中文字幕.srt',
                 'srt_en': '原文字幕.srt', 'copy': '投稿文案.txt'}


def output_folder(source, job, clips, audio_track, custom_covers=(), package=None):
    identity = [(clip['start'], clip['end'], clip['title'], clip['category']) for clip in clips]
    signature_data = [1, audio_track, identity]
    if any(c.get('ranges') for c in clips):
        signature_data.append([ranges_for(c) for c in clips])
    if any(custom_covers):
        signature_data.append([hashlib.sha256(image).hexdigest() if image else '' for image in custom_covers])
    signature = hashlib.sha256(json.dumps(signature_data, ensure_ascii=False).encode('utf-8')).hexdigest()
    if package:
        details = [signature, sorted(package)]
        if {'srt','srt_zh','srt_en','burn_zh','burn_bilingual'} & set(package):
            details.extend(read_json(path) for path in (corrections_path(job, audio_track), glossary_path()))
        if 'copy' in package:
            details.append([clip.get('summary', '') for clip in clips])
        signature = hashlib.sha256(json.dumps(details, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    receipt = job / f'batch-{signature[:20]}.json'
    stem = filename_part(source.stem, '回放') + '_成片'
    saved = read_json(receipt)
    if isinstance(saved, str) and re.fullmatch(re.escape(stem) + r'(?:_\d+)?', saved):
        existing = source.parent / saved
        if (existing.is_dir() and existing.resolve().parent == source.parent
                and not existing.is_symlink() and not existing.is_junction()):
            return existing
    for index in range(1, 1000):
        name = stem if index == 1 else f'{stem}_{index}'
        folder = source.parent / name
        try:
            folder.mkdir()
        except FileExistsError:
            continue
        write_json(receipt, name)
        return folder
    raise OSError('同名成片目录太多，请整理后重试。')


def published_folders(source, job):
    """Locate finished deliveries from this replay's own batch receipts."""
    stem = filename_part(source.stem, '回放') + '_成片'
    valid_name = re.compile(re.escape(stem) + r'(?:_\d+)?')
    found = {}
    for receipt in job.glob('batch-*.json'):
        try:
            name = read_json(receipt)
            if not isinstance(name, str) or not valid_name.fullmatch(name) or name in found:
                continue
            folder = source.parent / name
            if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
                continue
            children = sorted(child for child in folder.iterdir() if not child.name.startswith('.')
                              and child.is_dir() and not child.is_symlink() and not child.is_junction()
                              and any((child / f).is_file() for f in PACKAGE_FILES.values()))
            if children:
                found[name] = (folder.stat().st_mtime_ns, folder, children)
        except OSError:
            continue
    return [(folder, children) for _, folder, children in sorted(found.values(), reverse=True)]


def selected_cover_bytes(job, clip):
    record = read_json(cover_record_path(job, clip.get('review_id') or clip_id(clip)))
    if not isinstance(record, dict) or not record.get('use_in_batch', True):
        return b''
    data = image_bytes(record, 'image')
    return data if data.startswith(b'\x89PNG\r\n\x1a\n') and not QImage.fromData(data, 'PNG').isNull() else b''


def automatic_cover(source, clip, font, check):
    parts = ranges_for(clip)
    positions = sample_parts(parts, (0.16, 0.4, 0.65, 0.86))
    frames = [(when, image) for when, image in video_frames(source, positions, check, (1920, 1080), lead_in=0)
              if any(a <= when*1000 < b for a,b in parts)]
    if not frames:
        raise ValueError('选段中没有可用的封面画面。')

    frame = max(frames, key=lambda frame: frame_quality(frame[1]))[1]
    title = ' '.join(clip['title'].split())[:42]
    if clip['category'] == 'song' and title == '歌名待确认':
        title = '直播歌回'
    return render_cover(ImageQt(frame), title, font=font)


def make_cover(source, clip, destination, font, check):
    if not automatic_cover(source, clip, font, check).save(str(destination), 'PNG'):
        raise OSError('无法写入封面 PNG。')


class BatchWorker(QThread):
    progress = Signal(str, int)
    analysis_result = Signal(object)
    folder_ready = Signal(str)
    succeeded = Signal(int)
    failed = Signal(str)
    stopped = Signal()

    def __init__(self, source, language, audio_track, font, parent=None, *, reviewed_clips=None, package=None, mode='full'):
        super().__init__(parent)
        self.source = Path(source)
        self.language = language
        self.analysis_mode = mode
        self.audio_track = max(0, audio_track)
        self.font = font
        self.reviewed_clips = reviewed_clips
        self.package = package
        self.files = (package or {'video', 'cover'}) & PACKAGE_FILES.keys()
        selected = package or set()
        self.burn = next((key for key in ('burn_zh','burn_bilingual') if key in selected), '') if 'video' in self.files else ''
        self.stop = Event()
        self.encoder_lock = Lock()
        self.encoder = None

    def check(self):
        if self.stop.is_set():
            raise Paused()

    def cancel(self):
        self.stop.set()
        with self.encoder_lock:
            if self.encoder is not None:
                self.encoder.cancel()

    def run(self):
        try:
            count = self.produce()
            self.succeeded.emit(count)
        except (Paused, InterruptedError):
            self.stopped.emit()
        except Exception as error:
            logging.exception('One-click export failed')
            self.failed.emit(str(error))

    def produce(self):
        source = self.source.resolve(strict=True)
        job = job_directory(source, self.language)
        job.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(job / 'batch.lock'))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            raise RuntimeError('这份回放已在制作成片。')
        try:
            if not probe(source)[2]:
                raise ValueError('此文件没有可以导出的视频画面。')
            clips = self.reviewed_clips
            if clips is None:
                result = completed_result(job, self.analysis_mode)
                if result is None:
                    result = analyze(source, self.language, self.analysis_progress, self.check, mode=self.analysis_mode)
                self.analysis_result.emit(result)
                clips = ReviewStore(job).batch_clips(result['clips'])
            self.check()
            clips = [publication_copy(job, clip) for clip in sorted(clips, key=recommendation_order)]
            if not clips:
                return 0
            custom_covers = [selected_cover_bytes(job, clip) for clip in clips]
            folder = output_folder(source, job, clips, self.audio_track, custom_covers, self.package)
            self.folder_ready.emit(str(folder))
            for index, (clip, image) in enumerate(zip(clips, custom_covers), 1):
                self.check_source(source, job)
                self.produce_clip(source, job, folder, index, len(clips), clip, custom_cover=image)
            return len(clips)
        finally:
            lock.unlock()

    def analysis_progress(self, message, percent):
        self.progress.emit(message, -1 if percent < 0 else percent * 70 // 100)

    def check_source(self, source, job):
        self.check()
        if job_directory(source, self.language) != job:
            raise RuntimeError('回放文件在处理期间发生了变化。请重新选择完整文件。')

    def produce_clip(self, source, job, folder, index, count, clip, *, custom_cover=b''):
        name = f'{index:02d}_{filename_part(clip["title"], "片段")}'
        published = folder / name
        begin = 70 + (index - 1) * 30 // count
        end = 70 + index * 30 // count
        message = f'制作成片 · {index}/{count}'
        needed = set(self.files)
        resume = published.exists()
        if resume:
            if not published.is_dir() or published.is_symlink() or published.is_junction() or published.resolve().parent != folder.resolve():
                raise OSError(f'成片目录存在同名文件或链接：{published.name}')
            for key in self.files:
                file = published / PACKAGE_FILES[key]
                if file.is_symlink() or file.is_junction():
                    raise OSError(f'同名输出是链接，请检查 {file}')
                if file.exists():
                    if not file.is_file() or (not file.stat().st_size and file.suffix != '.srt'):
                        raise OSError(f'请检查已有的同名输出：{file}')
                    needed.remove(key)
            if not needed:
                self.progress.emit(message, end)
                return
            if needed == self.files:
                raise OSError(f'同名目录里没有本次投稿包的文件，请检查 {published}')
            message = f'补齐投稿包 · {index}/{count}'
        self.progress.emit(message, begin)
        with temporary_export(folder, 'batch') as temporary:
            stage = Path(temporary) / 'delivery'
            stage.mkdir()
            if 'cover' in needed:
                if custom_cover.startswith(b'\x89PNG\r\n\x1a\n'):
                    (stage / '封面.png').write_bytes(custom_cover)
                else:
                    make_cover(source, clip, stage / '封面.png', self.font, self.check)
            if 'copy' in needed:
                (stage / PACKAGE_FILES['copy']).write_text(
                    clip['title'] + '\n\n' + clip.get('summary', '') + '\n', encoding='utf-8')
            start_ms, end_ms = round(clip['start'] * 1000), round(clip['end'] * 1000)
            modes = needed & SUBTITLE_MODES.keys()
            burn = self.burn if 'video' in needed else ''
            overlay = ''
            if modes or burn:
                parts = ranges_for(clip)
                joined = []
                offset = 0
                for a, b in parts:
                    request = TranscriptRequest(source, self.language, a, b, self.audio_track)
                    def update(text):
                        self.progress.emit(text, begin)
                    if modes == {'srt_en'} and not burn:
                        rows = read_json(request.cache_file(job))
                        if rows is None:
                            rows = [(*row, '') for row in collect_lines(request, job, self.check, update)]
                    else:
                        rows = bilingual_transcript(request, self.check, update, lambda rows: None)
                    rows = corrected_rows(job, self.audio_track, rows)
                    joined.extend((l + offset/1000, r + offset/1000, en, zh)
                                  for l,r,en,zh in timeline_rows(rows, [(a,b)]))
                    offset += b-a
                if burn:
                    overlay = render_overlay(joined, burn == 'burn_bilingual')
                for key in sorted(modes):
                    text = render_srt(joined, 0, offset, SUBTITLE_MODES[key])
                    (stage / PACKAGE_FILES[key]).write_text(text, encoding='utf-8')
            if 'video' in needed:
                with self.encoder_lock:
                    self.check()
                    encoder = ClipEncoder(source, stage / '视频.mp4', start_ms, end_ms, self.audio_track, ranges_for(clip), overlay, title=clip['title'])
                    self.encoder = encoder
                try:
                    encoder.export(lambda percent: self.progress.emit(message, begin + (end - begin) * percent // 100))
                finally:
                    with self.encoder_lock:
                        self.encoder = None
            self.check_source(source, job)
            if resume:
                if published.is_symlink() or published.is_junction() or published.resolve().parent != folder.resolve():
                    raise OSError(f'导出期间目录发生变化：{published}')
                for key in sorted(needed):
                    filename = PACKAGE_FILES[key]
                    if os.name == 'nt':
                        (stage / filename).rename(published / filename)
                    else:
                        os.link(stage / filename,published / filename)
            else:
                stage.rename(published)
        self.progress.emit(message, end)
