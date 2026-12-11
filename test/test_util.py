import pytest

from beam_remote.util import Error, Log, shell_join, split_cmd, tilde


def test_split_cmd():
    assert split_cmd('ssh -p "2 2"') == ['ssh', '-p', '2 2']
    assert split_cmd(['ssh', 22]) == ['ssh', '22']
    assert split_cmd(None) == []
    with pytest.raises(Error):
        split_cmd('ssh "')


def test_shell_join_round_trips():
    args = ['a b', "it's", '$HOME', '', '*']
    assert split_cmd(shell_join(args)) == args


def test_tilde(home):
    assert tilde(str(home)) == '~'
    assert tilde(str(home / 'x')) == '~/x'
    assert tilde(str(home) + 'x') == str(home) + 'x'


def test_log(tmp_path, capsys):
    path = tmp_path / 'logs' / 'host.log'
    log = Log(str(path), echo=True)
    log('café\n')
    assert path.read_bytes().decode('utf-8').endswith(' café\n')
    assert capsys.readouterr().out == 'café\n'


def test_large_log_is_rotated(tmp_path):
    path = tmp_path / 'host.log'
    path.write_text('x' * ((1 << 20) + 1))
    Log(str(path))('new')
    assert path.read_text().endswith('new\n')
    assert len(path.read_text()) < 100
    assert (tmp_path / 'host.log.old').exists()
