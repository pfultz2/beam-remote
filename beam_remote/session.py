import base64
import hashlib
import hmac
import json
import os
import pkgutil
import re
import secrets
import socket
import socketserver
import threading
import zlib

from .config import config_file
from .editor import browser_command, launch
from .remote import ENV, NAME, PROTOCOL, SYNC_OPTS
from .rsync import Rsync
from .util import Error, shell_join, tilde
from .watch import Watcher

# Runs the bootstrap with python3, or falls back to a plain shell without it.
# Arguments: $1 bootstrap, $2 directory, then the bootstrap's own arguments.
SH_WRAPPER = (
    'command -v python3 >/dev/null 2>&1 && exec python3 -c '
    '"import base64,sys,zlib;exec(zlib.decompress(base64.b64decode(sys.argv[1])))" "$@"; '
    'echo "%s: python3 not found on this host, starting a plain shell" >&2; '
    'cd "$2" 2>/dev/null; exec "${SHELL:-/bin/sh}" -il'
) % NAME

# sshd leaves the forwarded socket($3) behind when the connection closes. This
# goes in front of SH_WRAPPER, where $$ is the process that becomes the login
# shell. It is a new sh so that `ps` doesn't show the bootstrap's arguments.
SOCKET_CLEANUP = (
    'sh -c "trap \'\' HUP TSTP; trap \'rm -f $3\' EXIT; trap exit TERM; '
    'while kill -0 $$; do sleep 5; done" </dev/null >/dev/null 2>&1 & '
)


class ClientGone(Exception):
    pass


class Reply(object):
    def __init__(self, wfile):
        self.wfile = wfile

    def send(self, **msg):
        try:
            self.wfile.write((json.dumps(msg) + '\n').encode())
            self.wfile.flush()
        except OSError:
            raise ClientGone()

    def out(self, text):
        self.send(out=text)

    def err(self, text):
        self.send(err=text)


class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True
    log = None

    def handle_error(self, request, client_address):
        if self.log:
            self.log.exception('request failed')


def source(name):
    return pkgutil.get_data(__package__, name)


class Session(object):
    """Serves requests from the helper running on the remote host."""

    def __init__(self, cfg, mirror, host, editor, log, ssh, transport, watch=True):
        self.cfg = cfg
        self.mirror = mirror
        self.host = host
        self.editor = editor
        self.log = log
        self.transport = transport
        self.key = secrets.token_hex(16)    # one-time key for the bootstrap
        self.token = secrets.token_hex(16)  # authenticates the helper's requests
        self.started = False
        self.lock = threading.Lock()
        self.script = source('remote.py')
        self.script_sha = hashlib.sha256(self.script).hexdigest()
        self.rsync = Rsync(cfg, ssh=ssh)
        self.watcher = None
        if watch and not mirror.is_mount(host):
            self.watcher = Watcher(self.rsync, mirror.host_root(host), host, cfg['exclude'],
                                   float(cfg.get('watch_interval') or 1.0), log)
        self.sync_lock = self.watcher.lock if self.watcher else threading.RLock()
        self.server = None

    def start(self):
        session = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                session.handle(self.connection, self.rfile, self.wfile)

        self.server = Server(('127.0.0.1', 0), Handler)
        self.server.log = self.log
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        if self.watcher:
            self.watcher.start()
        return self.server.server_address[1]

    def stop(self):
        if self.watcher:
            self.watcher.stop()
        if self.server:
            self.server.shutdown()
            self.server.server_close()

    def remote_env(self, rmate):
        env = {}
        if self.cfg.get('set_browser'):
            env['BROWSER'] = '$%sBIN/%s browse' % (ENV, NAME)
        if rmate:
            env['RMATE_PORT'] = str(rmate[0])
        env.update(dict((str(k), str(v)) for k, v in (self.cfg.get('remote_env') or {}).items()))
        return env

    def bootstrap(self, addr, cwd, wait, rmate):
        code = re.sub(r'(?m)^#.*\n', '', source('bootstrap.py').decode())
        code = zlib.compress(code.replace('@NAME@', NAME).encode(), 9)
        wrapper = SH_WRAPPER
        if str(addr).startswith('/'):
            wrapper = SOCKET_CLEANUP + wrapper
        return ['sh', '-c', wrapper, NAME, base64.b64encode(code).decode(), cwd or '',
                str(addr), self.key, self.script_sha, self.cfg.get('remote_bin') or '',
                json.dumps(self.remote_env(rmate), separators=(',', ':')), str(wait)]

    def sign(self, *parts):
        return hmac.new(self.key.encode(), ':'.join(parts).encode(), hashlib.sha256).hexdigest()

    def hello(self, req):
        nonce = str(req.get('nonce', ''))
        with self.lock:
            if self.started:
                return {'error': 'this session was already started'}
            if not nonce or not hmac.compare_digest(str(req.get('proof', '')),
                                                    self.sign('client', nonce)):
                self.log('rejected a bootstrap with a bad key')
                return {'error': 'bad key'}
            self.started = True
        self.log('remote shell started%s' % (', sent helper' if req.get('script') else ''))
        resp = {'proof': self.sign('server', nonce), 'token': self.token}
        if req.get('script'):
            resp['script'] = self.script.decode('utf-8')
        return resp

    def handle(self, conn, rfile, wfile):
        conn.settimeout(30)
        try:
            line = rfile.readline(1 << 20)
        except OSError:
            return
        conn.settimeout(None)
        try:
            req = json.loads(line.decode('utf-8'))
        except ValueError:
            return
        if not isinstance(req, dict):
            return
        cmd = str(req.get('cmd'))
        if cmd == 'hello':
            try:
                wfile.write((json.dumps(self.hello(req)) + '\n').encode())
            except OSError:
                pass
            return
        reply = Reply(wfile)
        try:
            if not hmac.compare_digest(str(req.get('token', '')), self.token):
                self.log('rejected %s with a bad token' % cmd)
                reply.send(denied=True)
                reply.send(exit=1)
                return
            if req.get('v') != PROTOCOL:
                reply.err('%s: the helper speaks protocol %s but the local side speaks %s, '
                          'reconnect to update it\n' % (NAME, req.get('v'), PROTOCOL))
                reply.send(exit=1)
                return
            handler = getattr(self, 'do_' + cmd, None)
            if not handler:
                reply.err('%s: unknown request %s\n' % (NAME, cmd))
                reply.send(exit=1)
                return
            paths = [p.get('path', '') for p in req.get('paths') or [] if isinstance(p, dict)]
            self.log('%s %s' % (cmd, ' '.join(paths)))
            try:
                code = handler(req, reply)
            except Error as e:
                self.log('%s failed: %s' % (cmd, e))
                reply.err('%s: %s\n' % (NAME, e))
                code = 1
            reply.send(exit=code or 0)
        except ClientGone:
            self.log('%s: the remote side hung up' % cmd)

    def fetch(self, local, item, reply, update=False):
        """Bring the remote copy of a path into the mirror before opening it."""
        isdir = bool(item.get('isdir'))
        if self.mirror.is_mount(self.host):
            return
        if not item.get('exists'):
            os.makedirs(local if isdir else os.path.dirname(local), exist_ok=True)
            return
        # Show progress only for the first copy of a directory
        quiet = not isdir or os.path.isdir(local)
        with self.sync_lock:
            rc = self.rsync.pull(self.host, item['path'], local, isdir, quiet=quiet,
                                 update=update, sink=reply.out)
            if self.watcher:
                self.watcher.refresh(local)
        if rc:
            raise Error('could not copy %s from %s (rsync exit %d)' % (item['path'], self.host, rc))

    def do_open(self, req, reply):
        if not self.editor:
            raise Error('no editor found on %s, set "editor" in %s'
                        % (socket.gethostname(), config_file()))
        wait = bool(req.get('wait'))
        code = 0
        for item in req.get('paths') or []:
            local = self.mirror.local_path(self.host, item['path'])
            isdir = bool(item.get('isdir'))
            if wait and isdir:
                raise Error('cannot wait on a directory')
            # A newer local copy has edits that haven't been pushed yet, keep it
            self.fetch(local, item, reply, update=True)
            if self.watcher:
                self.watcher.add(local)
            cmd = self.editor.command(local, item.get('line'), item.get('col'), wait=wait,
                                      isdir=isdir)
            self.log('  ' + shell_join(cmd))
            code = launch(cmd, reply.out, wait=wait) or code
            if wait and not self.mirror.is_mount(self.host) and os.path.exists(local):
                with self.sync_lock:
                    rc = self.rsync.push(self.host, item['path'], local, False, quiet=True,
                                         sink=reply.out)
                    if self.watcher:
                        self.watcher.refresh(local)
                if rc:
                    raise Error('could not copy %s back to %s (rsync exit %d)'
                                % (item['path'], self.host, rc))
        return code

    def do_pull(self, req, reply):
        """The remote side pulls: copy the mirror's version to the remote."""
        return self.transfer(req, reply, to_remote=True)

    def do_push(self, req, reply):
        """The remote side pushes: copy the remote's version into the mirror."""
        return self.transfer(req, reply, to_remote=False)

    def transfer(self, req, reply, to_remote):
        if self.mirror.is_mount(self.host):
            reply.out('%s is mounted at %s, nothing to sync\n'
                      % (self.host, tilde(self.mirror.host_root(self.host))))
            return 0
        given = req.get('opts') or {}
        opts = dict((k, bool(given.get(k))) for k in SYNC_OPTS)
        code = 0
        for item in req.get('paths') or []:
            local = self.mirror.local_path(self.host, item['path'])
            with self.sync_lock:
                if to_remote:
                    if not os.path.exists(local):
                        reply.err('%s: %s is not in the mirror\n' % (NAME, item['path']))
                        code = 1
                        continue
                    rc = self.rsync.push(self.host, item['path'], local, os.path.isdir(local),
                                         sink=reply.out, **opts)
                else:
                    if not item.get('exists'):
                        reply.err('%s: %s does not exist\n' % (NAME, item['path']))
                        code = 1
                        continue
                    rc = self.rsync.pull(self.host, item['path'], local, bool(item.get('isdir')),
                                         sink=reply.out, **opts)
                    if self.watcher:
                        self.watcher.refresh(local)
            code = rc or code
        return code

    def do_browse(self, req, reply):
        code = 0
        for item in req.get('args') or []:
            if isinstance(item, dict):
                target = self.mirror.local_path(self.host, item['path'])
                self.fetch(target, item, reply)
            else:
                target = str(item)
            cmd = browser_command(self.cfg, target)
            self.log('  ' + (shell_join(cmd) if cmd else 'webbrowser ' + target))
            if cmd:
                code = launch(cmd, reply.out) or code
            else:
                import webbrowser
                if not webbrowser.open(target):
                    reply.err('%s: no browser found on %s\n' % (NAME, socket.gethostname()))
                    code = 1
        return code

    def do_status(self, req, reply):
        lines = [
            'session   %s over %s, from %s' % (self.host, self.transport, socket.gethostname()),
            'editor    %s' % (self.editor.describe() if self.editor else 'none'),
            'mirror    %s' % self.mirror.describe(self.host),
            'log       %s' % tilde(self.log.path),
        ]
        if self.watcher:
            with self.watcher.lock:
                roots = sorted((r, len(s)) for r, s in self.watcher.roots.items())
            if not roots:
                lines.append('watching  nothing opened yet')
            for root, count in roots:
                lines.append('watching  %s (%d files)' % (tilde(root), count))
        reply.out('\n'.join(lines) + '\n')
        return 0
