"""Track this app's export staging folders so interrupted encodes can be reclaimed."""
import logging
import re
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QLockFile
import storage


MARKER = '.replay-export-owner'
LOCK = '.replay-export.lock'
WEEK = 7 * 86400
DELIVERY_NAMES = {'视频.mp4','封面.png','字幕.srt','中文字幕.srt','原文字幕.srt','投稿文案.txt'}


def linked(path):
    return path.is_symlink() or path.is_junction()


@contextmanager
def temporary_export(parent, kind):
    if kind not in ('clip','batch'):
        raise ValueError(kind)
    receipt = None
    folder = None
    try:
        with TemporaryDirectory(prefix=f'.replay-{kind}-',dir=parent) as location:
            folder = Path(location).resolve()
            token = uuid.uuid4().hex
            lock = QLockFile(str(folder/LOCK))
            lock.setStaleLockTime(0)
            active = lock.tryLock(0)
            if active:
                try:
                    (folder/MARKER).write_text(token,encoding='ascii')
                    record = storage.DATA/'export-temporaries'/f'{token}.json'
                    storage.write_json(record,{'folder':str(folder),'kind':kind,'created':time.time()})
                    receipt = record
                except OSError as error:
                    logging.debug('Temporary export tracking unavailable: %s',error)
            try:
                yield folder
            finally:
                if active:
                    lock.unlock()
    finally:
        if receipt is not None and folder is not None and not folder.exists():
            try:
                receipt.unlink(missing_ok=True)
            except OSError:
                pass


def reclaim(receipt, now):
    record = storage.read_json(receipt)
    if not isinstance(record,dict) or record.get('kind') not in ('clip','batch'):
        return 0
    created = record.get('created')
    if not isinstance(created,(int,float)) or now-created < WEEK:
        return 0
    kind = record['kind']
    folder = Path(record.get('folder',''))
    if (not folder.is_absolute() or not re.fullmatch(r'\.replay-'+kind+r'-[a-zA-Z0-9_-]+',folder.name)
            or any(linked(p) for p in (folder,*folder.parents))):
        return 0
    if not folder.exists():
        if folder.parent.is_dir():
            receipt.unlink(missing_ok=True)
        return 0
    owner = folder/MARKER
    if linked(owner) or not owner.is_file() or owner.read_text(encoding='ascii') != receipt.stem:
        return 0
    lockfile = folder/LOCK
    if linked(lockfile):
        return 0
    lock = QLockFile(str(lockfile))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        return 0
    try:
        files = []
        for item in folder.iterdir():
            if linked(item):
                return 0
            if item.name in (MARKER,LOCK):
                continue
            if kind=='clip' and item.name in ('clip.mp4','captions.ass') and item.is_file():
                files.append(item)
            elif kind=='batch' and item.name=='delivery' and item.is_dir():
                for child in item.iterdir():
                    if linked(child) or not child.is_file() or child.name not in DELIVERY_NAMES:
                        return 0
                    files.append(child)
            else:
                return 0
        if any(now-p.stat().st_mtime < WEEK for p in files):
            return 0
        size = sum(p.stat().st_size for p in files)
        for file in files:
            file.unlink()
        if (folder/'delivery').is_dir():
            (folder/'delivery').rmdir()
        owner.unlink()
    finally:
        lock.unlock()
    folder.rmdir()
    receipt.unlink(missing_ok=True)
    return size


def clean_interrupted_exports():
    root = storage.DATA/'export-temporaries'
    if not root.is_dir() or linked(root):
        return 0
    released=0
    now=time.time()
    for receipt in root.glob('*.json'):
        if linked(receipt) or not re.fullmatch(r'[0-9a-f]{32}',receipt.stem):
            continue
        try:
            released += reclaim(receipt,now)
        except (OSError,ValueError,TypeError) as error:
            logging.debug('Skipped export staging folder: %s',error)
    if released:
        logging.info('Reclaimed %s bytes of expired export staging files',released)
    return released

