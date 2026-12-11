import json
import os
import shutil
import subprocess
import sys

import pytest

from beam_remote import remote


def test_runs_as_a_single_file(tmp_path):
    exe = shutil.copy(remote.__file__, str(tmp_path / 'beam'))
    # -I and -S leave only the standard library on the path
    out = subprocess.check_output([sys.executable, '-I', '-S', exe, '--version'])
    assert out.decode() == 'beam %s\n' % remote.VERSION


@pytest.mark.parametrize('path, base, expected', [
    ('/a', '/a', ''), ('/a/b', '/a', 'b'), ('/ab', '/a', None), ('/a', '/a/b', None),
    ('/a', '/', 'a'),
])
def test_under(path, base, expected):
    assert remote.under(path, base) == expected


@pytest.mark.parametrize('arg, expected', [
    ('a.cpp', ('a.cpp', None, None)),
    ('a.cpp:3', ('a.cpp', 3, None)),
    ('a.cpp:3:7', ('a.cpp', 3, 7)),
    ('a.cpp:3:7:', ('a.cpp', 3, 7)),
    ('a.cpp:x', ('a.cpp:x', None, None)),
    ('exists:3', ('exists:3', None, None)),
])
def test_parse_position(home, arg, expected):
    (home / 'exists:3').write_text('')
    assert remote.parse_position(arg) == expected


@pytest.mark.parametrize('argv, expected', [
    ([], [('.', None, None)]),
    (['a:3:7', 'b'], [('a', 3, 7), ('b', None, None)]),
    (['+9', 'a'], [('a', 9, None)]),
    (['-l', '5', '-c', '2', 'a', 'b:1'], [('a', 5, 2), ('b', 1, 2)]),
])
def test_parse_open(argv, expected):
    _, items = remote.parse_open(remote.open_parser(), argv)
    assert items == expected


def test_paths_keep_symlinked_directories(tmp_path, chdir):
    (tmp_path / 'real').mkdir()
    link = tmp_path / 'link'
    link.symlink_to(tmp_path / 'real')
    chdir(link)
    assert remote.logical_cwd() == str(link)
    assert remote.logical_abspath('../x') == str(tmp_path / 'x')


def test_logical_cwd_ignores_a_wrong_pwd(home, monkeypatch):
    monkeypatch.setenv('PWD', '/')
    assert remote.logical_cwd() == str(home)


def test_describe(home):
    (home / 'file').write_text('')
    (home / 'link').symlink_to(home / 'file')
    expected = {'path': str(home / 'file'), 'exists': True, 'isdir': False}
    assert remote.describe('file') == expected
    assert remote.describe('link') == expected
    assert remote.describe('.') == {'path': str(home), 'exists': True, 'isdir': True}
    assert remote.describe('nothing')['exists'] is False


def test_map_docker(monkeypatch):
    assert remote.map_docker('/data/x') == '/data/x'
    monkeypatch.setenv('BEAM_DOCKER_MOUNT', '/data:/home/me/proj')
    assert remote.map_docker('/data/x') == '/home/me/proj/x'
    assert remote.map_docker('/data') == '/home/me/proj'
    assert remote.map_docker('/database') == '/database'


def write_session(home, text):
    path = home / '.cache' / 'beam' / 'session'
    path.parent.mkdir(parents=True)
    path.write_text(text)


def test_env(home, capsys):
    write_session(home, json.dumps({'BEAM_ADDR': '123', 'BEAM_TOKEN': 'a b', 'OTHER': 'x'}))
    assert remote.main(['env']) == 0
    assert capsys.readouterr().out == "export BEAM_ADDR=123\nexport BEAM_TOKEN='a b'\n"


@pytest.mark.parametrize('text', ['{', '[]'])
def test_invalid_session_file(home, text):
    write_session(home, text)
    assert remote.read_session_file() is None


def test_no_session(capsys):
    for command in ('env', 'status'):
        with pytest.raises(SystemExit):
            remote.main([command])
    err = capsys.readouterr().err
    assert 'no beam session has been started' in err
    assert 'cannot reach the beam session (no session)' in err


def test_main(capsys):
    assert remote.main([]) == 2
    assert remote.main(['--help']) == 0
    with pytest.raises(SystemExit):
        remote.main(['ssh', 'devbox'])
    assert "unknown command 'ssh'" in capsys.readouterr().err


def test_usage_lists_every_command():
    for name in remote.COMMANDS:
        assert '\n  %s ' % name in remote.USAGE


def test_browse_sends_files_as_paths(home, monkeypatch):
    calls = []
    monkeypatch.setattr(remote, 'request', lambda cmd, **kw: calls.append((cmd, kw)))
    (home / 'a.html').write_text('')
    remote.main(['browse', 'a.html', 'http://x'])
    assert calls == [('browse', {'args': [remote.describe('a.html'), 'http://x']})]
    assert os.path.isabs(calls[0][1]['args'][0]['path'])
