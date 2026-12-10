import os
import posixpath

from .remote import die, under
from .util import Error, tilde


class Mirror(object):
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
            rel = under(rpath, remote)
            if rel is None:
                raise Error('%s is outside the mount for %s (%s)' % (rpath, host, remote))
            return os.path.join(local, rel) if rel else local
        return os.path.normpath(os.path.join(self.root, host, rpath.lstrip('/')))

    def locate(self, lpath):
        """Find the (host, remote path) for a local path, or (None, None)."""
        lpath = os.path.normpath(lpath)
        for host, (local, remote) in self.mounts.items():
            rel = under(lpath, local)
            if rel is not None:
                return host, posixpath.join(remote, rel) if rel else remote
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
