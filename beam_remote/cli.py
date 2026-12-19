import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import webbrowser

from . import plugin
from .config import config_file, load_config
from .connect import cmd_connect, shared_ssh
from .editor import browser_command, find_editor
from .mirror import Mirror
from .remote import COMMANDS as SESSION_COMMANDS
from .remote import (ENV, NAME, cmd_env, die, dispatch, logical_abspath, logical_cwd, open_parser,
                     parse_open, read_session_file, sync_opts, sync_parser, warn)
from .rsync import Rsync
from .util import Error, Log, shell_join, split_cmd, tilde
from .watch import Watcher


def in_session():
    return bool(os.environ.get(ENV + 'ADDR'))


def attach_hint():
    if read_session_file() and not in_session():
        return '\nthis shell is not attached to a %s session, run: eval "$(%s env)"' % (NAME, NAME)
    return ''


def add_local_option(ap):
    # main() looks for this before the command runs
    ap.add_argument('--local', action='store_true', help='ignore the session')
    return ap


def cmd_open(argv):
    args, items = parse_open(add_local_option(open_parser()), argv)
    editor = find_editor(load_config())
    if not editor:
        die('no editor found, set "editor" in %s%s' % (config_file(), attach_hint()))
    code = 0
    for path, l, c in items:
        cmd = editor.command(os.path.abspath(path), l, c, wait=args.wait,
                             isdir=os.path.isdir(path))
        code = subprocess.call(cmd) or code
    return code


SYNC_HELP = {
    'pull': 'Copy files from the remote host into the mirror.',
    'push': 'Copy files from the mirror to the remote host.',
}


def cmd_sync(direction, argv):
    args = add_local_option(sync_parser(direction, SYNC_HELP[direction])).parse_args(argv)
    opts = sync_opts(args)
    cfg = load_config()
    mirror = Mirror(cfg)
    rsync = Rsync(cfg)
    code = 0
    for p in args.paths or ['.']:
        lpath = logical_abspath(p)
        host, rpath = mirror.locate(lpath)
        if not host:
            die('%s is not in the mirror (%s) or a mount%s'
                % (tilde(lpath), tilde(mirror.root), attach_hint()))
        if mirror.is_mount(host):
            print('%s is mounted, nothing to sync' % host)
            continue
        if direction == 'pull':
            if os.path.exists(lpath):
                isdir = os.path.isdir(lpath)
            else:
                isdir = rsync.isdir(host, rpath)
            code = rsync.pull(host, rpath, lpath, isdir, **opts) or code
        else:
            if not os.path.exists(lpath):
                die('%s does not exist' % tilde(lpath))
            code = rsync.push(host, rpath, lpath, os.path.isdir(lpath), **opts) or code
    return code


def cmd_browse(argv):
    argv = [a for a in argv if a != '--local']
    if not argv or argv[0] in ('-h', '--help'):
        print('usage: %s browse [--local] URL|PATH...\n\n'
              'Open URLs or files in your browser.' % NAME)
        return 0 if argv else 2
    cfg = load_config()
    code = 0
    for target in argv:
        cmd = browser_command(cfg, target)
        if cmd:
            code = subprocess.call(cmd) or code
        elif not webbrowser.open(target):
            die('no browser found')
    return code


def cmd_status(argv):
    ap = argparse.ArgumentParser(prog=NAME + ' status', description='Show the local settings.')
    add_local_option(ap).parse_args(argv)
    cfg = load_config()
    path = config_file()
    try:
        editor = find_editor(cfg)
    except Error as e:
        editor = None
        warn(str(e))
    mirror = Mirror(cfg)
    rsync = shutil.which('rsync')
    print('config    %s%s' % (tilde(path), '' if os.path.exists(path) else ' (not found)'))
    print('editor    %s' % (editor.describe() if editor else 'none found'))
    print('mirror    %s' % tilde(mirror.root))
    for host, (local, remote) in sorted(mirror.mounts.items()):
        print('mount     %s -> %s:%s' % (tilde(local), host, remote))
    print('rsync     %s' % (rsync or 'not found'))
    if read_session_file():
        print('this host has been a %s remote, run `eval "$(%s env)"` to attach a shell'
              % (NAME, NAME))
    return 0


def cmd_watch(argv):
    ap = argparse.ArgumentParser(
        prog=NAME + ' watch',
        description='Push files under PATH to the remote as they are saved, until interrupted. '
                    'This is for editors without a plugin that runs `%s hook`.' % NAME)
    ap.add_argument('path', nargs='?', default='.')
    ap.add_argument('-i', '--interval', type=float, help='seconds between checks')
    args = ap.parse_args(argv)
    cfg = load_config()
    mirror = Mirror(cfg)
    lpath = logical_abspath(args.path)
    host, rpath = mirror.locate(lpath)
    if not host:
        die('%s is not in the mirror (%s)' % (tilde(lpath), tilde(mirror.root)))
    if mirror.is_mount(host):
        die('%s is mounted, nothing to push' % host)
    interval = args.interval or float(cfg.get('watch_interval') or 1.0)
    watcher = Watcher(Rsync(cfg), mirror.host_root(host), host, lpath, cfg['exclude'],
                      Log(echo=True))
    print('pushing changes in %s to %s:%s, ctrl-c to stop' % (tilde(lpath), host, rpath))
    try:
        while True:
            time.sleep(interval)
            watcher.poll()
    except KeyboardInterrupt:
        watcher.poll(force=True)
    return 0


def cmd_hook(argv):
    ap = argparse.ArgumentParser(
        prog=NAME + ' hook',
        usage='%(prog)s EVENT FILE\n       %(prog)s --install|--uninstall EDITOR',
        description='Sync one file, for editor plugins to call. Files outside the mirror are '
                    'ignored, so it can be called for every file.')
    ap.add_argument('event', nargs='?', choices=['open', 'save', 'create'],
                    help='open: the file was opened, copy it from the remote unless the mirror '
                         'copy is newer. save: it was saved, push it unless the remote copy is '
                         'newer. create: a new file was saved, push it unless the remote has '
                         'that file already.')
    ap.add_argument('path', nargs='?', metavar='FILE')
    editors = sorted(plugin.LINKS)
    group = ap.add_mutually_exclusive_group()
    group.add_argument('--install', choices=editors,
                       help='link the plugin for this editor into its plugin directory')
    group.add_argument('--uninstall', choices=editors, help='remove that link')
    args = ap.parse_args(argv)
    if args.install:
        return plugin.install(args.install)
    if args.uninstall:
        return plugin.uninstall(args.uninstall)
    if not args.path:
        ap.error('EVENT and FILE are required')
    cfg = load_config()
    mirror = Mirror(cfg)
    lpath = logical_abspath(args.path)
    host, rpath = mirror.locate(lpath)
    if not host or mirror.is_mount(host):
        return 0
    # The editor plugin waits for this, so a connection that has stalled must not hang it.
    # It is longer than the ConnectTimeout of shared_ssh, so that ssh reports a failed connect.
    # rsync can take half as long again to notice.
    rsync = Rsync(cfg, ssh=shared_ssh(cfg, host), timeout=20)
    if args.event == 'open':
        return rsync.pull(host, rpath, lpath, False, quiet=True, update=True)
    new = args.event == 'create'
    rc, skipped, out = rsync.push_files(host, mirror.host_root(host), [lpath], new=new)
    if rc:
        sys.stderr.write(out)
        return rc
    if skipped:
        reason = '%s has that file already' if new else 'the copy on %s is newer'
        die('%s was not pushed, %s' % (tilde(lpath), reason % host))
    return 0


def cmd_clangd(argv):
    """Run clangd on the remote host, mapping mirror paths to remote ones.

    Point your editor's clangd command at `beam clangd [clangd args...]`.
    A clangd.json in the project can set "command" and a docker "image".
    """
    if argv[:1] in (['-h'], ['--help']):
        print('usage: %s clangd [CLANGD COMMAND...]\n\n%s' % (NAME, cmd_clangd.__doc__))
        return 0
    cfg = load_config()
    mirror = Mirror(cfg)
    root = logical_cwd()
    host, rpath = mirror.locate(root)
    conf = {}
    conf_path = os.path.join(root, 'clangd.json')
    if os.path.exists(conf_path):
        with open(conf_path, encoding='utf-8') as f:
            conf = json.load(f)
    command = argv or split_cmd(conf.get('command') or ['clangd'])
    image = conf.get('image')
    if host:
        if image:
            mappings = [(root, '/data')]
            docker = 'docker run -i --rm -u "$(id -u)" -v %s -w /data %s ' % (
                shlex.quote(rpath + ':/data'), shlex.quote(image))
        else:
            mappings = [(root, rpath)] + mirror.path_map(host)
            docker = ''
        mapping = ','.join('%s=%s' % m for m in mappings)
        remote = 'cd %s && exec %s%s' % (shlex.quote(rpath), docker,
                                         shell_join(command + ['--path-mappings=' + mapping]))
        cmd = split_cmd(cfg['ssh']) + [host, remote]
    elif image:
        cmd = ['docker', 'run', '-i', '--rm', '-u', str(os.getuid()), '-v', root + ':/data',
               '-w', '/data', image] + command + ['--path-mappings=%s=/data' % root]
    else:
        cmd = command
    sys.stderr.write(shell_join(cmd) + '\n')
    sys.stderr.flush()
    try:
        os.execvp(cmd[0], cmd)
    except OSError as e:
        die('cannot run %s: %s' % (cmd[0], e.strerror))


USAGE = '''usage: {name} COMMAND [ARGS]

Work on remote hosts with your local editor.

On your machine:
  ssh [HOST]        connect with ssh
  et [HOST]         connect with Eternal Terminal
  mosh [HOST]       connect with mosh, with the tunnel over et
  pull [PATH...]    copy from the remote host into the mirror
  push [PATH...]    copy from the mirror to the remote host
  hook EVENT FILE   sync a file that was opened or saved, for editor plugins
  watch [PATH]      push files to the remote host as they are saved
  clangd [CMD...]   run clangd on the remote host with path mappings
  status            show the editor, mirror and mounts

On the remote host, in a {name} session:
  open [PATH[:LINE[:COL]]...]
                    open in your local editor, -w waits (for $EDITOR)
  pull [PATH...]    copy from your machine to the remote host
  push [PATH...]    copy from the remote host to your machine
  browse URL|PATH   open in your local browser ($BROWSER is set to this)
  status            show the session
  env               print exports to attach an older shell to the session

HOST defaults to the host of the mirror directory you are in, so running
`{name} ssh` from ~/remote/HOST/path starts in /path on HOST.

Settings: {config}
Run `{name} COMMAND --help` for the options of a command.'''


COMMANDS = {
    'ssh': lambda argv: cmd_connect('ssh', argv),
    'et': lambda argv: cmd_connect('et', argv),
    'mosh': lambda argv: cmd_connect('mosh', argv),
    'open': cmd_open,
    'pull': lambda argv: cmd_sync('pull', argv),
    'push': lambda argv: cmd_sync('push', argv),
    'browse': cmd_browse,
    'status': cmd_status,
    'env': cmd_env,
    'hook': cmd_hook,
    'watch': cmd_watch,
    'clangd': cmd_clangd,
}


def main(argv):
    commands = COMMANDS
    if in_session() and '--local' not in argv:
        # beam can be installed on the remote host too
        commands = dict(COMMANDS, **SESSION_COMMANDS)
    try:
        return dispatch(argv, commands, USAGE.format(name=NAME, config=tilde(config_file())))
    except Error as e:
        die(str(e))


def run():
    sys.exit(main(sys.argv[1:]))
