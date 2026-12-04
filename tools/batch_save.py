"""Serialized local page batches with a restartable rollback journal."""
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path


def _target(directory, name):
    if not isinstance(name, str) or Path(name).name != name or name in ('', '.', '..', '.archive-state'):
        raise ValueError('Expected a flat generated output filename')
    target = directory / name
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise OSError(f'Expected a regular output file: {name}')
    return target


def _bytes(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _digest(content):
    return None if content is None else hashlib.sha256(content).hexdigest()


@contextmanager
def _writer(state):
    # SQLite's process-owned lock is released on exit, including abrupt process death.
    try:
        lock = sqlite3.connect(state / 'writer.sqlite3', timeout=30)
    except sqlite3.Error as exc:
        raise OSError('Cannot open the archive writer lock') from exc
    try:
        try:
            lock.execute('BEGIN IMMEDIATE')
        except sqlite3.Error as exc:
            raise OSError('Cannot acquire the archive writer lock') from exc
        yield
    finally:
        lock.close()


def _prepare(directory, prepared, files):
    prepared.mkdir()
    entries = []
    for name, text in files.items():
        target = _target(directory, name)
        before = _bytes(target)
        after = text.encode('utf-8')
        if after == before:
            continue
        index = len(entries)
        new = prepared / f'new-{index}'
        new.write_bytes(after)
        if before is not None:
            backup = prepared / f'old-{index}'
            backup.write_bytes(before)
            mode = stat.S_IMODE(target.stat().st_mode)
            os.chmod(backup, mode)
            os.chmod(new, mode)
        entries.append({'name': name, 'before': _digest(before), 'after': _digest(after)})
    (prepared / 'manifest.json').write_text(json.dumps(entries), encoding='utf-8')
    return entries


def _rollback(directory, pending, scratch):
    scratch.mkdir()
    entries = json.loads((pending / 'manifest.json').read_text(encoding='utf-8'))
    unresolved = []
    for index, entry in reversed(list(enumerate(entries))):
        if not (pending / f'started-{index}').exists():
            continue
        name = entry['name']
        try:
            target = _target(directory, name)
            current = _digest(_bytes(target))
            if current == entry['before']:
                continue
            if current != entry['after']:
                raise ValueError('contents changed independently')
            if entry['before'] is None:
                target.unlink()
            else:
                backup = pending / f'old-{index}'
                if _digest(_bytes(backup)) != entry['before']:
                    raise ValueError('original backup is unavailable or changed')
                restore = scratch / f'restore-{index}'
                shutil.copy(backup, restore)
                os.replace(restore, target)
        except (OSError, ValueError) as exc:
            unresolved.append(f'{name} ({exc})')
    if unresolved:
        raise OSError('Recovery pending in .archive-state/pending: ' + ', '.join(unresolved))
    # Move the complete journal aside before cleaning it. A crash during cleanup
    # must not make a half-deleted journal look like an active recovery.
    os.replace(pending, scratch / 'rolled-back')


def save(directory, files):
    """Finish this batch or restore earlier outputs. Later writers resume interrupted recovery."""
    directory = Path(directory)
    state = directory / '.archive-state'
    if state.is_symlink():
        raise OSError('Archive transaction state must be a local directory')
    state.mkdir(mode=0o700, exist_ok=True)
    pending = state / 'pending'
    with _writer(state), tempfile.TemporaryDirectory(dir=state) as work:
        scratch = Path(work)
        if pending.exists():
            _rollback(directory, pending, scratch / 'earlier')
        prepared = scratch / 'prepared'
        entries = _prepare(directory, prepared, files)
        if not entries:
            return
        os.replace(prepared, pending)
        try:
            for index, entry in enumerate(entries):
                target = _target(directory, entry['name'])
                if _digest(_bytes(target)) != entry['before']:
                    raise ValueError(f"Output changed before install: {entry['name']}")
                (pending / f'started-{index}').touch(exist_ok=False)
                os.replace(pending / f'new-{index}', target)
            for name, text in files.items():
                if _bytes(_target(directory, name)) != text.encode('utf-8'):
                    raise ValueError(f'Output changed before batch completion: {name}')
            os.replace(pending, scratch / 'committed')
        except BaseException:
            # If recovery itself fails, the journal stays in place for the next run.
            if pending.exists():
                _rollback(directory, pending, scratch / 'current')
            raise
