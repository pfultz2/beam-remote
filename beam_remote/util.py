import codecs
import os
import posixpath
import shlex
import sys
import threading
import time
import traceback

from .remote import under


class Error(Exception):
    pass


def shell_join(args):
    return ' '.join(shlex.quote(str(a)) for a in args)


def split_cmd(cmd):
    if isinstance(cmd, (list, tuple)):
        return [str(c) for c in cmd]
    try:
        return shlex.split(cmd or '')
    except ValueError as e:
        raise Error('cannot parse command %r: %s' % (cmd, e)) from e


def tilde(path):
    home = os.path.expanduser('~')
    rel = under(path, home)
    if rel is None or home == '/':
        return path
    return posixpath.join('~', rel) if rel else '~'


def relay(p, sink):
    dec = codecs.getincrementaldecoder('utf-8')('replace')
    try:
        while True:
            data = os.read(p.stdout.fileno(), 65536)
            if not data:
                break
            text = dec.decode(data)
            if text:
                sink(text)
    except BaseException:
        p.kill()
        p.wait()
        raise
    finally:
        p.stdout.close()


class Log:
    """Session log. The terminal belongs to the remote shell, so a running
    session writes here instead of printing."""

    def __init__(self, path=None, echo=False):
        self.path = path
        self.echo = echo
        self.lock = threading.Lock()
        self.f = None
        if path:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            try:
                if os.path.getsize(path) > 1 << 20:
                    os.replace(path, path + '.old')
            except OSError:
                pass
            self.f = open(path, 'a', buffering=1, encoding='utf-8')

    def __call__(self, msg):
        msg = msg.rstrip('\n')
        with self.lock:
            if self.f:
                self.f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + msg + '\n')
            if self.echo:
                sys.stdout.write(msg + '\n')
                sys.stdout.flush()

    def exception(self, msg):
        self('%s\n%s' % (msg, traceback.format_exc()))
