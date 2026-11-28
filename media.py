import ctypes
import io
import os
import tarfile
from contextlib import ExitStack
from pathlib import Path

import av
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from storage import MODELS, download


SAMPLE_RATE = 16000
AUDIO_STEP = 6
AUDIO_MODEL = 'sherpa-onnx-zipformer-small-audio-tagging-2024-04-15'
WHISPER_MODELS = {
    'small.en': (483545366, '62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a'),
    'small': (483546902, '3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671'),
}


def timestamp(seconds):
    hours, remainder = divmod(max(0, int(seconds)), 3600)
    minutes, secs = divmod(remainder, 60)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}'


def video_stream(container):
    return next((stream for stream in container.streams.video
                 if not (stream.disposition & stream.disposition.attached_pic)), None)


def probe(path):
    with av.open(str(path)) as container:
        video = video_stream(container)
        audio = next(iter(container.streams.audio), None)
        durations = [float(stream.duration * stream.time_base) for stream in (video, audio)
                     if stream is not None and stream.duration is not None]
        duration = container.duration / av.time_base if container.duration else max(durations, default=0)
    if (video is None and audio is None) or duration <= 0:
        raise ValueError('无法读取回放时长或音视频轨道。请检查文件是否完整。')
    return duration, audio is not None, video is not None


def read_audio(path, start, end, check, audio_track=0):
    sample_count = round((end - start) * SAMPLE_RATE)
    result = np.zeros(sample_count, dtype=np.float32)
    with av.open(str(path)) as container:
        if audio_track >= len(container.streams.audio):
            return result
        stream = container.streams.audio[audio_track]
        origin = (container.start_time or 0) / av.time_base
        if start > 0:
            seek_to = max(0, start - 1) + origin
            container.seek(int(seek_to / stream.time_base), stream=stream, backward=True)
        resampler = av.AudioResampler(format='fltp', layout='mono', rate=SAMPLE_RATE)
        position = 0

        def copy_frame(frame):
            nonlocal position
            if frame.time is not None:
                position = round((frame.time - origin - start) * SAMPLE_RATE)
            samples = frame.to_ndarray()[0]
            end_position = position + len(samples)
            lo, hi = max(0, position), min(sample_count, end_position)
            if hi > lo:
                result[lo:hi] = samples[lo - position:hi - position]
            position = end_position

        for i, frame in enumerate(container.decode(stream)):
            if i % 256 == 0:
                check()
            for converted in resampler.resample(frame):
                copy_frame(converted)
            if position >= sample_count:
                break
        else:
            for converted in resampler.resample(None):
                copy_frame(converted)
    return result


def load_audio_tagger(check, status):
    import sherpa_onnx

    directory = MODELS / AUDIO_MODEL
    model = directory / 'model.int8.onnx'
    labels = directory / 'class_labels_indices.csv'
    if not (model.is_file() and labels.is_file()):
        archive = MODELS / f'{AUDIO_MODEL}.tar.bz2'
        download(f'https://github.com/k2-fsa/sherpa-onnx/releases/download/audio-tagging-models/'
                 f'{archive.name}', archive, check, status, '下载声音识别模型')
        with tarfile.open(archive) as bundle:
            bundle.extractall(MODELS, members=[bundle.getmember(f'{AUDIO_MODEL}/{name}')
                                               for name in (model.name, labels.name)], filter='data')
        archive.unlink()
    status('从本机缓存加载声音识别模型', -1)
    config = sherpa_onnx.AudioTaggingConfig(
        model=sherpa_onnx.AudioTaggingModelConfig(
            zipformer=sherpa_onnx.OfflineZipformerAudioTaggingModelConfig(model=str(model)),
            num_threads=2),
        labels=str(labels), top_k=32,
    )
    return sherpa_onnx.AudioTagging(config)


def audio_features(tagger, audio, offset, start, end, check):
    cues = []
    for second in range(start, end, AUDIO_STEP):
        check()
        stop = min(end, second + AUDIO_STEP)
        samples = audio[round((second - offset) * SAMPLE_RATE):round((stop - offset) * SAMPLE_RATE)]
        if not len(samples) or np.max(np.abs(samples)) < 0.001:
            cues.append({'start': second, 'end': stop, 'singing': 0, 'music': 0, 'speech': 0,
                         'laughter': 0, 'reaction': 0})
            continue
        stream = tagger.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples.tolist())
        events = {event.name.lower(): event.prob for event in tagger.compute(stream)}

        def maximum(*names):
            return round(max(events.get(name, 0) for name in names), 3)

        cues.append({'start': second, 'end': stop,
                     'singing': maximum('singing', 'a capella', 'vocal music', 'choir',
                                        'yodeling', 'rapping'),
                     'music': maximum('music', 'musical instrument'),
                     'speech': maximum('speech', 'conversation', 'narration, monologue'),
                     'laughter': maximum('laughter', 'giggle', 'chuckle, chortle',
                                         'belly laugh', 'snicker'),
                     'reaction': maximum('yell', 'shout', 'screaming', 'whoop', 'gasp', 'cheering')})
    return cues


def cuda_available(dlls):
    import ctranslate2

    if os.name == 'nt':
        import sys

        for directory in (Path(sys.prefix) / 'Lib' / 'site-packages' / 'nvidia').glob('*/bin'):
            dlls.enter_context(os.add_dll_directory(directory))
        try:
            for name in ('cublas64_12.dll', 'cublasLt64_12.dll', 'cudnn64_9.dll', 'cudnn_ops64_9.dll'):
                ctypes.WinDLL(name)
        except OSError:
            return False
    return ctranslate2.get_cuda_device_count() > 0


class Transcriber:
    def __init__(self, language, check, status):
        from faster_whisper import WhisperModel

        name = 'small.en' if language == 'en' else 'small'
        folder = MODELS / f'whisper-{name}'
        base_url = f'https://huggingface.co/Systran/faster-whisper-{name}/resolve/main'
        for filename in ('config.json', 'tokenizer.json', 'vocabulary.txt'):
            if not (folder / filename).is_file():
                download(f'{base_url}/{filename}?download=true', folder / filename, check, status, '下载转写配置')
        size, checksum = WHISPER_MODELS[name]
        model_path = folder / 'model.bin'
        if not model_path.is_file() or model_path.stat().st_size != size:
            download(f'{base_url}/model.bin?download=true', model_path, check, status, '下载转写模型', checksum, size)
        self.folder = str(folder)
        self.model_class = WhisperModel
        self.dlls = ExitStack()
        self.language = language
        model_label = '英语转写模型' if language == 'en' else '多语言转写模型'
        status(f'从本机缓存加载{model_label}', -1)
        self.device = 'cuda' if cuda_available(self.dlls) else 'cpu'
        try:
            self.load()
        except RuntimeError:
            if self.device == 'cpu':
                self.dlls.close()
                raise
            self.device = 'cpu'
            self.load()

    def load(self):
        self.model = self.model_class(self.folder, device=self.device,
                                      compute_type='int8_float16' if self.device == 'cuda' else 'int8',
                                      cpu_threads=min(8, os.cpu_count() or 4))

    def close(self):
        self.model = None
        self.dlls.close()

    def lines(self, audio, offset, start, end, check, word_groups=None):
        if not len(audio) or np.max(np.abs(audio)) < 0.001:
            return []

        def transcribe():
            segments, _ = self.model.transcribe(audio, language=self.language, vad_filter=True,
                                                beam_size=3, condition_on_previous_text=False,
                                                word_timestamps=True)
            output = []
            for segment in segments:
                check()
                lo, hi = segment.start + offset, segment.end + offset
                if start <= (lo + hi) / 2 < end and segment.text.strip():
                    output.append([round(lo, 2), round(hi, 2), segment.text.strip()])
                    if word_groups is not None and segment.words:
                        key = f'{lo:.2f}-{hi:.2f}'
                        word_groups[key] = [[round(w.start+offset,3), round(w.end+offset,3), w.word]
                                            for w in segment.words if w.end > w.start and w.word.strip()]
            return output

        try:
            return transcribe()
        except RuntimeError:
            if self.device == 'cpu':
                raise
            self.model = None
            self.device = 'cpu'
            self.load()
            return transcribe()


def video_frames(path, moments, check, max_size, *, lead_in=0.15):
    frames = []
    with av.open(str(path)) as container:
        stream = video_stream(container)
        if stream is None:
            return frames
        origin = (container.start_time or 0) / av.time_base
        for wanted in moments:
            check()
            try:
                container.seek(int((origin + wanted) / stream.time_base), stream=stream, backward=True)
                for index, frame in enumerate(container.decode(stream)):
                    if index % 64 == 0:
                        check()
                    if frame.time is None or frame.time - origin < wanted - lead_in:
                        continue
                    when = round(frame.time - origin, 2)
                    if when <= wanted + 4 and (not frames or when > frames[-1][0]):
                        image = frame.to_image()
                        image.thumbnail(max_size, Image.Resampling.LANCZOS)
                        frames.append((when, image))
                    break
            except av.error.FFmpegError:
                continue
    return frames


def motion_peaks(path, start, end, check):
    """Rank visual changes from half-second samples, independently of audio."""
    candidates = []
    with av.open(str(path)) as container:
        stream = video_stream(container)
        if stream is None:
            return []
        origin = (container.start_time or 0) / av.time_base
        container.seek(int((origin + start) / stream.time_base), stream=stream, backward=True)
        stream.codec_context.skip_frame = 'NONREF'
        previous = None
        next_sample = start
        for index, frame in enumerate(container.decode(stream)):
            if index % 24 == 0:
                check()
            if frame.time is None:
                continue
            when = frame.time - origin
            if when >= end:
                break
            if when < next_sample:
                continue
            sample = frame.reformat(width=96, height=54, format='gray').to_ndarray().astype(np.int16)
            if previous is not None:
                delta = np.abs(sample - previous)
                score = float(delta.mean() + 0.3 * np.percentile(delta, 95))
                if score >= 18:
                    candidates.append((score, round(when, 2)))
            previous = sample
            next_sample = when + 0.45
    peaks = []
    for _, when in sorted(candidates, reverse=True):
        if all(abs(when - picked) >= 6 for picked in peaks):
            peaks.append(when)
        if len(peaks) == 3:
            break
    return peaks


def event_moments(start, end, peak):
    return sorted(set(max(start, min(end - 0.05, peak + offset)) for offset in (-1.2, 0, 1.5)))


def contact_sheet(path, moments, check):
    frames = video_frames(path, moments, check, (320, 180))
    if not frames:
        return None, []
    columns = min(3, len(frames))
    rows = (len(frames) + columns - 1) // columns
    sheet = Image.new('RGB', (columns * 324, rows * 204), '#141820')
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=16)
    for i, (when, image) in enumerate(frames):
        x, y = (i % columns) * 324, (i // columns) * 204
        sheet.paste(image, (x + (320 - image.width) // 2, y + (180 - image.height) // 2))
        draw.text((x + 7, y + 183), f'{timestamp(when)}  |  {when:.0f} s', fill='white', font=font)
    buffer = io.BytesIO()
    sheet.save(buffer, format='JPEG', quality=80)
    return buffer.getvalue(), [when for when, _ in frames]
