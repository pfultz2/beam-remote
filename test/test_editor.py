import sys

import pytest

from beam_remote.editor import (DETECT, EDITORS, Editor, browser_command, fill, find_editor, launch,
                                resolve_editor)
from beam_remote.util import Error


@pytest.fixture
def path_dir(tmp_path, monkeypatch):
    """The only directory on the PATH."""
    path = tmp_path / 'bin'
    path.mkdir()
    monkeypatch.setenv('PATH', str(path))
    return path


@pytest.mark.parametrize('template, line, col, expected', [
    ('code --goto {file}:{line}:{col}', 3, 7, ['code', '--goto', 'a b:3:7']),
    ('code --goto {file}:{line}:{col}', 3, None, ['code', '--goto', 'a b:3']),
    ('code --goto {file}:{line}:{col}', None, None, ['code', '--goto', 'a b']),
    ('vi +{line} {file}', 3, None, ['vi', '+3', 'a b']),
    ('vi +{line} {file}', None, None, ['vi', 'a b']),
    ('emacsclient +{line}:{col} {file}', 3, None, ['emacsclient', '+3', 'a b']),
    ('kate --line {line} {file}', 3, None, ['kate', '--line', '3', 'a b']),
    ('kate --line {line} {file}', None, None, ['kate', 'a b']),
    ('kate --line={line} {file}', 3, None, ['kate', '--line=3', 'a b']),
    (['my editor', '{file}'], None, None, ['my editor', 'a b']),
])
def test_fill(template, line, col, expected):
    assert fill(template, {'file': 'a b', 'line': line, 'col': col}) == expected


def test_presets():
    assert set(DETECT) == set(EDITORS)
    for name, spec in EDITORS.items():
        assert set(spec) == {'file', 'dir', 'wait'}
        # resolve_editor replaces this prefix for an editor at a different path
        assert all(template.startswith(name + ' ') for template in spec.values())


def test_command():
    editor = resolve_editor('code')
    assert editor.command('/f', 3, 7) == ['code', '--goto', '/f:3:7']
    assert editor.command('/f', None, 7) == ['code', '--goto', '/f']
    assert editor.command('/f', 3, wait=True) == ['code', '--wait', '--goto', '/f:3']
    assert editor.command('/d', 3, isdir=True) == ['code', '--new-window', '/d']


def test_resolve_preset_at_another_path():
    editor = resolve_editor('"/opt/my zed/zed"')
    assert editor.name == 'zed'
    assert editor.command('/f', 3) == ['/opt/my zed/zed', '/f:3']


def test_resolve_command():
    assert resolve_editor('nano -w').command('/f', 3) == ['nano', '-w', '/f']
    assert resolve_editor('nano +{line} {file}').command('/f', 3) == ['nano', '+3', '/f']


def test_resolve_templates():
    editor = resolve_editor({'file': 'vi {file}'})
    assert editor.command('/d', isdir=True) == ['vi', '/d']
    with pytest.raises(Error, match='no wait command'):
        editor.command('/f', wait=True)


@pytest.mark.parametrize('choice', ['', {'dir': 'vi {dir}'}, 'vi "'])
def test_resolve_invalid(choice):
    with pytest.raises(Error):
        resolve_editor(choice)


def test_find_editor_order(path_dir, monkeypatch, write_script):
    assert find_editor({}) is None
    write_script(path_dir / 'kate', '')
    assert find_editor({}).name == 'kate'
    write_script(path_dir / 'zed', '')
    assert find_editor({}).name == 'zed'
    write_script(path_dir / 'code', '')
    (path_dir / 'zed').rename(path_dir / 'cursor')
    monkeypatch.setenv('TERM_PROGRAM', 'vscode')
    assert find_editor({}).name == 'code'
    monkeypatch.setenv('EDITOR', 'vi')
    assert find_editor({}).name == 'code'
    monkeypatch.setenv('EDITOR', 'subl --wait')
    assert find_editor({}).name == 'subl'
    assert find_editor({'editor': 'mate'}).name == 'mate'
    monkeypatch.setenv('BEAM_EDITOR', 'idea')
    assert find_editor({'editor': 'mate'}).name == 'idea'
    assert find_editor({'editor': 'mate'}, 'clion').name == 'clion'


def test_browser_command(path_dir, monkeypatch, write_script):
    assert browser_command({'browser': 'ff --url={url}'}, 'http://x') == ['ff', '--url=http://x']
    assert browser_command({'browser': 'ff -n'}, 'http://x') == ['ff', '-n', 'http://x']
    monkeypatch.setattr(sys, 'platform', 'darwin')
    assert browser_command({}, 'http://x') == ['open', 'http://x']
    monkeypatch.setattr(sys, 'platform', 'linux')
    assert browser_command({}, 'http://x') is None
    write_script(path_dir / 'xdg-open', '')
    assert browser_command({}, 'http://x') == ['xdg-open', 'http://x']


@pytest.mark.parametrize('wait', [False, True])
def test_launch(wait):
    out = []
    assert launch(['sh', '-c', 'echo out; echo err >&2; exit 3'], out.append, wait=wait) == 3
    assert ''.join(out) == 'out\nerr\n'


def test_launch_missing_command():
    with pytest.raises(Error, match='cannot run /nothing'):
        launch(['/nothing'], None)


def test_describe():
    assert Editor('custom', {'file': ['vi', 'a b']}).describe() == "custom (vi 'a b')"
