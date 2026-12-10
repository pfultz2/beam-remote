import os
import re
import shlex
import shutil
import subprocess
import sys
import threading

from .config import config_file
from .remote import ENV
from .util import Error, relay, shell_join, split_cmd


def _vscode(prog):
    return {
        'file': prog + ' --goto {file}:{line}:{col}',
        'dir': prog + ' --new-window {dir}',
        'wait': prog + ' --wait --goto {file}:{line}:{col}',
    }


def _jetbrains(prog):
    return {
        'file': prog + ' --line {line} {file}',
        'dir': prog + ' {dir}',
        'wait': prog + ' --wait --line {line} {file}',
    }


def _zed(prog):
    return {
        'file': prog + ' {file}:{line}:{col}',
        'dir': prog + ' --new {dir}',
        'wait': prog + ' --wait {file}:{line}:{col}',
    }


# Each preset is keyed by the program it runs. {line} and {col} are dropped
# when they aren't known, along with the flag in front of them.
EDITORS = {
    'code': _vscode('code'),
    'cursor': _vscode('cursor'),
    'codium': _vscode('codium'),
    'windsurf': _vscode('windsurf'),
    'zed': _zed('zed'),
    'zeditor': _zed('zeditor'),
    'subl': {
        'file': 'subl {file}:{line}:{col}',
        'dir': 'subl --new-window {dir}',
        'wait': 'subl --wait {file}:{line}:{col}',
    },
    'idea': _jetbrains('idea'),
    'clion': _jetbrains('clion'),
    'pycharm': _jetbrains('pycharm'),
    'goland': _jetbrains('goland'),
    'rustrover': _jetbrains('rustrover'),
    'emacsclient': {
        'file': 'emacsclient --no-wait +{line}:{col} {file}',
        'dir': 'emacsclient --no-wait {dir}',
        'wait': 'emacsclient +{line}:{col} {file}',
    },
    'mate': {
        'file': 'mate --line {line} {file}',
        'dir': 'mate {dir}',
        'wait': 'mate --wait --line {line} {file}',
    },
    'kate': {
        'file': 'kate --line {line} {file}',
        'dir': 'kate {dir}',
        'wait': 'kate --block --line {line} {file}',
    },
}

# Order used to pick an editor when nothing is configured
DETECT = [
    'code', 'cursor', 'zed', 'zeditor', 'subl', 'codium', 'windsurf', 'clion',
    'idea', 'pycharm', 'goland', 'rustrover', 'mate', 'kate', 'emacsclient',
]
PLACEHOLDER = re.compile(r'\{(file|dir|line|col|url)\}')


def fill(template, values):
    """Split a command template and substitute the placeholders in it.

    A placeholder with no value is removed: `{file}:{line}` becomes `{file}`,
    `+{line}` is dropped, and an argument that is only `{line}` is dropped
    along with the flag before it (`--line {line}`).
    """
    out = []
    for arg in split_cmd(template):
        keys = PLACEHOLDER.findall(arg)
        missing = [k for k in keys if values.get(k) is None]
        if missing:
            if len(missing) == len(keys) and not PLACEHOLDER.sub('', arg).strip(':,'):
                if out and out[-1].startswith('-'):
                    out.pop()
                continue
            for k in missing:
                arg = re.sub(r'[:+,]?\{%s\}' % k, '', arg)
            if not arg.strip('+:,'):
                continue
        out.append(PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), arg))
    return out


class Editor(object):
    def __init__(self, name, spec):
        self.name = name
        self.spec = spec

    def describe(self):
        tmpl = self.spec['file']
        return '%s (%s)' % (self.name, tmpl if isinstance(tmpl, str) else shell_join(tmpl))

    def command(self, path, line=None, col=None, wait=False, isdir=False):
        if isdir:
            tmpl = self.spec.get('dir') or self.spec['file']
            line = col = None
        elif wait:
            tmpl = self.spec.get('wait')
            if not tmpl:
                raise Error('the %s editor has no wait command, add "wait" to its settings in %s'
                            % (self.name, config_file()))
        else:
            tmpl = self.spec['file']
        if line is None:
            col = None
        return fill(tmpl, {'file': path, 'dir': path, 'line': line, 'col': col, 'url': None})


def resolve_editor(choice):
    """Turn a preset name, a command, or a template into an Editor."""
    if isinstance(choice, dict):
        if not choice.get('file'):
            raise Error('the editor settings need a "file" command')
        return Editor('custom', choice)
    words = split_cmd(choice)
    if not words:
        raise Error('the editor command is empty')
    text = choice if isinstance(choice, str) else shell_join(words)
    if text in EDITORS:
        return Editor(text, EDITORS[text])
    if PLACEHOLDER.search(text):
        return Editor('custom', {'file': text})
    prog, base = words[0], os.path.basename(words[0])
    if base in EDITORS and len(words) == 1:
        # A preset editor at a different path, e.g. /opt/zed/bin/zed
        spec = dict((k, shlex.quote(prog) + v[len(base):]) for k, v in EDITORS[base].items())
        return Editor(base, spec)
    return Editor(base, {'file': text + ' {file}', 'dir': text + ' {dir}'})


def find_editor(cfg, override=None):
    choice = override or os.environ.get(ENV + 'EDITOR') or cfg.get('editor')
    if choice:
        return resolve_editor(choice)
    for var in ('VISUAL', 'EDITOR'):
        try:
            words = split_cmd(os.environ.get(var, ''))
        except Error:
            continue
        if words and os.path.basename(words[0]) in EDITORS:
            return resolve_editor(words[0])
    if os.environ.get('TERM_PROGRAM') == 'vscode' and shutil.which('code'):
        return resolve_editor('code')
    for prog in DETECT:
        if shutil.which(prog):
            return resolve_editor(prog)
    return None


def browser_command(cfg, target):
    tmpl = cfg.get('browser')
    if tmpl:
        args = fill(tmpl, {'url': target})
        if '{url}' not in (tmpl if isinstance(tmpl, str) else ' '.join(tmpl)):
            args.append(target)
        return args
    if sys.platform == 'darwin':
        return ['open', target]
    for prog in ('xdg-open', 'wslview'):
        if shutil.which(prog):
            return [prog, target]
    return None


def launch(cmd, sink, wait=False):
    """Run an editor or browser command, relaying its output to sink."""
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as e:
        raise Error('cannot run %s: %s' % (cmd[0], e.strerror))
    if wait:
        relay(p, sink)
        return p.wait()
    # Most editor CLIs hand the file to the running editor and exit right
    # away. If this one keeps running, leave it be.
    try:
        out, _ = p.communicate(timeout=3)
    except subprocess.TimeoutExpired:
        threading.Thread(target=p.communicate, daemon=True).start()
        return 0
    if out:
        sink(out.decode('utf-8', 'replace'))
    return p.returncode
