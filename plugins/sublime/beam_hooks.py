"""Sublime Text plugin for beam.

Pushes a file in the mirror to its remote host when it is saved, and copies it
from the remote when it is opened. Copy this file to the Packages/User
directory. If beam isn't on the PATH that Sublime Text has, set "beam_command"
in the settings to its full path.
"""

import os
import subprocess

import sublime_plugin

# Views that are saving a file that didn't exist before
new_files = set()


def hook(view, event):
    path = view.file_name()
    if not path:
        return
    command = view.settings().get('beam_command', 'beam')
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
