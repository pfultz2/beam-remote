import json
import os

from .remote import ENV, NAME, die, warn

DEFAULT_EXCLUDE = [
    '.hg', '.git', '*build/', 'build[0-9]*/', '.tox', '*.co', '*.deb', '*.rpm',
    '*.a1', '*.a2', '*.a4', '*.a5', '*.jpg', '*.jpeg', '*.png', '*.gif', '*.ttf',
    '*.tga', '*.dds', '*.ico', '*.eot', '*.pdf', '*.swf', '*.jar', '*.zip',
    '*.dll', '*.obj', '*.o', '*.a', '*.lib', '*.so', '*.so.*', '*.dylib',
    '*.onnx', '.cache/',
]

DEFAULTS = {
    'editor': None,
    'browser': None,
    'set_browser': True,
    'mirror': '~/remote',
    'mounts': {},
    'exclude': DEFAULT_EXCLUDE,
    'watch_interval': 1.0,
    'socket': False,
    'port': None,
    'rmate': False,
    'remote_bin': None,
    'remote_env': {},
    'ssh': 'ssh',
    'et': 'et',
    'mosh': 'mosh',
    'wrapper': [],
}


def config_home():
    return os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config')


def config_file():
    if os.environ.get(ENV + 'CONFIG'):
        return os.environ[ENV + 'CONFIG']
    return os.path.join(config_home(), NAME, 'config.json')


def load_config():
    cfg = dict(DEFAULTS)
    path = config_file()
    if os.path.exists(path):
        try:
            with open(path, encoding='utf-8') as f:
                user = json.load(f)
        except (OSError, ValueError) as e:
            die('cannot read %s: %s' % (path, e))
        if not isinstance(user, dict):
            die('%s should contain a JSON object' % path)
        unknown = sorted(set(user) - set(DEFAULTS))
        if unknown:
            warn('ignoring unknown settings in %s: %s' % (path, ', '.join(unknown)))
        cfg.update(user)
    return cfg
