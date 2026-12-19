import os
import shlex
import shutil
import subprocess
import threading

from .remote import die
from .util import relay, shell_join, split_cmd


def stream(cmd, sink=None, input=None, env=None):
    """Run cmd, sending its output to sink, or to the terminal if sink is None."""
    if sink is None and input is None:
        return subprocess.call(cmd, env=env)
    p = subprocess.Popen(cmd, env=env,
                         stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE if sink else None,
                         stderr=subprocess.STDOUT if sink else None)
    if input is not None:
        def feed():
            try:
                p.stdin.write(input)
                p.stdin.close()
            except OSError:
                pass
        threading.Thread(target=feed, daemon=True).start()
    if sink:
        relay(p, sink)
    return p.wait()


class Rsync:
    def __init__(self, cfg, ssh=None, timeout=None):
        self.exe = shutil.which('rsync')
        if not self.exe:
            die('rsync is not installed')
        self.ssh = ssh or split_cmd(cfg['ssh'])
        self.timeout = timeout
        self.exclude = list(cfg.get('exclude') or [])
        # Newer versions escape remote paths themselves unless this is set. Some distros
        # have backported that, so the version doesn't tell which ones do.
        self.env = dict(os.environ, RSYNC_OLD_ARGS='1')

    def remote(self, host, path):
        return '%s:%s' % (host, shlex.quote(path))

    def isdir(self, host, rpath):
        return subprocess.call(self.ssh + [host, 'test -d %s' % shlex.quote(rpath)]) == 0

    def call(self, args, sink=None, input=None):
        cmd = [self.exe, '--times', '--compress']
        if self.ssh:
            cmd += ['-e', shell_join(self.ssh)]
        if self.timeout:
            cmd.append('--timeout=%d' % self.timeout)
        rc = stream(cmd + args, sink, input, env=self.env)
        # 24 means files vanished while transferring, which is fine
        return 0 if rc == 24 else rc

    def run(self, src, dst, isdir, delete=False, delete_excluded=False, all=False,
            shallow=False, quiet=False, dry_run=False, update=False, sink=None):
        cmd = ['--quiet'] if quiet else ['--verbose', '--progress']
        if dry_run:
            cmd.append('--dry-run')
        if update:
            cmd.append('--update')
        if isdir:
            cmd.append('--dirs' if shallow else '--recursive')
            if delete:
                cmd.append('--delete')
                if delete_excluded:
                    cmd.append('--delete-excluded')
            if not all:
                for pattern in self.exclude:
                    cmd += ['--exclude', pattern]
            if not src.endswith('/'):
                src += '/'
        return self.call(cmd + [src, dst], sink)

    def pull(self, host, rpath, lpath, isdir, sink=None, **opts):
        """Copy a remote path into the mirror."""
        os.makedirs(lpath if isdir else os.path.dirname(lpath), exist_ok=True)
        # Excluded files are only ever deleted from the mirror, never the remote
        return self.run(self.remote(host, rpath), lpath, isdir, delete_excluded=True,
                        sink=sink, **opts)

    def push(self, host, rpath, lpath, isdir, sink=None, **opts):
        """Copy a mirror path to the remote."""
        return self.run(lpath, self.remote(host, rpath), isdir, sink=sink, **opts)

    def push_files(self, host, base, files, new=False):
        """Push files under base to the same paths under / on the remote.

        Files that are newer on the remote are left alone, and new files
        don't replace ones that already exist there. Returns the exit code,
        the files that were not sent, and what rsync printed.
        """
        names = [os.path.relpath(f, base) for f in files]
        out = []
        rc = self.call(['--ignore-existing' if new else '--update', '--out-format=sent %n',
                        '--no-implied-dirs', '--files-from=-', base + '/', self.remote(host, '/')],
                       out.append, ''.join(name + '\n' for name in names).encode())
        text = ''.join(out)
        sent = set(line[5:] for line in text.splitlines() if line.startswith('sent '))
        return rc, [f for f, name in zip(files, names) if name not in sent], text
