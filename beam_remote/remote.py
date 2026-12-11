#!/usr/bin/env python3
"""The beam command on a remote host.

Sends each command to the local side of the session, over the tunnel that
`beam ssh` set up. This file is copied to the remote by itself, so it can only
use the standard library and nothing else in the package.
"""

import argparse
import json
import os
import posixpath
import re
import shlex
import socket
import sys

NAME = 'beam'
VERSION = '0.1.0'
PROTOCOL = 1
ENV = NAME.upper() + '_'
SYNC_OPTS = ('delete', 'all', 'shallow', 'quiet', 'dry_run')


def warn(msg):
    sys.stderr.write('%s: %s\n' % (NAME, msg))


def die(msg):
    warn(msg)
    sys.exit(1)


def under(path, base):
    """Return path relative to base if it is base or inside it, else None."""
    if path == base:
        return ''
    prefix = base if base.endswith('/') else base + '/'
    if path.startswith(prefix):
        return path[len(prefix):]
    return None


def rebase(path, old, new):
    """Move path from under old to under new, or return None if it isn't under old."""
    rel = under(path, old)
    if rel is None:
        return None
    return posixpath.join(new, rel) if rel else new


def cache_dir():
    base = os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache')
    return os.path.join(base, NAME)


def logical_cwd():
    """The working directory as the shell sees it, without resolving symlinks."""
    pwd = os.environ.get('PWD')
    try:
        if pwd and os.path.isabs(pwd) and os.path.samefile(pwd, '.'):
            return os.path.normpath(pwd)
    except OSError:
        pass
    return os.getcwd()


def logical_abspath(path):
    return os.path.normpath(os.path.join(logical_cwd(), os.path.expanduser(path)))


def session_file():
    return os.path.join(cache_dir(), 'session')


def read_session_file():
    try:
        with open(session_file(), encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def connect_addr(addr, timeout=5):
    if addr.startswith('/'):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(timeout)
        s.connect(addr)
    else:
        s = socket.create_connection(('127.0.0.1', int(addr)), timeout=timeout)
    s.settimeout(None)
    return s


def exchange(sock, req):
    """Relay what the local side prints. Returns the exit code, or None if it was denied."""
    f = sock.makefile('rwb')
    f.write((json.dumps(req) + '\n').encode())
    f.flush()
    for raw in f:
        msg = json.loads(raw.decode('utf-8'))
        if msg.get('denied'):
            return None
        if 'out' in msg:
            sys.stdout.write(msg['out'])
            sys.stdout.flush()
        if 'err' in msg:
            sys.stderr.write(msg['err'])
            sys.stderr.flush()
        if 'exit' in msg:
            return int(msg['exit'])
    die('the connection to the local side was closed')


def request(cmd, **payload):
    candidates = [(os.environ.get(ENV + 'ADDR'), os.environ.get(ENV + 'TOKEN'))]
    saved = read_session_file()
    if saved:
        # A shell from an earlier session (in tmux, say) can still reach the
        # latest one
        latest = (saved.get(ENV + 'ADDR'), saved.get(ENV + 'TOKEN'))
        if latest not in candidates:
            candidates.append(latest)
    reason = 'no session'
    for addr, token in candidates:
        if not addr or not token:
            continue
        try:
            sock = connect_addr(addr)
        except (OSError, ValueError) as e:
            reason = str(e)
            continue
        try:
            code = exchange(sock, dict(payload, cmd=cmd, v=PROTOCOL, token=token))
        except KeyboardInterrupt:
            return 130
        except (OSError, ValueError) as e:
            die('lost the connection to the local side: %s' % e)
        finally:
            sock.close()
        if code is not None:
            return code
        reason = 'not authorized'
    die('cannot reach the %s session (%s), has it ended?' % (NAME, reason))


def map_docker(path):
    """Map a path inside a container to the host, for BEAM_DOCKER_MOUNT=inside:outside."""
    mount = os.environ.get(ENV + 'DOCKER_MOUNT', '')
    if ':' not in mount:
        return path
    inside, outside = mount.split(':', 1)
    return rebase(path, inside.rstrip('/') or '/', outside) or path


def describe(arg):
    path = logical_abspath(arg)
    if os.path.islink(path):
        path = os.path.realpath(path)
    return {'path': map_docker(path), 'exists': os.path.exists(path),
            'isdir': os.path.isdir(path)}


POSITION = re.compile(r'^(.+?):(\d+)(?::(\d+))?:?$')


def parse_position(arg):
    """Split file:line[:col], as printed by compilers and grep -n."""
    if os.path.exists(arg):
        return arg, None, None
    m = POSITION.match(arg)
    if m:
        return m.group(1), int(m.group(2)), int(m.group(3)) if m.group(3) else None
    return arg, None, None


def open_parser():
    ap = argparse.ArgumentParser(prog=NAME + ' open',
                                 description='Open files or directories in your local editor.')
    ap.add_argument('paths', nargs='*', metavar='PATH[:LINE[:COL]]')
    ap.add_argument('-l', '--line', type=int, help='line to go to')
    ap.add_argument('-c', '--col', type=int, help='column to go to')
    ap.add_argument('-w', '--wait', action='store_true',
                    help='wait for the file to be closed, then copy it back (for $EDITOR)')
    return ap


def parse_open(ap, argv):
    """Return the options, and the (path, line, col) of each file to open."""
    line, rest = None, []
    for arg in argv:
        # +N as used by `less` and others when they run $EDITOR
        if re.match(r'^\+\d+$', arg):
            line = int(arg[1:])
        else:
            rest.append(arg)
    args = ap.parse_args(rest)
    line = args.line or line
    items = []
    for p in args.paths or ['.']:
        path, l, c = parse_position(p)
        items.append((path, l or line, c or args.col))
    return args, items


def sync_parser(direction, description):
    ap = argparse.ArgumentParser(prog='%s %s' % (NAME, direction), description=description)
    ap.add_argument('paths', nargs='*', metavar='PATH', help='default: the current directory')
    ap.add_argument('-d', '--delete', action='store_true',
                    help='delete files that are missing from the source')
    ap.add_argument('-a', '--all', action='store_true',
                    help='include files that are normally excluded')
    ap.add_argument('-q', '--quiet', action='store_true', help='less output')
    ap.add_argument('-s', '--shallow', action='store_true',
                    help="don't descend into subdirectories")
    ap.add_argument('-n', '--dry-run', action='store_true', help='show what would be copied')
    return ap


def sync_opts(args):
    return dict((k, getattr(args, k)) for k in SYNC_OPTS)


def cmd_open(argv):
    args, items = parse_open(open_parser(), argv)
    paths = [dict(describe(path), line=l, col=c) for path, l, c in items]
    return request('open', paths=paths, wait=args.wait)


SYNC_HELP = {
    'pull': 'Copy files from the mirror on your machine to this host.',
    'push': 'Copy files from this host into the mirror on your machine.',
}


def cmd_sync(direction, argv):
    args = sync_parser(direction, SYNC_HELP[direction]).parse_args(argv)
    return request(direction, paths=[describe(p) for p in args.paths or ['.']],
                   opts=sync_opts(args))


def cmd_browse(argv):
    if not argv or argv[0] in ('-h', '--help'):
        print('usage: %s browse URL|PATH...\n\n'
              'Open URLs or files in your local browser. Sessions set $BROWSER to this.' % NAME)
        return 0 if argv else 2
    return request('browse', args=[describe(a) if os.path.exists(a) else a for a in argv])


def cmd_status(argv):
    argparse.ArgumentParser(prog=NAME + ' status', description='Show the session.').parse_args(argv)
    return request('status')


def cmd_env(argv):
    if argv:
        print('usage: %s env\n\nPrint exports that attach this shell to the latest session,\n'
              'for shells that were started before it: eval "$(%s env)"' % (NAME, NAME))
        return 0
    saved = read_session_file()
    if not saved:
        die('no %s session has been started on this host' % NAME)
    for key in (ENV + 'ADDR', ENV + 'TOKEN', ENV + 'BIN'):
        if key in saved:
            print('export %s=%s' % (key, shlex.quote(str(saved[key]))))
    return 0


USAGE = '''usage: {name} COMMAND [ARGS]

Work on this host with the editor on your own machine.

  open [PATH[:LINE[:COL]]...]
                    open in your local editor, -w waits (for $EDITOR)
  pull [PATH...]    copy from your machine to this host
  push [PATH...]    copy from this host to your machine
  browse URL|PATH   open in your local browser ($BROWSER is set to this)
  status            show the session
  env               print exports to attach an older shell to the session

Run `{name} COMMAND --help` for the options of a command.

This is the remote side of {name}, so it can't connect to other hosts. For that,
install beam-remote on this host and run it by its full path.'''


COMMANDS = {
    'open': cmd_open,
    'pull': lambda argv: cmd_sync('pull', argv),
    'push': lambda argv: cmd_sync('push', argv),
    'browse': cmd_browse,
    'status': cmd_status,
    'env': cmd_env,
}


def dispatch(argv, commands, usage):
    if not argv or argv[0] in ('-h', '--help', 'help'):
        print(usage)
        return 0 if argv else 2
    if argv[0] in ('-V', '--version'):
        print('%s %s' % (NAME, VERSION))
        return 0
    command = commands.get(argv[0])
    if not command:
        die('unknown command %r, see `%s --help`' % (argv[0], NAME))
    return command(argv[1:])


def main(argv):
    return dispatch(argv, COMMANDS, USAGE.format(name=NAME))


def run():
    sys.exit(main(sys.argv[1:]))


if __name__ == '__main__':
    run()
