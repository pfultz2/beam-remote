"""Sublime Text plugin for beam, installed with `beam hook --install sublime`."""

import os
import queue
import subprocess
import threading
import traceback

import sublime
import sublime_plugin

# Views that are saving a file that didn't exist before
new_files = set()

# Hooks run on a thread of their own, one at a time. Sublime Text runs the async callbacks of
# every plugin on one thread, which would be held up while a hook waits for ssh.
jobs = queue.Queue()


def beam_command(view):
    settings = view.settings() if view else sublime.load_settings('Preferences.sublime-settings')
    return settings.get('beam_command', 'beam')


def hook(view, event):
    path = view.file_name()
    if path:
        jobs.put((view, event, path, beam_command(view)))


def worker():
    while True:
        job = jobs.get()
        if job is None:
            return
        # If the thread ended on an error, later saves would not be pushed, with nothing to show it
        try:
            run_hook(*job)
        except Exception:
            traceback.print_exc()


def plugin_loaded():
    threading.Thread(target=worker, daemon=True).start()


def plugin_unloaded():
    jobs.put(None)


def run_hook(view, event, path, command):
    try:
        p = subprocess.Popen([command, 'hook', event, path], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = p.communicate()[0].decode('utf-8', 'replace').strip()
        failed = p.returncode != 0
    except OSError as e:
        out, failed = 'cannot run %s: %s' % (command, e), True
    if out:
        print('beam hook %s %s:\n%s' % (event, path, out))
    if event == 'open':
        return
    # A failed push stays in the status bar until the next one works
    if failed:
        view.set_status('beam', 'beam: not pushed, see the console')
    else:
        view.erase_status('beam')


def sync(window, direction):
    view = window.active_view()
    paths = window.folders()
    if not paths and view and view.file_name():
        paths = [view.file_name()]
    if not paths:
        sublime.status_message('beam: no folder or file to %s' % direction)
        return
    # exec is the command that runs build systems, so the output goes to the build panel
    window.run_command('exec', {'cmd': [beam_command(view), direction] + paths})


class BeamListener(sublime_plugin.EventListener):
    def on_load_async(self, view):
        hook(view, 'open')

    def on_pre_save(self, view):
        if not os.path.exists(view.file_name() or ''):
            new_files.add(view.id())

    def on_post_save_async(self, view):
        new = view.id() in new_files
        new_files.discard(view.id())
        hook(view, 'create' if new else 'save')


class BeamPullCommand(sublime_plugin.WindowCommand):
    def run(self):
        sync(self.window, 'pull')


class BeamPushCommand(sublime_plugin.WindowCommand):
    def run(self):
        sync(self.window, 'push')
