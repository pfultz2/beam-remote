import json

import pytest

from beam_remote.config import DEFAULTS, config_file, load_config


def write_config(home, text):
    path = home / '.config' / 'beam' / 'config.json'
    path.parent.mkdir(parents=True)
    path.write_bytes(text.encode('utf-8'))


def test_defaults():
    assert load_config() == DEFAULTS


def test_settings_override_defaults(home):
    write_config(home, json.dumps({'editor': 'zed', 'watch': False}))
    cfg = load_config()
    assert cfg['editor'] == 'zed'
    assert cfg['watch'] is False
    assert cfg['mirror'] == DEFAULTS['mirror']


def test_config_is_utf8(home):
    write_config(home, '{"mirror": "~/rémote"}')
    assert load_config()['mirror'] == '~/rémote'


def test_unknown_settings_are_reported(home, capsys):
    write_config(home, '{"editr": "zed"}')
    load_config()
    assert 'ignoring unknown settings' in capsys.readouterr().err


@pytest.mark.parametrize('text', ['{', '[]'])
def test_invalid_config(home, text):
    write_config(home, text)
    with pytest.raises(SystemExit):
        load_config()


def test_config_file_location(home, monkeypatch):
    assert config_file() == str(home / '.config/beam/config.json')
    monkeypatch.setenv('XDG_CONFIG_HOME', '/xdg')
    assert config_file() == '/xdg/beam/config.json'
    monkeypatch.setenv('BEAM_CONFIG', '/other.json')
    assert config_file() == '/other.json'
