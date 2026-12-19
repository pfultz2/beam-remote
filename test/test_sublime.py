import importlib.util
import json
import os
import sys
import threading
import types

import pytest

from beam_remote import cli
from beam_remote.plugin import SOURCE

PACKAGE = os.path.join(SOURCE, 'sublime')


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


class Window:
    def __init__(self, folders=(), view=None):
        self.dirs = list(folders)
        self.view = view
        self.commands = []

    def folders(self):
        return self.dirs

    def active_view(self):
        return self.view

    def run_command(self, name, args):
        self.commands.append((name, args))


class WindowCommand:
    def __init__(self, window):
        self.window = window


@pytest.fixture
def plugin(monkeypatch):
    """The plugin, loaded with stand-ins for Sublime Text's own modules."""
    sublime = types.ModuleType('sublime')
    messages = []
    sublime.messages = messages
    sublime.status_message = messages.append
    sublime.load_settings = lambda name: {'beam_command': '/preferences/beam'}
    sublime_plugin = types.ModuleType('sublime_plugin')
    sublime_plugin.EventListener = object
    sublime_plugin.WindowCommand = WindowCommand
    monkeypatch.setitem(sys.modules, 'sublime', sublime)
    monkeypatch.setitem(sys.modules, 'sublime_plugin', sublime_plugin)
    spec = importlib.util.spec_from_file_location('beam_hooks',
                                                  os.path.join(PACKAGE, 'beam_hooks.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def listener(plugin):
    return plugin.BeamListener()


@pytest.fixture
def packages(home):
    base = '.config/sublime-text'
    if sys.platform == 'darwin':
        base = 'Library/Application Support/Sublime Text'
    path = home / base / 'Packages'
    path.mkdir(parents=True)
    return path


@pytest.fixture
def log(tmp_path):
    return tmp_path / 'log'


@pytest.fixture
def view(tmp_path, log, write_script):
    """A view of a.txt, with a beam command that only logs its arguments."""
    command = write_script(tmp_path / 'beam', '#!/bin/sh\necho "$@" >> %s\n' % log)
    return View(str(tmp_path / 'a.txt'), command)


def run_hooks(plugin):
    """Run the hooks that are queued, in place of the plugin's thread."""
    plugin.jobs.put(None)
    plugin.worker()


def test_events(plugin, listener, view, log):
    listener.on_load_async(view)
    listener.on_pre_save(view)
    with open(view.path, 'w', encoding='utf-8'):
        pass
    listener.on_post_save_async(view)
    listener.on_pre_save(view)
    listener.on_post_save_async(view)
    assert not log.exists()
    run_hooks(plugin)
    assert log.read_text() == 'hook open {0}\nhook create {0}\nhook save {0}\n'.format(view.path)
    assert not view.status


def test_unsaved_buffer_is_ignored(plugin, listener):
    view = View(None, '/nothing')
    listener.on_load_async(view)
    listener.on_pre_save(view)
    listener.on_post_save_async(view)
    assert plugin.jobs.empty()


def test_failed_push_stays_in_the_status_bar(plugin, listener, tmp_path, write_script, capsys):
    command = tmp_path / 'beam'
    view = View(str(tmp_path / 'a.txt'), str(command))
    listener.on_post_save_async(view)
    run_hooks(plugin)
    assert 'cannot run' in capsys.readouterr().out
    assert 'not pushed' in view.status['beam']

    write_script(command, '#!/bin/sh\necho newer >&2\n[ "$2" = open ]\n')
    listener.on_load_async(view)
    run_hooks(plugin)
    assert 'not pushed' in view.status['beam']
    listener.on_post_save_async(view)
    run_hooks(plugin)
    assert 'newer' in capsys.readouterr().out
    assert 'not pushed' in view.status['beam']

    write_script(command, '#!/bin/sh\n')
    listener.on_post_save_async(view)
    run_hooks(plugin)
    assert not view.status


def test_hooks_run_on_a_thread_until_the_plugin_is_unloaded(plugin, listener, view, log):
    before = set(threading.enumerate())
    plugin.plugin_loaded()
    (thread,) = set(threading.enumerate()) - before
    listener.on_load_async(view)
    listener.on_post_save_async(view)
    plugin.plugin_unloaded()
    thread.join(30)
    assert not thread.is_alive()
    assert log.read_text() == 'hook open {0}\nhook save {0}\n'.format(view.path)


def test_an_error_in_a_hook_does_not_stop_the_next_ones(plugin, listener, view, log, capsys):
    broken = View(view.path, view.command)
    broken.erase_status = None
    listener.on_post_save_async(broken)
    listener.on_post_save_async(view)
    run_hooks(plugin)
    assert 'TypeError' in capsys.readouterr().err
    assert log.read_text() == 'hook save {0}\nhook save {0}\n'.format(view.path)


def test_pull_and_push_the_folders_of_the_window(plugin):
    window = Window(['/a', '/b'], View('/a/x.txt', '/bin/beam'))
    plugin.BeamPullCommand(window).run()
    plugin.BeamPushCommand(window).run()
    assert window.commands == [('exec', {'cmd': ['/bin/beam', 'pull', '/a', '/b']}),
                               ('exec', {'cmd': ['/bin/beam', 'push', '/a', '/b']})]


def test_pull_and_push_without_a_file_or_folder(plugin):
    window = Window(['/a'])
    plugin.BeamPullCommand(window).run()
    assert window.commands == [('exec', {'cmd': ['/preferences/beam', 'pull', '/a']})]

    window = Window(view=View('/a/x.txt', 'beam'))
    plugin.BeamPushCommand(window).run()
    assert window.commands == [('exec', {'cmd': ['beam', 'push', '/a/x.txt']})]

    window = Window(view=View(None, 'beam'))
    plugin.BeamPushCommand(window).run()
    assert not window.commands
    assert plugin.sublime.messages == ['beam: no folder or file to push']


def test_palette_commands_are_defined(plugin):
    with open(os.path.join(PACKAGE, 'Beam.sublime-commands'), encoding='utf-8') as f:
        entries = json.load(f)
    assert [e['caption'] for e in entries] == ['Beam: pull', 'Beam: push']
    for entry in entries:
        name = ''.join(word.title() for word in entry['command'].split('_')) + 'Command'
        assert hasattr(plugin, name)


def test_install_and_uninstall(packages, capsys):
    link = packages / 'Beam'
    os.symlink('/nothing', str(link))
    for _ in range(2):
        assert cli.main(['hook', '--install', 'sublime']) == 0
        for name in ('.python-version', 'Beam.sublime-commands', 'beam_hooks.py'):
            assert (link / name).exists()
    assert cli.main(['hook', '--uninstall', 'sublime']) == 0
    assert not os.path.lexists(str(link))
    assert os.path.exists(os.path.join(PACKAGE, 'beam_hooks.py'))
    capsys.readouterr()
    assert cli.main(['hook', '--uninstall', 'sublime']) == 0
    assert capsys.readouterr().out == 'the sublime plugin is not installed\n'


def test_install_without_sublime_text(capsys):
    with pytest.raises(SystemExit):
        cli.main(['hook', '--install', 'sublime'])
    assert 'Sublime Text is not set up' in capsys.readouterr().err


def test_a_directory_is_not_replaced_or_removed(packages, capsys):
    (packages / 'Beam').mkdir()
    for option in ('--install', '--uninstall'):
        with pytest.raises(SystemExit):
            cli.main(['hook', option, 'sublime'])
        assert 'is not a link' in capsys.readouterr().err
    assert (packages / 'Beam').is_dir() and not (packages / 'Beam').is_symlink()
