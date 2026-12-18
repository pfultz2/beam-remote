import json
import os
import stat
import sys

import pytest

from beam_remote.config import load_config
from beam_remote.rsync import Rsync

# Runs the command on this machine, with the shell quoting that a real ssh does.
# Forwarded ports are replaced with the port they go to.
FAKE_SSH = '''#!%s
import os, sys
args = sys.argv[1:]
with open(%r, 'a') as f:
    f.write(' '.join(args) + '\\n')
i = args.index('devbox')
command = ' '.join(args[i + 1:])
for flag, value in zip(args, args[1:i]):
    if flag == '-R':
        remote, _, local = value.split(':')
        command = command.replace(' %%s ' %% remote, ' %%s ' %% local)
os.execv('/bin/sh', ['sh', '-c', command])
'''


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """An empty home directory, so the tests don't use any of the real settings."""
    for var in list(os.environ):
        if var.startswith(('BEAM_', 'XDG_')):
            monkeypatch.delenv(var)
    for var in ('VISUAL', 'EDITOR', 'BROWSER', 'TERM_PROGRAM'):
        monkeypatch.delenv(var, raising=False)
    path = tmp_path / 'home'
    path.mkdir()
    monkeypatch.setenv('HOME', str(path))
    monkeypatch.setenv('PWD', str(path))
    monkeypatch.chdir(str(path))
    return path


@pytest.fixture
def write_script():
    def write(path, text):
        path.write_text(text)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return str(path)
    return write


@pytest.fixture
def chdir(monkeypatch):
    def go(path):
        monkeypatch.chdir(str(path))
        monkeypatch.setenv('PWD', str(path))
    return go


@pytest.fixture
def ssh_log(tmp_path):
    return tmp_path / 'ssh.log'


@pytest.fixture
def fake_ssh(tmp_path, ssh_log, write_script):
    return write_script(tmp_path / 'ssh', FAKE_SSH % (sys.executable, str(ssh_log)))


@pytest.fixture
def cfg(fake_ssh):
    return dict(load_config(), ssh=fake_ssh)


@pytest.fixture
def config(tmp_path, fake_ssh, monkeypatch):
    """Write the config file, and use it instead of the one in the home directory."""
    def write(**settings):
        path = tmp_path / 'config.json'
        path.write_text(json.dumps(dict({'ssh': fake_ssh, 'editor': 'true {file}'}, **settings)))
        monkeypatch.setenv('BEAM_CONFIG', str(path))
    write()
    return write


@pytest.fixture
def rsync(cfg):
    return Rsync(cfg)


@pytest.fixture
def project(tmp_path):
    """A directory on the remote."""
    path = tmp_path / 'remote' / 'proj'
    (path / 'src').mkdir(parents=True)
    (path / '.git').mkdir()
    (path / 'a.txt').write_text('a\n')
    (path / 'src' / 'b.txt').write_text('b\n')
    (path / '.git' / 'config').write_text('git\n')
    return path


@pytest.fixture
def host_root(home):
    return home / 'remote' / 'devbox'


@pytest.fixture
def mirrored(host_root, project):
    """Where the project goes in the mirror."""
    return host_root / str(project).lstrip('/')
