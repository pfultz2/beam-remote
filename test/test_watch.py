import os
import shutil

import pytest

from beam_remote.rsync import Rsync
from beam_remote.watch import Patterns, Watcher


class FakeRsync:
    """Records what is pushed instead of running rsync."""

    def __init__(self):
        self.rc = 0
        self.calls = []

    def push_files(self, _host, base, files, new=False, sink=None):
        names = [os.path.relpath(f, base) for f in files]
        self.calls.append((new, names))
        if new and self.rc == 0:
            sink(''.join('sent %s\n' % name for name in names))
        return self.rc


@pytest.fixture
def log():
    return []


@pytest.fixture
def base(tmp_path):
    path = tmp_path / 'base'
    (path / 'sub').mkdir(parents=True)
    (path / 'a.txt').write_text('a')
    (path / 'sub' / 'b.txt').write_text('b')
    return path


@pytest.fixture
def watcher(base, log):
    return Watcher(FakeRsync(), str(base), 'devbox', ['.git', '*.o', 'build/'], 0.01, log.append)


def test_patterns():
    patterns = Patterns(['.git', '*.o', '*build/', 'a/b'])
    assert patterns.match('.git')
    assert patterns.match('x.o')
    assert patterns.match('mybuild', isdir=True)
    assert not patterns.match('mybuild')
    assert not patterns.match('b')


def test_nothing_is_pushed_without_changes(watcher, base):
    watcher.add(str(base))
    watcher.poll()
    assert not watcher.rsync.calls


def test_changes_are_pushed_once(watcher, base, log):
    watcher.add(str(base))
    (base / 'a.txt').write_text('changed')
    (base / 'sub' / 'new.txt').write_text('new')
    watcher.poll()
    watcher.poll()
    assert watcher.rsync.calls == [(False, ['a.txt']), (True, ['sub/new.txt'])]
    assert log == ['pushed /a.txt, /sub/new.txt']


def test_deletes_are_not_pushed(watcher, base):
    watcher.add(str(base))
    (base / 'a.txt').unlink()
    watcher.poll()
    assert not watcher.rsync.calls


@pytest.mark.parametrize('name', [
    '.a.txt.swp', 'a.txt~', '.#a.txt', '4913', 'x.o', '.git/config', 'build/out.txt',
])
def test_ignored_files(watcher, base, name):
    watcher.add(str(base))
    path = base / name
    path.parent.mkdir(exist_ok=True)
    path.write_text('x')
    watcher.poll()
    assert not watcher.rsync.calls


def test_opened_file_is_watched_even_if_excluded(watcher, base):
    path = base / 'x.o'
    path.write_text('x')
    watcher.add(str(path))
    path.write_text('changed')
    watcher.poll()
    assert watcher.rsync.calls == [(False, ['x.o'])]


def test_nested_roots_are_merged(watcher, base):
    watcher.add(str(base / 'sub'))
    watcher.add(str(base / 'a.txt'))
    watcher.add(str(base))
    watcher.add(str(base / 'sub' / 'b.txt'))
    assert list(watcher.roots) == [str(base)]


def test_refresh_keeps_pulled_files_from_being_pushed(watcher, base):
    watcher.add(str(base))
    (base / 'a.txt').write_text('pulled')
    (base / 'pulled.txt').write_text('pulled')
    watcher.refresh(str(base))
    watcher.poll()
    assert not watcher.rsync.calls


def test_failed_push_is_retried(watcher, base, log):
    watcher.add(str(base))
    (base / 'a.txt').write_text('changed')
    watcher.rsync.rc = 255
    watcher.poll()
    watcher.poll()
    assert len(watcher.rsync.calls) == 1
    assert log[0].startswith('push failed (rsync exit 255)')
    watcher.rsync.rc = 0
    watcher.retry_at = 0
    watcher.poll()
    watcher.poll()
    assert watcher.rsync.calls == [(False, ['a.txt'])] * 2
    assert log[1:] == ['pushed /a.txt']


def test_stop_pushes_the_last_changes(watcher, base):
    watcher.interval = 60
    watcher.add(str(base))
    watcher.start()
    (base / 'a.txt').write_text('changed')
    watcher.stop()
    assert watcher.rsync.calls == [(False, ['a.txt'])]


@pytest.mark.skipif(not shutil.which('rsync'), reason='needs rsync')
class TestRemoteFiles:
    @pytest.fixture
    def watcher(self, cfg, home, project, mirrored, log):
        rsync = Rsync(cfg, ssh=[cfg['ssh']])
        rsync.pull('devbox', str(project), str(mirrored), True, quiet=True)
        watcher = Watcher(rsync, str(home / 'remote' / 'devbox'), 'devbox', cfg['exclude'], 1,
                          log.append)
        watcher.add(str(mirrored))
        return watcher

    def test_changed_file_is_pushed(self, watcher, project, mirrored):
        os.utime(str(project / 'a.txt'), (1, 1))
        (mirrored / 'a.txt').write_text('edited')
        watcher.poll()
        assert (project / 'a.txt').read_text() == 'edited'

    def test_newer_remote_file_is_kept(self, watcher, project, mirrored):
        (project / 'a.txt').write_text('newer')
        (mirrored / 'a.txt').write_text('edited')
        os.utime(str(mirrored / 'a.txt'), (1, 1))
        watcher.poll()
        assert (project / 'a.txt').read_text() == 'newer'

    def test_new_file_does_not_replace_an_existing_one(self, watcher, project, mirrored, log):
        (project / 'new.txt').write_text('remote')
        os.utime(str(project / 'new.txt'), (1, 1))
        (mirrored / 'new.txt').write_text('local')
        watcher.poll()
        (mirrored / 'new.txt').write_text('edited again')
        watcher.poll()
        assert (project / 'new.txt').read_text() == 'remote'
        assert len(log) == 1 and 'already exists' in log[0]

        watcher.refresh(str(mirrored / 'new.txt'))
        (mirrored / 'new.txt').write_text('after a sync')
        watcher.poll()
        assert (project / 'new.txt').read_text() == 'after a sync'
