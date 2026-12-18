import os
import re
import subprocess

import pytest

from beam_remote import cli
from beam_remote.editor import EDITORS
from beam_remote.plugin import LINKS

COMPLETIONS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           'completions')


def has_bash4():
    try:
        return subprocess.call(['bash', '-c', '((BASH_VERSINFO[0] >= 4))']) == 0
    except OSError:
        return False


def complete(*words):
    script = '''
source "$0/beam.bash"
COMP_WORDS=(beam "$@") COMP_CWORD=$#
_beam beam "${!#}"
printf '%s\\n' "${COMPREPLY[@]}"
'''
    out = subprocess.check_output(['bash', '-c', script, COMPLETIONS] + list(words))
    return set(out.decode().split())


def long_options(command, capsys):
    with pytest.raises(SystemExit):
        cli.main([command, '--help'])
    return set(re.findall(r'--[a-z][a-z-]*', capsys.readouterr().out.split('options:')[-1]))


@pytest.mark.skipif(not has_bash4(), reason='needs bash 4')
class TestBash:
    def test_commands(self):
        assert complete('') == set(cli.COMMANDS)
        assert complete('p') == {'pull', 'push'}

    def test_editors(self):
        assert complete('ssh', '--editor', '') == set(EDITORS)
        assert complete('ssh', '--editor', '=', 'ze') == {'zed', 'zeditor'}

    @pytest.mark.parametrize('command', ['ssh', 'et', 'mosh', 'open', 'pull', 'push', 'hook',
                                         'watch', 'status'])
    def test_options(self, command, capsys):
        assert complete(command, '--') == long_options(command, capsys)

    def test_plugins(self):
        assert complete('hook', '--install', '') == set(LINKS)
        assert complete('hook', '--uninstall', '=', 's') == set(LINKS)

    def test_hosts(self, home):
        (home / '.ssh').mkdir()
        (home / '.ssh' / 'config').write_text('Host devbox gpubox *.wild\n  User me\n')
        assert complete('ssh', 'devb') == {'devbox'}
        assert complete('ssh', 'me@gpu') == {'me@gpubox'}
        assert complete('mosh', '-J', 'gpu') == {'gpubox'}
        assert complete('ssh', '*') == set()


def test_zsh():
    with open(os.path.join(COMPLETIONS, '_beam'), encoding='utf-8') as f:
        text = f.read()
    assert set(re.findall(r"^            '(\w+):", text, re.M)) == set(cli.COMMANDS)
    editors = re.search(r':editor:\(([^)]*)\)', text).group(1)
    assert set(editors.split()) == set(EDITORS)
    assert set(re.findall(r'install=\[[^]]*\]:editor:\((\w+)\)', text)) == set(LINKS)
