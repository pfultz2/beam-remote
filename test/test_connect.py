import shutil

import pytest

from beam_remote.cli import main
from beam_remote.config import load_config
from beam_remote.connect import control_file, rmate_ports, safe_name, shared_ssh


@pytest.fixture
def shell(tmp_path, monkeypatch, write_script):
    def write(text):
        monkeypatch.setenv('SHELL', write_script(tmp_path / 'shell', '#!/bin/sh\n' + text))
    return write


def test_safe_name():
    assert safe_name('me@dev-box.x') == 'me@dev-box.x'
    assert safe_name('../a b') == '.._a_b'


def test_rmate_ports():
    assert rmate_ports({}, False) is None
    assert rmate_ports({}, True) == (52699, 52698)
    assert rmate_ports({'rmate': True}, False) == (52699, 52698)
    assert rmate_ports({'rmate': [1, 2]}, False) == (1, 2)


@pytest.mark.usefixtures('config')
def test_no_host(capsys):
    with pytest.raises(SystemExit):
        main(['ssh'])
    assert 'no host given' in capsys.readouterr().err


@pytest.mark.usefixtures('config')
@pytest.mark.skipif(not shutil.which('rsync'), reason='needs rsync')
class TestSsh:
    def test_session(self, tmp_path, project, mirrored, shell, home):
        shell('pwd > %s; beam open a.txt || exit 1; exit 7' % (tmp_path / 'pwd'))
        assert main(['ssh', 'devbox', '-p', '23456', '-d', str(project)]) == 7
        assert (tmp_path / 'pwd').read_text() == '%s\n' % project
        assert (mirrored / 'a.txt').read_text() == 'a\n'
        log = (home / '.cache' / 'beam' / 'devbox.log').read_text()
        assert 'remote shell started' in log
        assert 'disconnected (exit 7)' in log

    def test_hooks_share_the_connection_of_the_session(self, shell, fake_ssh, ssh_log):
        cfg = load_config()
        timeout = ['-o', 'ConnectTimeout=10']
        assert shared_ssh(cfg, 'devbox') == [fake_ssh, '-o', 'BatchMode=yes'] + timeout
        shell('')
        assert main(['ssh', 'devbox', '-p', '23456']) == 0
        with open(control_file('devbox'), encoding='utf-8') as f:
            option = 'ControlPath=' + f.read()
        assert shared_ssh(cfg, 'devbox') == [fake_ssh, '-o', option, '-o', 'ControlMaster=no',
                                             '-o', 'BatchMode=yes'] + timeout
        assert ' -o %s ' % option in ssh_log.read_text()

    def test_host_and_directory_come_from_the_mirror(self, tmp_path, project, mirrored, shell,
                                                     chdir):
        mirrored.mkdir(parents=True)
        chdir(mirrored)
        shell('pwd > %s' % (tmp_path / 'pwd'))
        assert main(['ssh', '-p', '23456']) == 0
        assert (tmp_path / 'pwd').read_text() == '%s\n' % project

    def test_extra_arguments(self, shell, ssh_log):
        shell('')
        assert main(['ssh', 'devbox', '-p', '23456', '--rmate', '--', '-L', '1:localhost:2']) == 0
        args = ssh_log.read_text()
        assert ' -L 1:localhost:2 devbox ' in args
        assert ' -R 52699:localhost:52698 ' in args

    def test_socket(self, shell, ssh_log):
        shell('')
        assert main(['ssh', 'devbox', '--socket']) == 0
        assert ' -R /tmp/beam-' in ssh_log.read_text()

    def test_missing_command(self, config, capsys):
        config(ssh='/nothing')
        assert main(['ssh', 'devbox']) == 1
        assert 'cannot run /nothing' in capsys.readouterr().err
