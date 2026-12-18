import os
import shutil

import pytest

from beam_remote import cli, remote


@pytest.fixture
def requests(monkeypatch):
    """Requests sent to a session, with the environment set as if in one."""
    sent = []
    monkeypatch.setattr(remote, 'request', lambda cmd, **kw: sent.append(cmd) or 0)
    monkeypatch.setenv('BEAM_ADDR', '1')
    return sent


def test_main(capsys):
    assert cli.main([]) == 2
    assert cli.main(['--help']) == 0
    assert cli.main(['--version']) == 0
    assert capsys.readouterr().out.endswith('beam %s\n' % remote.VERSION)
    with pytest.raises(SystemExit):
        cli.main(['nope'])


def test_usage_lists_every_command():
    for name in cli.COMMANDS:
        assert '\n  %s ' % name in cli.USAGE


def test_commands_go_to_the_session(requests):
    for command in ('open', 'pull', 'push', 'status'):
        assert cli.main([command]) == 0
    assert cli.main(['browse', 'http://x']) == 0
    assert requests == ['open', 'pull', 'push', 'status', 'browse']


def test_local_option_ignores_the_session(requests, config, tmp_path, capsys, write_script):
    editor = write_script(tmp_path / 'editor', '#!/bin/sh\necho "$@" >> %s' % (tmp_path / 'log'))
    config(editor=editor, browser=editor)
    assert cli.main(['status', '--local']) == 0
    assert 'editor    editor (%s {file})' % editor in capsys.readouterr().out
    assert cli.main(['open', '--local', 'a.txt:3']) == 0
    assert cli.main(['browse', '--local', 'http://x']) == 0
    assert (tmp_path / 'log').read_text() == '%s\nhttp://x\n' % os.path.abspath('a.txt')
    assert not requests


@pytest.mark.usefixtures('config')
@pytest.mark.skipif(not shutil.which('rsync'), reason='needs rsync')
class TestSync:
    def test_pull_and_push(self, project, mirrored, chdir):
        mirrored.mkdir(parents=True)
        chdir(mirrored)
        assert cli.main(['pull', '-q']) == 0
        assert (mirrored / 'src' / 'b.txt').read_text() == 'b\n'
        (mirrored / 'a.txt').write_text('edited')
        assert cli.main(['push', '-q', 'a.txt']) == 0
        assert (project / 'a.txt').read_text() == 'edited'

    def test_pull_directory_that_is_not_in_the_mirror_yet(self, mirrored):
        assert cli.main(['pull', '-q', str(mirrored)]) == 0
        assert (mirrored / 'src' / 'b.txt').exists()

    def test_outside_the_mirror(self, capsys):
        with pytest.raises(SystemExit):
            cli.main(['pull'])
        assert '~ is not in the mirror (~/remote)' in capsys.readouterr().err

    def test_mounted_host(self, config, tmp_path, capsys):
        config(mounts={'nas': [str(tmp_path), '/srv']})
        assert cli.main(['pull', str(tmp_path / 'x')]) == 0
        assert capsys.readouterr().out == 'nas is mounted, nothing to sync\n'


@pytest.mark.usefixtures('config')
@pytest.mark.skipif(not shutil.which('rsync'), reason='needs rsync')
class TestHook:
    @pytest.fixture
    def local(self, mirrored):
        mirrored.mkdir(parents=True)
        path = mirrored / 'a.txt'
        path.write_text('local')
        return path

    def test_open_copies_a_newer_remote_file(self, local):
        os.utime(str(local), (1, 1))
        assert cli.main(['hook', 'open', str(local)]) == 0
        assert local.read_text() == 'a\n'

    def test_open_keeps_a_newer_mirror_file(self, local, project):
        os.utime(str(project / 'a.txt'), (1, 1))
        assert cli.main(['hook', 'open', str(local)]) == 0
        assert local.read_text() == 'local'

    def test_save_pushes_the_file(self, local, project):
        os.utime(str(project / 'a.txt'), (1, 1))
        assert cli.main(['hook', 'save', str(local)]) == 0
        assert (project / 'a.txt').read_text() == 'local'

    def test_save_keeps_a_newer_remote_file(self, local, project, capsys):
        os.utime(str(local), (1, 1))
        with pytest.raises(SystemExit):
            cli.main(['hook', 'save', str(local)])
        assert (project / 'a.txt').read_text() == 'a\n'
        assert 'the copy on devbox is newer' in capsys.readouterr().err

    def test_create_does_not_replace_an_existing_file(self, local, project, mirrored, capsys):
        os.utime(str(project / 'a.txt'), (1, 1))
        (mirrored / 'new' / 'dir').mkdir(parents=True)
        (mirrored / 'new' / 'dir' / 'b.txt').write_text('new')
        assert cli.main(['hook', 'create', str(mirrored / 'new' / 'dir' / 'b.txt')]) == 0
        assert (project / 'new' / 'dir' / 'b.txt').read_text() == 'new'
        with pytest.raises(SystemExit):
            cli.main(['hook', 'create', str(local)])
        assert (project / 'a.txt').read_text() == 'a\n'
        assert 'devbox has that file already' in capsys.readouterr().err

    def test_files_outside_the_mirror_are_ignored(self, home, ssh_log):
        (home / 'x.txt').write_text('x')
        assert cli.main(['hook', 'save', str(home / 'x.txt')]) == 0
        assert not ssh_log.exists()


def test_hook_needs_an_event_and_a_file(capsys):
    with pytest.raises(SystemExit):
        cli.main(['hook', 'save'])
    assert 'EVENT and FILE are required' in capsys.readouterr().err


class TestClangd:
    @pytest.fixture
    def run(self, monkeypatch):
        def run(*argv):
            commands = []
            monkeypatch.setattr(os, 'execvp', lambda prog, cmd: commands.append(cmd))
            cli.main(['clangd'] + list(argv))
            return commands[0]
        return run

    def test_in_the_mirror(self, config, run, home, chdir, fake_ssh):
        config()
        root = home / 'remote' / 'devbox' / 'home' / 'me'
        root.mkdir(parents=True)
        chdir(root)
        cmd = run('clangd', '--log=error')
        assert cmd[:2] == [fake_ssh, 'devbox']
        assert cmd[2].startswith('cd /home/me && exec clangd --log=error --path-mappings=')
        assert '%s=/home/me,' % root in cmd[2]

    def test_image(self, config, run, home):
        config()
        (home / 'clangd.json').write_text('{"image": "dev", "command": "clangd-18"}')
        cmd = run()
        assert cmd[:2] == ['docker', 'run']
        assert cmd[-3:] == ['dev', 'clangd-18', '--path-mappings=%s=/data' % home]

    def test_outside_the_mirror(self, config, run):
        config()
        assert run() == ['clangd']
