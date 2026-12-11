import os
import posixpath

from .remote import die, rebase, under
from .util import Error, tilde


class Mirror:
    """Maps remote paths to local ones: ~/remote/HOST/PATH, or a mount."""

    def __init__(self, cfg):
        self.root = os.path.abspath(os.path.expanduser(cfg['mirror']))
        self.mounts = {}
        for host, pair in (cfg.get('mounts') or {}).items():
            try:
                local, remote = pair
            except (TypeError, ValueError):
                die('mount for %s should be ["local path", "remote path"]' % host)
            self.mounts[host] = (os.path.abspath(os.path.expanduser(local)),
                                 posixpath.normpath(remote))

    def is_mount(self, host):
        return host in self.mounts

    def host_root(self, host):
        if host in self.mounts:
            return self.mounts[host][0]
        return os.path.join(self.root, host)

    def describe(self, host):
        if host in self.mounts:
            local, remote = self.mounts[host]
            return '%s, mounted from %s:%s' % (tilde(local), host, remote)
        return tilde(self.host_root(host))

    def local_path(self, host, rpath):
        if not isinstance(rpath, str) or not rpath.startswith('/'):
            raise Error('expected an absolute path, got %r' % (rpath,))
        rpath = '/' + posixpath.normpath(rpath).lstrip('/')
        if host in self.mounts:
            local, remote = self.mounts[host]
            path = rebase(rpath, remote, local)
            if path is None:
                raise Error('%s is outside the mount for %s (%s)' % (rpath, host, remote))
            return path
        return os.path.normpath(os.path.join(self.root, host, rpath.lstrip('/')))

    def locate(self, lpath):
        """Find the (host, remote path) for a local path, or (None, None)."""
        lpath = os.path.normpath(lpath)
        for host, (local, remote) in self.mounts.items():
            rpath = rebase(lpath, local, remote)
            if rpath is not None:
                return host, rpath
        rel = under(lpath, self.root)
        if rel:
            host, _, rest = rel.partition('/')
            return host, '/' + rest
        return None, None

    def path_map(self, host):
        if host in self.mounts:
            return [self.mounts[host]]
        # clangd doesn't cope with mapping the root directory
        return [(self.local_path(host, d), d) for d in ('/home', '/usr', '/opt')]
