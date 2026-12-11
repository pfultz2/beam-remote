import os
import shutil
import subprocess

import pytest

from beam_remote.rsync import Rsync, remote_isdir, rsync_protects_args, stream

pytestmark = pytest.mark.skipif(not shutil.which('rsync'), reason='needs rsync')


@pytest.fixture
def rsync(cfg):
    return Rsync(cfg, ssh=[cfg['ssh']])


@pytest.fixture
def out():
    return []


@pytest.mark.parametrize('version, expected', [
    ('rsync  version 3.2.4  protocol version 31', True),
    ('rsync  version v3.3.0  protocol version 31', True),
    ('rsync  version 3.2.3  protocol version 31', False),
    ('rsync  version 2.6.9  protocol version 29', False),
    ('openrsync: protocol version 29\nrsync version 3.2.4 compatible', False),
    ('', False),
])
def test_protects_args(monkeypatch, version, expected):
    monkeypatch.setattr(subprocess, 'check_output', lambda *args, **kw: version)
    assert rsync_protects_args('rsync') is expected
    monkeypatch.setenv('RSYNC_OLD_ARGS', '1')
    assert rsync_protects_args('rsync') is False


def test_remote_quoting(rsync):
    rsync.protects_args = True
    assert rsync.remote('devbox', '/a b') == 'devbox:/a b'
    rsync.protects_args = False
    assert rsync.remote('devbox', '/a b') == "devbox:'/a b'"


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


def test_push_files(rsync, home, project, mirrored, out):
    base = str(home / 'remote' / 'devbox')
    mirrored.mkdir(parents=True)
    changed, new, unlisted = mirrored / 'a.txt', mirrored / 'new.txt', mirrored / 'c.txt'
    for path in (changed, new, unlisted):
        path.write_text('local\n')
    os.utime(str(project / 'a.txt'), (1, 1))
    assert rsync.push_files('devbox', base, [str(changed)]) == 0
    assert rsync.push_files('devbox', base, [str(changed), str(new)], new=True,
                            sink=out.append) == 0
    assert (project / 'a.txt').read_text() == 'local\n'
    assert (project / 'new.txt').read_text() == 'local\n'
    assert not (project / 'c.txt').exists()
    sent = [line for line in ''.join(out).splitlines() if line.startswith('sent ')]
    assert sent == ['sent ' + str(project / 'new.txt').lstrip('/')]


def test_vanished_files_are_not_an_error(rsync, monkeypatch):
    for rc, expected in ((24, 0), (23, 23)):
        monkeypatch.setattr('beam_remote.rsync.stream', lambda *args, rc=rc, **kw: rc)
        assert rsync.push('devbox', '/a', '/b', False) == expected


def test_remote_isdir(cfg, project):
    assert remote_isdir(cfg, 'devbox', str(project))
    assert not remote_isdir(cfg, 'devbox', str(project / 'a.txt'))


def test_stream(out):
    assert stream(['sh', '-c', 'cat; echo err >&2; exit 2'], out.append, input=b'in\n') == 2
    assert ''.join(out) == 'in\nerr\n'
