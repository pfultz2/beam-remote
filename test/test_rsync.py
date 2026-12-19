import os
import shutil

import pytest

from beam_remote.rsync import Rsync, stream

pytestmark = pytest.mark.skipif(not shutil.which('rsync'), reason='needs rsync')


@pytest.fixture
def out():
    return []


@pytest.mark.parametrize('name', ['a.txt', "it's a $HOME *.txt"])
def test_pull_and_push_file(rsync, project, mirrored, out, name):
    remote, local = project / name, mirrored / name
    remote.write_text('remote\n')
    assert rsync.pull('devbox', str(remote), str(local), False, sink=out.append) == 0
    assert local.read_text() == 'remote\n'
    local.write_text('changed here\n')
    assert rsync.push('devbox', str(remote), str(local), False, sink=out.append) == 0
    assert remote.read_text() == 'changed here\n'


def test_pull_directory(rsync, project, mirrored, out):
    assert rsync.pull('devbox', str(project), str(mirrored), True, sink=out.append) == 0
    assert (mirrored / 'src' / 'b.txt').read_text() == 'b\n'
    assert not (mirrored / '.git').exists()
    assert rsync.pull('devbox', str(project), str(mirrored), True, all=True, sink=out.append) == 0
    assert (mirrored / '.git' / 'config').exists()


def test_shallow_pull(rsync, project, mirrored, out):
    rsync.pull('devbox', str(project), str(mirrored), True, shallow=True, sink=out.append)
    assert (mirrored / 'a.txt').exists()
    assert not (mirrored / 'src' / 'b.txt').exists()


def test_dry_run(rsync, project, mirrored, out):
    rsync.pull('devbox', str(project), str(mirrored), True, dry_run=True, sink=out.append)
    assert not (mirrored / 'a.txt').exists()


def test_excluded_files_are_only_deleted_from_the_mirror(rsync, project, mirrored, out):
    rsync.pull('devbox', str(project), str(mirrored), True, sink=out.append)
    (mirrored / 'a.txt').unlink()
    rsync.push('devbox', str(project), str(mirrored), True, delete=True, sink=out.append)
    assert not (project / 'a.txt').exists()
    assert (project / '.git' / 'config').exists()

    (mirrored / '.git').mkdir()
    (mirrored / '.git' / 'config').write_text('stale\n')
    rsync.pull('devbox', str(project), str(mirrored), True, delete=True, sink=out.append)
    assert not (mirrored / '.git').exists()


def test_push_files(rsync, host_root, project, mirrored):
    base = str(host_root)
    mirrored.mkdir(parents=True)
    changed, new, unlisted = mirrored / 'a.txt', mirrored / 'new.txt', mirrored / 'c.txt'
    for path in (changed, new, unlisted):
        path.write_text('local\n')
    os.utime(str(project / 'a.txt'), (1, 1))
    assert rsync.push_files('devbox', base, [str(changed)])[:2] == (0, [])
    assert rsync.push_files('devbox', base, [str(changed), str(new)],
                            new=True)[:2] == (0, [str(changed)])
    assert (project / 'a.txt').read_text() == 'local\n'
    assert (project / 'new.txt').read_text() == 'local\n'
    assert not (project / 'c.txt').exists()


def test_push_files_keeps_a_newer_remote_file(rsync, host_root, project, mirrored):
    mirrored.mkdir(parents=True)
    (mirrored / 'a.txt').write_text('local\n')
    os.utime(str(mirrored / 'a.txt'), (1, 1))
    path = str(mirrored / 'a.txt')
    assert rsync.push_files('devbox', str(host_root), [path])[:2] == (0, [path])
    assert (project / 'a.txt').read_text() == 'a\n'


def test_vanished_files_are_not_an_error(rsync, monkeypatch):
    for rc, expected in ((24, 0), (23, 23)):
        monkeypatch.setattr('beam_remote.rsync.stream', lambda *args, rc=rc, **kw: rc)
        assert rsync.push('devbox', '/a', '/b', False) == expected


def test_timeout_ends_a_stalled_transfer(cfg, tmp_path, write_script, out):
    cfg['ssh'] = write_script(tmp_path / 'stalled', '#!/bin/sh\nexec sleep 20\n')
    (tmp_path / 'a.txt').write_text('a\n')
    rsync = Rsync(cfg, timeout=1)
    assert rsync.push('devbox', '/a.txt', str(tmp_path / 'a.txt'), False, sink=out.append)
    assert 'timeout' in ''.join(out)


def test_isdir(rsync, project):
    assert rsync.isdir('devbox', str(project))
    assert not rsync.isdir('devbox', str(project / 'a.txt'))


def test_stream(out):
    assert stream(['sh', '-c', 'cat; echo err >&2; exit 2'], out.append, input=b'in\n') == 2
    assert ''.join(out) == 'in\nerr\n'
