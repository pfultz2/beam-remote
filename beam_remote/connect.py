import argparse
import os
import random
import re
import secrets
import subprocess

from .config import config_file, load_config
from .editor import find_editor
from .mirror import Mirror
from .remote import NAME, cache_dir, die, logical_cwd, warn
from .session import Session
from .util import Log, shell_join, split_cmd, tilde

# rmate/rsub clients on the remote talk to this port, which goes to the port
# the editor's rmate server (RemoteSubl and friends) listens on locally.
RMATE_PORTS = (52699, 52698)

CONNECT_HELP = {
    'ssh': 'Connect to HOST with ssh.',
    'et': 'Connect to HOST with Eternal Terminal.',
    'mosh': 'Connect to HOST with mosh. The tunnel back runs over et, so both must be installed.',
}


def safe_name(host):
    return re.sub(r'[^\w.@-]', '_', host)


def control_dir():
    return os.path.join(cache_dir(), 'cm')


def control_file(host):
    return os.path.join(control_dir(), safe_name(host) + '.latest')


def new_control_path(host):
    """A ControlPath for a new session, recorded as the latest one for host."""
    os.makedirs(control_dir(), mode=0o700, exist_ok=True)
    control = os.path.join(control_dir(), secrets.token_hex(4))
    # Written to a new file first, so that a hook never reads half of it
    with open(control + '.tmp', 'w', encoding='utf-8') as f:
        f.write(control)
    os.replace(control + '.tmp', control_file(host))
    return control


def client_ssh(cfg, control):
    """The ssh command that uses the connection at control and never asks for a password."""
    return split_cmd(cfg['ssh']) + ['-o', 'ControlPath=' + control, '-o', 'ControlMaster=no',
                                    '-o', 'BatchMode=yes']


def shared_ssh(cfg, host):
    """The ssh command for editor hooks, which uses the latest session to host while it is up.

    The editor plugin waits for it, so it gives up on a host that doesn't answer.
    """
    try:
        with open(control_file(host), encoding='utf-8') as f:
            ssh = client_ssh(cfg, f.read())
    except OSError:
        ssh = split_cmd(cfg['ssh']) + ['-o', 'BatchMode=yes']
    return ssh + ['-o', 'ConnectTimeout=10']


def wait_child(p):
    while True:
        try:
            return p.wait()
        except KeyboardInterrupt:
            continue


def stop_process(p):
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(3)
        except subprocess.TimeoutExpired:
            p.kill()


def rmate_ports(cfg, flag):
    value = cfg.get('rmate')
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return int(value[0]), int(value[1])
    if flag or value:
        return RMATE_PORTS
    return None


def cmd_connect(kind, argv):
    extra = []
    if '--' in argv:
        i = argv.index('--')
        argv, extra = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(
        prog='%s %s' % (NAME, kind),
        description=CONNECT_HELP[kind] + ' Arguments after -- are passed to %s.' % kind)
    ap.add_argument('host', nargs='?',
                    help='host to connect to (default: the host of the mirror directory you '
                         'are in)')
    ap.add_argument('-d', '--directory',
                    help='directory to start in on the remote (default: the one matching the '
                         'mirror directory you are in)')
    ap.add_argument('-e', '--editor', help='editor preset or command, overrides the config')
    ap.add_argument('-p', '--port', type=int,
                    help='TCP port to listen on at the remote end of the tunnel (default: random)')
    if kind == 'ssh':
        ap.add_argument('--socket', action='store_true',
                        help='tunnel through a unix socket only you can use, instead of a TCP port')
    ap.add_argument('--rmate', action='store_true',
                    help='also forward port %d on the remote to rmate on port %d here'
                         % RMATE_PORTS)
    if kind in ('et', 'mosh'):
        ap.add_argument('--et', help='et command to run')
    if kind == 'mosh':
        ap.add_argument('--mosh', help='mosh command to run')
        ap.add_argument('-J', '--jump-host', help='run mosh from this host, reached with et')
    args = ap.parse_args(argv)

    cfg = load_config()
    mirror = Mirror(cfg)
    cwd = logical_cwd()
    here_host, here_path = mirror.locate(cwd)
    host = args.host or here_host
    if not host:
        die('no host given, and %s is not in the mirror (%s)' % (tilde(cwd), tilde(mirror.root)))
    directory = args.directory
    if directory is None and host == here_host:
        directory = here_path
    editor = find_editor(cfg, args.editor)
    if not editor:
        warn('no editor found, set "editor" in %s' % config_file())

    ssh = split_cmd(cfg['ssh'])
    control = new_control_path(host)
    mux = ['-o', 'ControlPath=' + control]
    log = Log(os.path.join(cache_dir(), safe_name(host) + '.log'))
    session = Session(cfg, mirror, host, editor, log, ssh=client_ssh(cfg, control),
                      transport=kind)
    lport = session.start()

    if kind == 'ssh' and (args.socket or cfg.get('socket')):
        addr = '/tmp/%s-%s.sock' % (NAME, secrets.token_hex(8))
    else:
        addr = args.port or cfg.get('port') or random.randint(20000, 32767)
    rmate = rmate_ports(cfg, args.rmate)
    wait = {'ssh': 5, 'et': 10, 'mosh': 20}[kind]
    boot = session.bootstrap(addr, directory, wait, rmate)

    tunnel = tunnel_cmd = master = None
    if kind == 'ssh':
        fwd = ['-R', '%s:localhost:%d' % (addr, lport)]
        if rmate:
            fwd += ['-R', '%d:localhost:%d' % rmate]
        cmd = ssh + ['-t', '-o', 'ControlMaster=auto', '-o', 'ControlPersist=no'] + mux + fwd
        cmd += extra + [host, shell_join(boot)]
    else:
        et = split_cmd(args.et or cfg['et'])
        ports = '%s:%d' % (addr, lport)
        if rmate:
            ports += ',%d:%d' % rmate
        if kind == 'et':
            # et types the command into the login shell; the leading space keeps
            # it out of the shell history
            cmd = et + ['-r', ports] + extra + ['-c', ' ' + shell_join(boot), host]
        else:
            tunnel_cmd = et + ['-r', ports, '--no-terminal', host]
            cmd = split_cmd(args.mosh or cfg['mosh']) + extra + ['--', host] + boot
            if args.jump_host:
                cmd = et + ['-c', ' ' + shell_join(cmd), args.jump_host]
    cmd = split_cmd(cfg.get('wrapper') or []) + cmd

    warn('connecting to %s with %s, editor %s, mirror %s' % (
        host, kind, editor.name if editor else 'none', mirror.describe(host)))
    log('connecting: %s' % shell_join(cmd))
    code = 1
    try:
        if kind != 'ssh':
            # A shared ssh connection for rsync, so syncing doesn't reconnect each time
            master = subprocess.Popen(
                ssh + mux + ['-o', 'ControlMaster=yes', '-o', 'ControlPersist=no',
                             '-o', 'BatchMode=yes', '-N', host],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if tunnel_cmd:
            log('tunnel: %s' % shell_join(tunnel_cmd))
            tunnel = subprocess.Popen(tunnel_cmd, stdin=subprocess.DEVNULL,
                                      stdout=log.f, stderr=subprocess.STDOUT)
        try:
            code = wait_child(subprocess.Popen(cmd))
        except OSError as e:
            warn('cannot run %s: %s' % (cmd[0], e.strerror))
    finally:
        stop_process(tunnel)
        stop_process(master)
        session.stop()
        log('disconnected (exit %d)' % code)
    return code
