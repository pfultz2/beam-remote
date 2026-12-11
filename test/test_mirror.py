import pytest

from beam_remote.mirror import Mirror
from beam_remote.util import Error


@pytest.fixture
def mirror():
    return Mirror({'mirror': '/mirror', 'mounts': {'nas': ['/mnt/nas', '/srv/data/']}})


@pytest.mark.parametrize('host, remote, local', [
    ('devbox', '/home/me/a.txt', '/mirror/devbox/home/me/a.txt'),
    ('devbox', '/', '/mirror/devbox'),
    ('nas', '/srv/data/a.txt', '/mnt/nas/a.txt'),
    ('nas', '/srv/data', '/mnt/nas'),
])
def test_paths_map_both_ways(mirror, host, remote, local):
    assert mirror.local_path(host, remote) == local
    assert mirror.locate(local) == (host, remote)


@pytest.mark.parametrize('remote', ['/../../etc/passwd', '//etc//passwd', '/x/../etc/passwd'])
def test_remote_path_cannot_leave_the_host(mirror, remote):
    assert mirror.local_path('devbox', remote) == '/mirror/devbox/etc/passwd'


@pytest.mark.parametrize('host, remote', [
    ('devbox', 'a.txt'), ('devbox', ''), ('devbox', None),
    ('nas', '/srv/database'), ('nas', '/srv/data/../x'),
])
def test_invalid_remote_path(mirror, host, remote):
    with pytest.raises(Error):
        mirror.local_path(host, remote)


@pytest.mark.parametrize('local', ['/mirror', '/mirrors/devbox/x', '/home', '/mirror/../x'])
def test_locate_outside_the_mirror(mirror, local):
    assert mirror.locate(local) == (None, None)


def test_mounts(mirror):
    assert mirror.is_mount('nas')
    assert not mirror.is_mount('devbox')
    assert mirror.host_root('nas') == '/mnt/nas'
    assert mirror.host_root('devbox') == '/mirror/devbox'
    assert mirror.path_map('nas') == [('/mnt/nas', '/srv/data')]
    assert ('/mirror/devbox/usr', '/usr') in mirror.path_map('devbox')


def test_invalid_mount():
    with pytest.raises(SystemExit):
        Mirror({'mirror': '/mirror', 'mounts': {'nas': ['/mnt/nas']}})
