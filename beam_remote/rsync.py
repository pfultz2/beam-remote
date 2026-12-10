import os
import re
import shlex
import shutil
import subprocess
import threading

from .remote import die
from .util import relay, shell_join, split_cmd


def stream(cmd, sink=None, input=None):
    """Run cmd, sending its output to sink, or to the terminal if sink is None."""
    if sink is None and input is None:
        return subprocess.call(cmd)
    p = subprocess.Popen(cmd,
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


def rsync_protects_args(exe):
    """rsync 3.2.4+ escapes remote paths itself; older ones need quoting."""
    if os.environ.get('RSYNC_OLD_ARGS'):
        return False
    try:
        out = subprocess.check_output([exe, '--version'], stderr=subprocess.STDOUT,
                                      universal_newlines=True)
    except (OSError, subprocess.CalledProcessError):
        return False
    if 'openrsync' in out:
        return False
    m = re.search(r'version\s+v?(\d+)\.(\d+)\.(\d+)', out)
    return bool(m) and tuple(int(x) for x in m.groups()) >= (3, 2, 4)


class Rsync(object):
    def __init__(self, cfg, ssh=None):
        self.exe = shutil.which('rsync')
        if not self.exe:
            die('rsync is not installed')
        self.ssh = ssh
        self.exclude = list(cfg.get('exclude') or [])
        self.protects_args = rsync_protects_args(self.exe)

    def remote(self, host, path):
        return '%s:%s' % (host, path if self.protects_args else shlex.quote(path))

    def base(self):
        cmd = [self.exe, '--times', '--compress']
        if self.ssh:
            cmd += ['-e', shell_join(self.ssh)]
        return cmd

    def run(self, src, dst, isdir, delete=False, delete_excluded=False, all=False,
            shallow=False, quiet=False, dry_run=False, update=False, sink=None):
        cmd = self.base()
        cmd += ['--quiet'] if quiet else ['--verbose', '--progress']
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
        rc = stream(cmd + [src, dst], sink)
        # 24 means files vanished while transferring, which is fine
        return 0 if rc == 24 else rc

    def pull(self, host, rpath, lpath, isdir, sink=None, **opts):
        """Copy a remote path into the mirror."""
        os.makedirs(lpath if isdir else os.path.dirname(lpath), exist_ok=True)
        # Excluded files are only ever deleted from the mirror, never the remote
        return self.run(self.remote(host, rpath), lpath, isdir, delete_excluded=True,
                        sink=sink, **opts)

    def push(self, host, rpath, lpath, isdir, sink=None, **opts):
        """Copy a mirror path to the remote."""
        return self.run(lpath, self.remote(host, rpath), isdir, sink=sink, **opts)

    def push_files(self, host, base, files, new=False, sink=None):
        """Push files under base to the same paths under / on the remote.

        Files that are newer on the remote are left alone, and new files
        don't replace ones that already exist there.
        """
        # For new files, print the name of each one sent, to find the skipped ones
        flags = ['--ignore-existing', '--out-format=sent %n'] if new else ['--update', '--quiet']
        cmd = self.base() + flags + ['--no-implied-dirs', '--files-from=-',
                                     base + '/', self.remote(host, '/')]
        names = ''.join(os.path.relpath(f, base) + '\n' for f in files)
        rc = stream(cmd, sink or (lambda text: None), input=names.encode())
        return 0 if rc == 24 else rc


def remote_isdir(cfg, host, rpath):
    cmd = split_cmd(cfg['ssh']) + [host, 'test -d %s' % shlex.quote(rpath)]
    return subprocess.call(cmd) == 0
