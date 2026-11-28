import logging
import os
import subprocess
import tempfile
from pathlib import Path
from threading import Lock

from PySide6.QtCore import QThread, Signal

from storage import hidden_options
from cut_plan import validated_ranges
from export_temps import temporary_export


class ClipEncoder:
    def __init__(self, source, destination, start, end, audio_track, ranges=None, overlay='', *, title=None):
        self.source = Path(source).resolve()
        self.destination = Path(destination).absolute()
        self.overlay = overlay
        self.title = ' '.join((self.destination.stem if title is None else title).replace(chr(0), '').split())[:240]
        self.ranges = validated_ranges(ranges or [(start, end)])
        self.start_ms = start
        self.end_ms = end
        self.audio_track = max(0, audio_track)
        self.process = None
        self.process_lock = Lock()
        self.cancel_requested = False

    def cancel(self):
        with self.process_lock:
            self.cancel_requested = True
            if self.process is not None and self.process.poll() is None:
                try:
                    self.process.terminate()
                except OSError:
                    if self.process.poll() is None:
                        raise

    def export(self, progress):
        from imageio_ffmpeg import get_ffmpeg_exe

        if not 0 <= self.start_ms < self.end_ms:
            raise ValueError('起点必须早于终点。')
        if self.source.resolve() == self.destination.resolve() or (
                self.destination.exists() and self.source.samefile(self.destination)):
            raise ValueError('请选择与原回放不同的文件名。')
        duration = sum(b-a for a,b in self.ranges)
        replace = self.destination.exists()
        with temporary_export(self.destination.parent, 'clip') as folder:
            staged = Path(folder) / 'clip.mp4'
            command = [get_ffmpeg_exe(), '-hide_banner', '-loglevel', 'error', '-nostdin', '-nostats',
                       '-stats_period', '0.25', '-progress', 'pipe:1',
                       '-ss', f'{self.start_ms / 1000:.3f}', '-protocol_whitelist', 'file,pipe,crypto',
                       '-i', os.fspath(self.source),
                       '-t', f'{duration / 1000:.3f}', '-map', '0:V:0', '-map', f'0:a:{self.audio_track}?',
                       '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2', '-c:v', 'libx264', '-preset', 'veryfast',
                       '-crf', '18', '-pix_fmt', 'yuv420p', '-fps_mode', 'vfr', '-c:a', 'aac', '-b:a', '192k',
                       '-map_chapters', '-1', '-movflags', '+faststart', os.fspath(staged)]
            if self.overlay:
                (Path(folder) / 'captions.ass').write_text(self.overlay, encoding='utf-8-sig')
            if len(self.ranges) > 1:
                command = self.join_command(get_ffmpeg_exe(), staged)
            elif self.overlay:
                command[command.index('-vf')+1] += ',ass=captions.ass'
            command[-1:-1] = ['-map_metadata', '-1', '-metadata', 'title='+self.title]
            with tempfile.TemporaryFile() as errors:
                frames = self.encode(command, errors, duration, progress, folder)
            if not frames or not staged.is_file():
                raise ValueError('两点之间未找到可导出的视频帧，请把标记稍微拉开。')
            with self.process_lock:
                if self.cancel_requested:
                    raise InterruptedError()
                if replace:
                    staged.replace(self.destination)
                else:
                    staged.rename(self.destination)

    def join_command(self, ffmpeg, staged):
        import av
        with av.open(str(self.source)) as container:
            audio = self.audio_track < len(container.streams.audio)
        cmd = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-nostdin', '-progress', 'pipe:1']
        filters, labels = [], []
        for i, (a,b) in enumerate(self.ranges):
            length = (b-a)/1000
            cmd.extend(['-ss', f'{a/1000:.3f}', '-t', f'{length:.3f}', '-protocol_whitelist', 'file,pipe,crypto',
                        '-i', str(self.source)])
            filters.append(f'[{i}:V:0]setpts=PTS-STARTPTS,pad=ceil(iw/2)*2:ceil(ih/2)*2[v{i}]')
            labels.append(f'[v{i}]')
            if audio:
                filters.append(f'[{i}:a:{self.audio_track}]asetpts=PTS-STARTPTS,apad,atrim=duration={length:.3f}[a{i}]')
                labels.append(f'[a{i}]')
        filters.append(''.join(labels) + f'concat=n={len(self.ranges)}:v=1:a={int(audio)}[v]' + ('[a]' if audio else ''))
        output = '[v]'
        if self.overlay:
            filters.append('[v]ass=captions.ass[captioned]')
            output = '[captioned]'
        cmd.extend(['-filter_complex', ';'.join(filters), '-map', output])
        if audio:
            cmd.extend(['-map', '[a]', '-c:a', 'aac', '-b:a', '192k'])
        return cmd + ['-c:v','libx264','-crf','18','-preset','veryfast','-pix_fmt','yuv420p',
                      '-fps_mode','vfr','-map_chapters','-1','-movflags','+faststart',str(staged)]

    def encode(self, command, errors, duration, progress, folder):
        with self.process_lock:
            if self.cancel_requested:
                raise InterruptedError()
            self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                            stderr=errors, cwd=folder, **hidden_options())
        frames, previous = 0, 0
        try:
            with self.process.stdout:
                for line in self.process.stdout:
                    field, _, value = line.strip().partition(b'=')
                    value = value.strip()
                    if not value.isdigit():
                        continue
                    if field == b'frame':
                        frames = int(value)
                    elif field == b'out_time_us':
                        percent = min(99, int(value) // (duration * 10))
                        if percent > previous:
                            progress(percent)
                            previous = percent
            exit_code = self.process.wait()
        finally:
            with self.process_lock:
                if self.process.poll() is None:
                    self.process.kill()
                    self.process.wait()
                self.process = None
        if self.cancel_requested:
            raise InterruptedError()
        if exit_code:
            errors.seek(0)
            detail = errors.read(3000).decode('utf-8', 'replace').strip()
            raise RuntimeError(detail or '视频编码器未能完成导出。')
        return frames


class ClipExport(QThread):
    progress = Signal(int)
    succeeded = Signal(str)
    failed = Signal(str)
    canceled = Signal()

    def __init__(self, source, destination, start, end, audio_track, parent=None, *, ranges=None, title=None):
        super().__init__(parent)
        self.encoder = ClipEncoder(source, destination, start, end, audio_track, ranges, title=title)

    def cancel(self):
        self.requestInterruption()
        self.encoder.cancel()

    def run(self):
        try:
            self.encoder.export(self.progress.emit)
            self.succeeded.emit(str(self.encoder.destination))
        except InterruptedError:
            self.canceled.emit()
        except Exception as error:
            logging.exception('Clip export failed')
            self.failed.emit(str(error))
