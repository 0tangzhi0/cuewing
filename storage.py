import hashlib
import http.client
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


DATA = Path(os.environ.get('REPLAY_HIGHLIGHTS_HOME') or os.environ.get('LOCALAPPDATA', Path.home()))
if not os.environ.get('REPLAY_HIGHLIGHTS_HOME'):
    DATA /= 'ReplayHighlights'
MODELS = DATA / 'models'
TOOLS = DATA / 'tools'
CACHE_VERSION = 4


def job_directory(source, language):
    source = source.resolve(strict=True)
    stat = source.stat()
    identity = (CACHE_VERSION, str(source), stat.st_size, stat.st_mtime_ns, language)
    digest = hashlib.sha256(repr(identity).encode('utf-8')).hexdigest()[:24]
    return DATA / 'jobs' / digest


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (FileNotFoundError, json.JSONDecodeError, UnicodeError):
        return None


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    file = tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False, encoding='utf-8')
    temp = Path(file.name)
    try:
        with file:
            json.dump(value, file, ensure_ascii=False)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def download(url, destination, check, status, label, sha256=None, expected_size=None):
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_name(destination.name + '.partial')
    for attempt in range(5):
        check()
        size = temp.stat().st_size if expected_size and temp.is_file() else 0
        if expected_size is not None and size == expected_size:
            break
        headers = {'User-Agent': 'ReplayHighlights/1.0'}
        address = url
        if size:
            headers['Range'] = f'bytes={size}-'
            separator = '&' if '?' in url else '?'
            address = f'{url}{separator}offset={size}'
        status(f'{label} · 正在联网', -1)
        request = urllib.request.Request(address, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=40) as response:
                if response.status == 206:
                    if not response.headers.get('Content-Range', '').startswith(f'bytes {size}-'):
                        raise OSError('服务器发送了错误的下载区间。')
                else:
                    size = 0
                total = expected_size or size + int(response.headers.get('Content-Length', 0))
                last_report = size - 8 * 1024**2
                with temp.open('ab' if size else 'wb') as output:
                    while block := response.read(1024**2):
                        check()
                        output.write(block)
                        size += len(block)
                        if size - last_report >= 8 * 1024**2:
                            fraction = min(100, int(100 * size / total)) if total else -1
                            status(f'{label} · 联网 · {size / 1024**2:.0f} MB', fraction)
                            last_report = size
                if total and total != size:
                    raise OSError('下载未完成。')
            break
        except (OSError, http.client.HTTPException) as error:
            if attempt == 4 or (isinstance(error, urllib.error.HTTPError) and error.code in (401, 403, 404)):
                raise RuntimeError(f'{label}失败。{error}') from error
            status(f'{label} · 网络中断，正在重试', -1)
            time.sleep(attempt + 1)
    if sha256:
        with temp.open('rb') as source:
            valid = hashlib.file_digest(source, 'sha256').hexdigest() == sha256
        if not valid:
            temp.unlink()
            raise OSError(f'{label}校验失败，请重试。')
    temp.replace(destination)


def hidden_options():
    return {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
