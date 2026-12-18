import os
import sys

from .config import config_home
from .remote import die
from .util import tilde

SOURCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'plugins')


def sublime_link():
    if sys.platform == 'darwin':
        base = os.path.expanduser('~/Library/Application Support')
        names = ['Sublime Text', 'Sublime Text 3']
    else:
        base = config_home()
        names = ['sublime-text', 'sublime-text-3']
    dirs = [os.path.join(base, name, 'Packages') for name in names]
    packages = next((d for d in dirs if os.path.isdir(d)), None)
    if not packages:
        die('Sublime Text is not set up for this user, there is no %s' % tilde(dirs[0]))
    return os.path.join(packages, 'Beam')


LINKS = {'sublime': sublime_link}


def remove_link(link):
    if os.path.islink(link):
        os.remove(link)
        return True
    if os.path.lexists(link):
        die('%s is not a link, so it was left alone' % tilde(link))
    return False


def install(editor):
    source = os.path.join(SOURCE, editor)
    link = LINKS[editor]()
    remove_link(link)
    os.symlink(source, link)
    print('linked %s to %s' % (tilde(link), tilde(source)))
    return 0


def uninstall(editor):
    link = LINKS[editor]()
    if remove_link(link):
        print('removed %s' % tilde(link))
    else:
        print('the %s plugin is not installed' % editor)
    return 0
