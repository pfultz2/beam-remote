import importlib.util
import os
import sys
import types

import pytest

PLUGIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      'plugins', 'sublime', 'beam_hooks.py')


class View:
    def __init__(self, path, command):
        self.path = path
        self.command = command
        self.status = {}

    def file_name(self):
        return self.path

    def settings(self):
        return {'beam_command': self.command}

    def id(self):
        return 1

    def set_status(self, key, text):
        self.status[key] = text

    def erase_status(self, key):
        self.status.pop(key, None)


@pytest.fixture
def listener(monkeypatch):
    """The plugin's listener, loaded with a stand-in for Sublime Text's own module."""
    fake = types.ModuleType('sublime_plugin')
    fake.EventListener = object
    monkeypatch.setitem(sys.modules, 'sublime_plugin', fake)
    spec = importlib.util.spec_from_file_location('beam_hooks', PLUGIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.BeamListener()


def test_events(listener, tmp_path, write_script):
    log = tmp_path / 'log'
    path = tmp_path / 'a.txt'
    view = View(str(path), write_script(tmp_path / 'beam', '#!/bin/sh\necho "$@" >> %s\n' % log))
    listener.on_load_async(view)
    listener.on_pre_save(view)
    path.write_text('x')
    listener.on_post_save_async(view)
    listener.on_pre_save(view)
    listener.on_post_save_async(view)
    assert log.read_text() == 'hook open {0}\nhook create {0}\nhook save {0}\n'.format(path)
    assert not view.status


def test_unsaved_buffer_is_ignored(listener):
    view = View(None, '/nothing')
    listener.on_load_async(view)
    listener.on_pre_save(view)
    listener.on_post_save_async(view)
    assert not view.status


def test_failed_push_stays_in_the_status_bar(listener, tmp_path, write_script, capsys):
    command = tmp_path / 'beam'
    view = View(str(tmp_path / 'a.txt'), str(command))
    listener.on_post_save_async(view)
    assert 'cannot run' in capsys.readouterr().out
    assert 'not pushed' in view.status['beam']

    write_script(command, '#!/bin/sh\necho newer >&2\n[ "$2" = open ]\n')
    listener.on_load_async(view)
    assert 'not pushed' in view.status['beam']
    listener.on_post_save_async(view)
    assert 'newer' in capsys.readouterr().out
    assert 'not pushed' in view.status['beam']

    write_script(command, '#!/bin/sh\n')
    listener.on_post_save_async(view)
    assert not view.status
