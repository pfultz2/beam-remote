# Runs on the remote in place of the login shell. It authenticates with the
# local side, installs remote.py if the cached copy doesn't match, sets up the
# environment and then execs the login shell. It is sent as source before
# remote.py is there, so it can't use anything else in the package.
# pylint: disable=multiple-imports,invalid-name,redefined-outer-name
# pylint: disable=raise-missing-from,broad-exception-caught
import hashlib, hmac, json, os, socket, sys, time
cwd, addr, key, sha, bindir, extra, wait = sys.argv[2:9]
name = '@NAME@'
env = os.environ
def say(msg):
    sys.stderr.write('%s: %s\n' % (name, msg))
    sys.stderr.flush()
def sign(*parts):
    return hmac.new(key.encode(), ':'.join(parts).encode(), hashlib.sha256).hexdigest()
def connect():
    end = time.time() + float(wait)
    while True:
        try:
            if addr.startswith('/'):
                s = socket.socket(socket.AF_UNIX)
                s.connect(addr)
            else:
                s = socket.create_connection(('127.0.0.1', int(addr)), 5)
            return s
        except OSError as e:
            if time.time() > end:
                if isinstance(e, socket.timeout):
                    raise OSError('connecting to %s timed out' % addr)
                raise OSError('nothing is listening on ' + addr)
            time.sleep(0.2)
try:
    base = os.path.join(env.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache'), name)
    bindir = os.path.expanduser(bindir) if bindir else os.path.join(base, 'bin')
    exe = os.path.join(bindir, name)
    try:
        with open(exe, 'rb') as f:
            have = hashlib.sha256(f.read()).hexdigest() == sha
    except OSError:
        have = False
    nonce = os.urandom(16).hex()
    s = connect()
    s.settimeout(30)
    f = s.makefile('rwb')
    req = {'cmd': 'hello', 'nonce': nonce, 'proof': sign('client', nonce), 'script': not have}
    f.write(json.dumps(req).encode() + b'\n')
    f.flush()
    try:
        r = json.loads(f.readline().decode())
    except ValueError:
        raise OSError('something else is listening on ' + addr)
    s.close()
    if not hmac.compare_digest(str(r.get('proof', '')), sign('server', nonce)):
        raise OSError(r.get('error') or 'the local side did not authenticate')
    if r.get('script'):
        data = r['script'].encode()
        if hashlib.sha256(data).hexdigest() != sha:
            raise OSError('checksum mismatch')
        os.makedirs(bindir, exist_ok=True)
        tmp = '%s.%d' % (exe, os.getpid())
        with open(tmp, 'wb') as f:
            f.write(data)
        os.chmod(tmp, 0o755)
        os.replace(tmp, exe)
    up = name.upper() + '_'
    session = {up + 'ADDR': addr, up + 'TOKEN': r['token'], up + 'BIN': bindir}
    env.update(session)
    env['PATH'] = bindir + os.pathsep + env.get('PATH', '')
    for k, v in json.loads(extra).items():
        env[k] = os.path.expandvars(v)
    os.makedirs(base, mode=0o700, exist_ok=True)
    path = os.path.join(base, 'session')
    fd = os.open(path + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(session, f)
    os.replace(path + '.tmp', path)
except Exception as e:
    say('not connected to your machine, %s commands will not work in this shell (%s)' % (name, e))
if cwd:
    try:
        os.chdir(cwd)
        env['PWD'] = cwd
    except OSError as e:
        say('cannot cd to %s: %s' % (cwd, e.strerror))
shell = env.get('SHELL') or '/bin/sh'
try:
    os.execvp(shell, [shell, '-il'])
except OSError:
    os.execv('/bin/sh', ['/bin/sh', '-il'])
