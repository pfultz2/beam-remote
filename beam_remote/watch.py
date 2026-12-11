import fnmatch
import os
import re
import stat
import threading
import time

from .remote import under

# Editor scratch files that should never be pushed to the remote
WATCH_IGNORE = [
    '*.swp', '*.swo', '*.swx', '*~', '.#*', '#*#', '*.tmp', '.~lock.*#', '4913',
    '*___jb_tmp___', '*___jb_old___', '.DS_Store',
]


class Patterns:
    """Name patterns in rsync's --exclude style; a trailing / means directories."""

    def __init__(self, patterns):
        names = [p for p in patterns if '/' not in p]
        dirs = [p.rstrip('/') for p in patterns if p.endswith('/')]
        self.names = self.compile(names)
        self.dirs = self.compile(names + dirs)

    @staticmethod
    def compile(patterns):
        # One regex, since every file is matched on every poll. (?!) never matches,
        # where an empty regex would match everything.
        return re.compile('|'.join(fnmatch.translate(p) for p in patterns) or '(?!)')

    def match(self, name, isdir=False):
        return bool((self.dirs if isdir else self.names).match(name))


class Watcher:
    """Polls the mirror paths that were opened and pushes files that change.

    Polling keeps it independent of the editor: anything that writes to the
    mirror gets its changes sent to the remote.
    """

    def __init__(self, rsync, base, host, exclude, interval, log):
        self.rsync = rsync
        self.base = base
        self.host = host
        self.interval = interval
        self.log = log
        self.exclude = Patterns(exclude)
        self.ignore = Patterns(WATCH_IGNORE)
        self.lock = threading.RLock()
        self.roots = {}
        self.pending = {}
        self.conflicts = set()
        self.retry_at = 0
        self._stop = threading.Event()
        self._thread = None

    def add(self, path):
        path = os.path.normpath(path)
        with self.lock:
            if any(under(path, root) is not None for root in self.roots):
                return
            for root in [r for r in self.roots if under(r, path) is not None]:
                del self.roots[root]
            self.roots[path] = self.scan(path)

    def refresh(self, path):
        """Take a new snapshot after a pull so pulled files aren't pushed back."""
        path = os.path.normpath(path)
        with self.lock:
            for root in self.roots:
                if under(path, root) is not None or under(root, path) is not None:
                    self.roots[root] = self.scan(root)
            for synced in self.conflicts | set(self.pending):
                if under(synced, path) is not None:
                    self.conflicts.discard(synced)
                    self.pending.pop(synced, None)

    def remote_name(self, path):
        return '/' + os.path.relpath(path, self.base)

    def scan(self, root):
        snap = {}
        try:
            st = os.stat(root)
        except OSError:
            return snap
        if not stat.S_ISDIR(st.st_mode):
            if stat.S_ISREG(st.st_mode):
                snap[root] = (st.st_mtime_ns, st.st_size)
            return snap
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not self.exclude.match(d, isdir=True)]
            for name in filenames:
                if self.exclude.match(name) or self.ignore.match(name):
                    continue
                path = os.path.join(dirpath, name)
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    snap[path] = (st.st_mtime_ns, st.st_size)
        return snap

    def poll(self, force=False):
        with self.lock:
            # path -> True if the file is new since it was last synced
            pending = dict(self.pending)
            for root, old in list(self.roots.items()):
                snap = self.scan(root)
                for path, sig in snap.items():
                    if path in self.conflicts:
                        continue
                    if path not in old:
                        pending.setdefault(path, True)
                    elif old[path] != sig:
                        pending.setdefault(path, False)
                self.roots[root] = snap
            self.pending = dict((p, n) for p, n in pending.items() if os.path.isfile(p))
            if not self.pending or (time.time() < self.retry_at and not force):
                return
            out = []
            rc = 0
            for new in (False, True):
                files = sorted(p for p, n in self.pending.items() if n == new)
                if not files:
                    continue
                rc = self.rsync.push_files(self.host, self.base, files, new=new,
                                           sink=out.append) or rc
                if new and rc == 0:
                    sent = set(line[5:] for line in ''.join(out).splitlines()
                               if line.startswith('sent '))
                    for path in files:
                        if os.path.relpath(path, self.base) not in sent:
                            self.conflicts.add(path)
                            del self.pending[path]
                            self.log('not pushing %s: it is new here but already exists on '
                                     'the remote, pull it first' % self.remote_name(path))
            files = sorted(self.pending)
            if not files:
                return
            names = ', '.join(self.remote_name(p) for p in files[:5])
            if len(files) > 5:
                names += ' and %d more' % (len(files) - 5)
            if rc == 0:
                self.pending = {}
                self.retry_at = 0
                self.log('pushed %s' % names)
            else:
                self.retry_at = time.time() + 10
                self.log('push failed (rsync exit %d), retrying in 10s: %s\n%s'
                         % (rc, names, ''.join(out)))

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _poll(self, force=False):
        try:
            self.poll(force)
        except Exception:  # pylint: disable=broad-exception-caught
            self.log.exception('watcher failed')

    def _run(self):
        while not self._stop.wait(self.interval):
            self._poll()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join()
        self._poll(force=True)
