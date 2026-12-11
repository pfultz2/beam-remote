import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import time

import pytest

from beam_remote import remote, session as session_module
from beam_remote.editor import Editor
from beam_remote.mirror import Mirror
from beam_remote.session import Session, source
from beam_remote.util import Log, tilde

pytestmark = pytest.mark.skipif(not shutil.which('rsync'), reason='needs rsync')


@pytest.fixture
def opened(tmp_path):
    """The arguments the editor and browser were run with."""
    path = tmp_path / 'editor.log'
    path.write_text('')
    return path


@pytest.fixture
def session(tmp_path, cfg, opened, project, chdir, monkeypatch, write_script):
    editor = write_script(tmp_path / 'editor', '''#!/bin/sh
echo "$@" >> %s
[ "$1" = wait ] && echo edited >> "$2"
echo hello from the editor
''' % opened)
    cfg.update(browser=editor + ' browse', watch_interval=60)
    s = Session(cfg, Mirror(cfg), 'devbox',
                Editor('test', {'file': editor + ' file {file}:{line}:{col}',
                                'dir': editor + ' dir {dir}',
                                'wait': editor + ' wait {file}'}),
                Log(str(tmp_path / 'session.log')), ssh=[cfg['ssh']], transport='ssh')
    monkeypatch.setenv('BEAM_ADDR', str(s.start()))
    monkeypatch.setenv('BEAM_TOKEN', s.token)
    chdir(project)
    yield s
    s.stop()


def send(session, **req):
    """Send one request and return all the replies."""
    with socket.create_connection(session.server.server_address, timeout=10) as sock:
        with sock.makefile('rwb') as f:
            f.write(json.dumps(req).encode() + b'\n')
            f.flush()
            return [json.loads(line.decode()) for line in f]


@pytest.mark.usefixtures('session')
class TestCommands:
    def test_open_file(self, mirrored, opened, capsys):
        assert remote.main(['open', 'a.txt:3:7']) == 0
        assert (mirrored / 'a.txt').read_text() == 'a\n'
        assert opened.read_text() == 'file %s:3:7\n' % (mirrored / 'a.txt')
        assert capsys.readouterr().out == 'hello from the editor\n'

    def test_open_keeps_newer_local_edits(self, mirrored, project):
        os.utime(str(project / 'a.txt'), (1, 1))
        mirrored.mkdir(parents=True)
        (mirrored / 'a.txt').write_text('edited')
        assert remote.main(['open', 'a.txt']) == 0
        assert (mirrored / 'a.txt').read_text() == 'edited'

    def test_open_directory(self, session, mirrored, opened):
        assert remote.main(['open']) == 0
        assert (mirrored / 'src' / 'b.txt').exists()
        assert not (mirrored / '.git').exists()
        assert opened.read_text() == 'dir %s\n' % mirrored
        assert list(session.watcher.roots) == [str(mirrored)]

    def test_open_new_file(self, mirrored, opened):
        assert remote.main(['open', 'new/file.txt']) == 0
        assert (mirrored / 'new').is_dir()
        assert opened.read_text() == 'file %s\n' % (mirrored / 'new' / 'file.txt')

    def test_open_wait_copies_the_file_back(self, project, capsys):
        assert remote.main(['open', '-w', 'a.txt']) == 0
        assert (project / 'a.txt').read_text() == 'a\nedited\n'
        assert remote.main(['open', '-w', '.']) == 1
        assert 'cannot wait on a directory' in capsys.readouterr().err

    def test_open_without_an_editor(self, session, capsys):
        session.editor = None
        assert remote.main(['open', 'a.txt']) == 1
        assert 'no editor found' in capsys.readouterr().err

    def test_push_copies_to_the_mirror(self, mirrored, capsys):
        assert remote.main(['push', '-q', 'a.txt']) == 0
        assert (mirrored / 'a.txt').read_text() == 'a\n'
        assert remote.main(['push', 'nothing']) == 1
        assert 'does not exist' in capsys.readouterr().err

    def test_pull_copies_from_the_mirror(self, project, mirrored, capsys):
        mirrored.mkdir(parents=True)
        (mirrored / 'local.txt').write_text('local')
        assert remote.main(['pull', '-q', 'local.txt']) == 0
        assert (project / 'local.txt').read_text() == 'local'
        assert remote.main(['pull', 'nothing']) == 1
        assert 'is not in the mirror' in capsys.readouterr().err

    def test_pulled_files_are_not_pushed_back(self, session, project, mirrored):
        remote.main(['open'])
        (project / 'a.txt').write_text('changed on the remote')
        remote.main(['push', '-q', '.'])
        assert (mirrored / 'a.txt').read_text() == 'changed on the remote'
        os.utime(str(project / 'a.txt'), (1, 1))
        (project / 'a.txt').write_text('changed again')
        os.utime(str(project / 'a.txt'), (1, 1))
        session.watcher.poll()
        assert (project / 'a.txt').read_text() == 'changed again'

    def test_browse(self, mirrored, opened):
        assert remote.main(['browse', 'http://x/', 'a.txt']) == 0
        assert opened.read_text() == 'browse http://x/\nbrowse %s\n' % (mirrored / 'a.txt')
        assert (mirrored / 'a.txt').exists()

    def test_status(self, mirrored, capsys):
        remote.main(['open'])
        capsys.readouterr()
        assert remote.main(['status']) == 0
        out = capsys.readouterr().out
        assert 'session   devbox over ssh' in out
        assert 'mirror    ~/remote/devbox\n' in out
        assert 'watching  %s (2 files)\n' % tilde(str(mirrored)) in out


def test_stale_shell_uses_the_latest_session(session, home, monkeypatch, capsys):
    path = home / '.cache' / 'beam' / 'session'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'BEAM_ADDR': os.environ['BEAM_ADDR'], 'BEAM_TOKEN': session.token}))
    monkeypatch.setenv('BEAM_TOKEN', 'stale')
    assert remote.main(['status']) == 0
    assert 'devbox' in capsys.readouterr().out


def test_bad_token(session, monkeypatch, capsys):
    monkeypatch.setenv('BEAM_TOKEN', 'bad')
    with pytest.raises(SystemExit):
        remote.main(['status'])
    assert 'not authorized' in capsys.readouterr().err
    assert send(session, cmd='status', v=remote.PROTOCOL) == [{'denied': True}, {'exit': 1}]


def test_bad_requests(session):
    replies = send(session, cmd='status', token=session.token, v=remote.PROTOCOL + 1)
    assert 'reconnect to update it' in replies[0]['err']
    assert replies[-1] == {'exit': 1}
    replies = send(session, cmd='nope', token=session.token, v=remote.PROTOCOL)
    assert 'unknown request nope' in replies[0]['err']
    replies = send(session, cmd='open', token=session.token, v=remote.PROTOCOL,
                   paths=[{'path': 'relative'}])
    assert 'expected an absolute path' in replies[0]['err']


def test_hello(session):
    assert 'token' not in send(session, cmd='hello', nonce='n', proof='bad')[0]
    proof = session.sign('client', 'n')
    reply = send(session, cmd='hello', nonce='n', proof=proof)[0]
    assert reply == {'proof': session.sign('server', 'n'), 'token': session.token}
    # The key only works once
    assert 'token' not in send(session, cmd='hello', nonce='n', proof=proof)[0]


def test_mounted_host_is_not_synced(cfg, tmp_path, project, capsys, monkeypatch):
    cfg['mounts'] = {'devbox': [str(tmp_path / 'mnt'), str(project)]}
    s = Session(cfg, Mirror(cfg), 'devbox', None, Log(str(tmp_path / 'log')), ssh=['false'],
                transport='ssh')
    assert s.watcher is None
    monkeypatch.setenv('BEAM_ADDR', str(s.start()))
    monkeypatch.setenv('BEAM_TOKEN', s.token)
    assert remote.main(['push', str(project)]) == 0
    assert 'nothing to sync' in capsys.readouterr().out
    s.stop()


class TestBootstrap:
    @pytest.fixture
    def run(self, session, tmp_path, monkeypatch, write_script):
        """Run the bootstrap with a script in place of the login shell."""
        for var in ('BEAM_ADDR', 'BEAM_TOKEN'):
            monkeypatch.delenv(var)

        def run(shell, addr=None, cwd=None, wait=0, **env):
            script = write_script(tmp_path / 'shell', '#!/bin/sh\n' + shell)
            cmd = session.bootstrap(addr or session.server.server_address[1], cwd, wait, None)
            p = subprocess.run(cmd, env=dict(os.environ, SHELL=script, **env), timeout=30,
                               check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            return p.returncode, p.stdout.decode(), p.stderr.decode()
        return run

    @pytest.fixture
    def installed(self, home):
        return home / '.cache' / 'beam' / 'bin' / 'beam'

    def test_shell(self, run, project, installed):
        code, out, err = run('echo $1; pwd; command -v beam; echo $BROWSER; beam status; exit 3',
                             cwd=str(project))
        assert (code, err) == (3, '')
        lines = out.split('\n')
        assert lines[:4] == ['-il', str(project), str(installed), str(installed) + ' browse']
        assert lines[4].startswith('session   devbox over ssh')

    def test_installs_remote_py(self, session, run, installed, home):
        run('')
        assert installed.read_bytes() == source('remote.py')
        assert os.access(str(installed), os.X_OK)
        saved = home / '.cache' / 'beam' / 'session'
        assert stat.S_IMODE(saved.stat().st_mode) == 0o600
        assert json.loads(saved.read_text())['BEAM_TOKEN'] == session.token

    @pytest.mark.parametrize('text, sent', [(source('remote.py'), False), (b'old', True)])
    def test_only_sends_remote_py_if_it_differs(self, run, installed, tmp_path, text, sent):
        installed.parent.mkdir(parents=True)
        installed.write_bytes(text)
        run('')
        assert installed.read_bytes() == source('remote.py')
        assert ('sent helper' in (tmp_path / 'session.log').read_text()) is sent

    def test_remote_env(self, session, run):
        session.cfg.update(set_browser=False, remote_env={'EDITOR': '$BEAM_BIN/beam open -w'})
        _, out, _ = run('echo "$EDITOR|$BROWSER"')
        assert out.endswith('/.cache/beam/bin/beam open -w|\n')

    def test_shell_starts_without_a_connection(self, run):
        # Closed first, since macOS drops connections to a bound port instead of refusing them
        with socket.socket() as unused:
            unused.bind(('127.0.0.1', 0))
            port = unused.getsockname()[1]
        code, out, err = run('echo shell; exit 3', addr=port)
        assert (code, out) == (3, 'shell\n')
        assert 'nothing is listening' in err

    def test_shell_starts_if_the_connection_hangs(self, run):
        # With the backlog full, new connections get no answer, like with a firewall that drops them
        with socket.socket() as server:
            server.bind(('127.0.0.1', 0))
            server.listen(0)
            port = server.getsockname()[1]
            with socket.create_connection(('127.0.0.1', port)):
                code, out, err = run('echo shell; exit 3', addr=port)
        assert (code, out) == (3, 'shell\n')
        assert 'connecting to %d timed out' % port in err

    def test_shell_starts_with_the_wrong_key(self, session, run, installed, monkeypatch):
        bootstrap = session.bootstrap
        monkeypatch.setattr(session, 'bootstrap', lambda *args: [
            'bad' if arg == session.key else arg for arg in bootstrap(*args)])
        code, out, err = run('echo "shell $BEAM_TOKEN"; exit 3')
        assert (code, out) == (3, 'shell \n')
        assert 'bad key' in err
        assert not installed.exists()

    def test_shell_starts_in_a_missing_directory(self, run):
        _, out, err = run('echo shell', cwd='/nothing')
        assert out == 'shell\n'
        assert 'cannot cd to /nothing' in err

    def test_shell_starts_without_python(self, run, tmp_path, project):
        (tmp_path / 'empty').mkdir()
        (tmp_path / 'empty' / 'sh').symlink_to('/bin/sh')
        code, out, err = run('pwd; exit 3', cwd=str(project), PATH=str(tmp_path / 'empty'))
        assert (code, out) == (3, '%s\n' % project)
        assert 'python3 not found' in err

    def test_socket_is_removed_after_the_shell_exits(self, run, tmp_path, monkeypatch):
        monkeypatch.setattr(session_module, 'SOCKET_CLEANUP',
                            session_module.SOCKET_CLEANUP.replace('sleep 5', 'sleep 0.1'))
        # A plain file is enough, since nothing has to connect to it
        sock = tmp_path / 'sock'
        sock.write_text('')
        _, out, _ = run('sleep 0.5; ls %s' % sock, addr=str(sock))
        assert out == '%s\n' % sock
        end = time.time() + 10
        while sock.exists() and time.time() < end:
            time.sleep(0.05)
        assert not sock.exists()

    def test_bootstrap_fits_in_a_terminal_line(self, session):
        assert len(session.bootstrap(0, None, 0, None)[4]) < 2048


def test_bootstrap_only_imports_the_standard_library():
    code = source('bootstrap.py').decode()
    line = next(line for line in code.split('\n') if line.startswith('import '))
    subprocess.check_call([sys.executable, '-I', '-S', '-c', line])
    assert 'beam_remote' not in code
