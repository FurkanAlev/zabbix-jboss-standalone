"""Local setup for JBoss AS 7 standalone. Requires Python 3.9+ and systemd."""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROC = Path('/proc')
APP = Path('/opt/zabbix-jboss')
CFG = Path('/etc/zabbix-jboss')
RUNTIME = Path('/run/zabbix-jboss')
SNAP = RUNTIME / 'snapshot.json'
TMP = Path('/etc/tmpfiles.d/zabbix-jboss.conf')
SERVICE = Path('/etc/systemd/system/zabbix-jboss.service')
TIMER = SERVICE.with_suffix('.timer')
EXPECTED = {
    'collector/jboss_snapshot.py': '09d6f2db04922bc83e7fc381cfaf1172cc802e4d55a1a41bca8beebc8fd20163',
    'systemd/zabbix-jboss.service': '938277468c8cb38f8f866d9708756183e6de5a68e0a6f6ff037149e46eb76c14',
    'systemd/zabbix-jboss.timer': '97f2d25df4b62e10ea4c0450c6589fe26c6ca3d95e6460cd689c3b4625eb924c',
}

def need(condition, message):
    if not condition:
        raise ValueError(message)

def sources():
    data = {}
    for name, digest in EXPECTED.items():
        b = (ROOT / name).read_bytes()
        need(hashlib.sha256(b).hexdigest() == digest, 'v1.3.2 checksum mismatch for ' + name)
        data[Path(name).name] = b
    return data


ENV = CFG / 'collector.env'
SCRIPT = APP / 'jboss_snapshot.py'
BACKUPS = Path('/var/backups/zabbix-jboss')
LEGACY = (Path('/opt/jboss-monitor'), Path('/run/jboss-monitor'),
          Path('/etc/tmpfiles.d/jboss-monitor.conf'))
IDENTITY = re.compile(r'[A-Za-z_][A-Za-z0-9_-]*')
PY = ['/usr/bin/python3', '-I', '-B']


def system_value(unit, prop):
    return subprocess.run(['systemctl', 'show', '--value', '-p', prop, unit],
                          capture_output=True, text=True, timeout=12).stdout.strip()


def check_layout(existing):
    for p in LEGACY:
        need(not os.path.lexists(p), 'Legacy installation detected. Inspect ' + str(p))
    for prefix in ('jboss-monitor', 'zabbix-jboss'):
        for ext in ('.timer', '.service'):
            unit = prefix + ext
            known = existing and prefix == 'zabbix-jboss'
            expected = 'loaded' if known else 'not-found'
            need(system_value(unit, 'LoadState') == expected, 'Unexpected unit state: ' + unit)
            if known:
                need(system_value(unit, 'FragmentPath') == '/etc/systemd/system/' + unit,
                     'Unexpected unit path: ' + unit)
            need(not system_value(unit, 'DropInPaths'), 'Unit overrides found: ' + unit)
            for base in ('/etc/systemd/system', '/run/systemd/system', '/usr/lib/systemd/system'):
                need(not os.path.lexists(Path(base)/(unit+'.d')), 'Unit overrides found: ' + unit)
    if not existing:
        for p in (APP, CFG, RUNTIME, TMP, SERVICE, TIMER):
            need(not os.path.lexists(p), 'Existing path. No overwrite allowed: ' + str(p))
    for p in (APP.parent, CFG.parent, TMP.parent, SERVICE.parent, RUNTIME.parent):
        trusted(p, True)


def trusted(path, directory=False):
    st = path.lstat()
    right_type = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)
    need(right_type and st.st_uid == 0 and not st.st_mode & 0o022,
         'Expected root-owned, protected path: ' + str(path))


def checked_path(p):
    need(p.is_absolute() and '..' not in p.parts and re.fullmatch(r'/[a-zA-Z0-9_./+@-]+',str(p)),
         'Unsupported path. Configure the collector manually.')
    return p


def inspect_processes():
    jvms, agents = [], set()
    for p in PROC.glob('[0-9]*'):
        try:
            name = (p/'comm').read_text(errors='replace').strip()
            if name not in ('java', 'zabbix_agentd', 'zabbix_agent2'):
                continue
            uid = p.stat().st_uid
            if name != 'java':
                if uid:
                    agents.add((name, uid, p.stat().st_gid))
                continue
            args = (p/'cmdline').read_bytes().decode(errors='replace').split('\0')
            if 'org.jboss.as.standalone' not in args:
                continue
            homes = [s.split('=',1)[1] for s in args if s.startswith('-Djboss.home.dir=')]
            if not homes:
                homes = [str(Path(s).parent) for s in args if s.endswith('/jboss-modules.jar')]
            jvms.append((p.name, uid, homes, (p/'exe').resolve(strict=True), args))
        except (FileNotFoundError, ProcessLookupError):
            continue
    need(len(jvms)==1, 'Expected one standalone JVM, found '+str(len(jvms)))
    need(len(agents)==1, 'Expected one active non-root agent identity, found '+str(len(agents)))
    pid, uid, homes, java, args = jvms[0]
    need(uid != 0 and len(homes)==1, 'Cannot identify non-root JBoss account or JBOSS_HOME')
    home = checked_path(Path(homes[0]))
    jdk = java.parent.parent
    if jdk.name=='jre' and (jdk.parent/'bin/java').is_file():
        jdk = jdk.parent
    checked_path(jdk)
    need((home/'bin/jboss-cli.sh').is_file() and (jdk/'bin/java').is_file(), 'CLI or Java not found')
    return pid, uid, home, jdk, agents.pop(), args


# Parse only management socket settings. XML is read by the application account.
PORT_PROBE = r"""
import json, re, sys, xml.etree.ElementTree as ET
from pathlib import Path
props, filename = json.load(sys.stdin)
def resolve(value):
    match = re.fullmatch(r'\x24\{([^}:]+)(?::([^}]+))?\}', value)
    return props.get(match[1], match[2]) if match else value
try:
    p = Path(filename)
    if not p.is_file() or p.stat().st_size > 4194304:
        raise ValueError('no XML')
    root = ET.parse(p).getroot()
    for node in root.iter():
        node.tag = node.tag.split('}')[-1]
    for node in root.findall('./system-properties/property'):
        props.setdefault(node.get('name'),node.get('value',''))
    group = root.find('socket-binding-group')
    native = root.find('./management/management-interfaces/native-interface/socket-binding')
    key = native.get('native','management-native') if native is not None else 'management-native'
    binding = next(node for node in group.findall('socket-binding') if node.get('name')==key)
    offset = 0 if binding.get('fixed-port')=='true' else int(resolve(group.get('port-offset','0')))
    print(int(resolve(binding.get('port',''))) + offset)
except (AttributeError, OSError, ValueError, TypeError, StopIteration, ET.ParseError):
    print('')
"""


def port_for(user, home, args, override=None):
    if override:
        return override
    props, filename = {}, 'standalone.xml'
    for i, arg in enumerate(args):
        if arg.startswith('-D') and '=' in arg:
            k, v = arg[2:].split('=', 1)
            if k.startswith('jboss.') and ('port' in k or k.endswith('.dir') or k.endswith('.config')):
                props[k] = v
        if arg in ('-c', '--server-config') and i+1 < len(args):
            filename = args[i+1]
        if arg.startswith(('--server-config=', '-c=')):
            filename = arg.split('=', 1)[1]
    base = Path(props.get('jboss.server.base.dir', home / 'standalone'))
    conf = Path(props.get('jboss.server.config.dir', base/'configuration'))
    xml = conf / filename
    hint = as_user(user, user.pw_gid, PY+['-c', PORT_PROBE], {},
                   json.dumps([props, str(xml)]).encode()).decode().strip()
    if hint:
        return hint
    native = props.get('jboss.management.native.port','9999')
    offset = props.get('jboss.socket.binding.port-offset','0')
    need(native.isdecimal() and offset.isdecimal(),'Set MANAGEMENT_PORT explicitly')
    return str(int(native)+int(offset))


def check_port(pid, port):
    need(re.fullmatch('[0-9]{1,5}',port) and 1<=int(port)<=65535,'Invalid MANAGEMENT_PORT')
    lines = subprocess.check_output(['ss','-H','-lntp'],text=True,timeout=10)
    addresses = {'127.0.0.1:'+port, '0.0.0.0:'+port, '*:'+port}
    need(any(('pid='+pid+',') in line and addresses.intersection(line.split())
             for line in lines.splitlines()),
         'Expected JBoss listener on IPv4 loopback port '+port+'. Check ss -lntp and set MANAGEMENT_PORT if needed.')

def as_user(user, groupid, command, config, payload=None):
    # Drop root privileges before running the CLI or reading the snapshot.
    env = dict(PATH='/usr/sbin:/usr/bin:/sbin:/bin', HOME=user.pw_dir,
               USER=user.pw_name,LOGNAME=user.pw_name,LC_ALL='C',**config)
    r = subprocess.run(command, user=user.pw_uid, group=groupid, extra_groups=[],
                       env=env, cwd='/', input=payload if payload is not None else b'',
                       capture_output=True, timeout=85)
    need(r.returncode==0,'Local check failed for '+user.pw_name+' ('+command[0]+'). Check CLI access, JDK and file permissions.')
    return r.stdout

# Runs under the JBoss account. Only the pinned collector source is executed.
DISCOVER = """
import sys,json
m={'__name__':'collector_probe'}
exec(compile(sys.stdin.buffer.read(),'jboss_snapshot.py','exec'),m)
names={}
for kind in ['memory-pool','garbage-collector']:
    try:
        names[kind]=m['query']([('list',m['BASE']+kind+':read-children-names(child-type=name)')])['list']
    except (ValueError,OSError):
        names[kind]=[]
print(json.dumps(names))
"""

def optional_config(names):
    gc = names.get('garbage-collector') or []
    mem = names.get('memory-pool') or []
    options = {}
    for key,values,choices in [
        ('CLASS_POOL',mem,['CMS_Perm_Gen','PS_Perm_Gen','Perm_Gen','Metaspace']),
        ('OLD_GC',gc,['ConcurrentMarkSweep','PS_MarkSweep','MarkSweepCompact','G1_Old_Generation']),
        ('YOUNG_GC',gc,['ParNew','PS_Scavenge','Copy','G1_Young_Generation'])]:
        for v in choices:
            if v in values:
                options[key]=v
                break
    return options

def validate(s):
    need(s.get('running')==1 and s.get('state')=='running','JBoss is not in running state')
    need(abs(time.time()-s['ts'])<120, 'Stale snapshot')
    pools=s.get('pools',{})
    need(pools and s.get('skipped')==0 and
         all(re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,79}', n) and
             isinstance(p.get('AvailableCount'), int) for n,p in pools.items()),
         'Missing or unreadable standard datasource statistics. Check pool stats and XA/non-XA mode.')
    need(s.get('extended')==1,'Optional counter read failed. Try COLLECT_JDBC=0 or check JVM resources.')
    print('Readable datasources:', ', '.join(sorted(pools)))
    print('JBoss running. Standard pools:',len(pools),' Skipped:',s['skipped'],
          ' Valid capacity estimates:',sum(p.get('valid')==1 for p in pools.values()))


def render(files, cfg_bytes, username, group):
    need(IDENTITY.fullmatch(username) and IDENTITY.fullmatch(group),'Unsupported service identity')
    service = files[SERVICE.name].replace(b'User=appserver\n',('User='+username+'\n').encode())
    tmp = ('d /run/zabbix-jboss 2750 '+username+' '+group+' -\n').encode()
    return {SCRIPT: (files['jboss_snapshot.py'],0o755), ENV: (cfg_bytes,0o600),
            TMP: (tmp,0o644), SERVICE: (service,0o644), TIMER: (files[TIMER.name],0o644)}


def parse_env(raw):
    cfg = {}
    allowed = {'JBOSS_HOME','JAVA_HOME','MANAGEMENT_PORT','SNAPSHOT','COLLECT_JDBC',
               'CLASS_POOL','OLD_GC','YOUNG_GC'}
    for line in raw.decode().splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        k,sep,v = line.partition('=')
        need(sep and k in allowed and k not in cfg and re.fullmatch(r'[a-zA-Z0-9_+./@-]+',v),
             'Unsupported environment entry. Use the manual procedure.')
        cfg[k]=v
    need(cfg.get('SNAPSHOT')==str(SNAP) and 'JBOSS_HOME' in cfg,
         'Expected standard snapshot and explicit JBOSS_HOME')
    need(cfg.get('COLLECT_JDBC','1') in ('0','1'),'Invalid stored COLLECT_JDBC')
    return cfg


def runtime_ok(uid, gid, snapshot=False):
    for p, mode, kind in [(RUNTIME,0o2750,stat.S_ISDIR),(SNAP,0o640,stat.S_ISREG)]:
        if p==SNAP and not snapshot:
            continue
        st = p.lstat()
        need(kind(st.st_mode) and (st.st_uid,st.st_gid,stat.S_IMODE(st.st_mode))==(uid,gid,mode),
             'Unexpected ownership or permissions: '+str(p))


def read_existing(files):
    # Only adopt the known stock v1.2.1 through v1.3.2 layout. Preserve the local env verbatim.
    trusted(APP, True)
    trusted(CFG, True)
    need(set(APP.iterdir())=={SCRIPT} and set(CFG.iterdir())=={ENV}, 'Unexpected files in managed directories')
    for p in (ENV,SCRIPT,TMP,SERVICE,TIMER):
        trusted(p)
    raw = ENV.read_bytes()
    cfg = parse_env(raw)
    rule = TMP.read_text().split()
    need(len(rule)==6,'Unexpected tmpfiles rule')
    name,group = rule[3:5]
    expected = render(files,raw,name,group)
    for p,(data,mode) in expected.items():
        need(p.read_bytes()==data and stat.S_IMODE(p.stat().st_mode)==mode,
             'Modified file or mode. Inspect '+str(p))
    return expected,cfg,name,group


def run(*cmd):
    subprocess.run(cmd, check=True, timeout=100)


def backup(old):
    BACKUPS.mkdir(mode=0o700,parents=True,exist_ok=True)
    trusted(BACKUPS,True)
    dest = Path(tempfile.mkdtemp(prefix=time.strftime('%Y%m%d-%H%M%S-'),dir=BACKUPS))
    for p,(data,mode) in old.items():
        out=dest/p.name
        out.write_bytes(data)
        out.chmod(mode)
        need(out.read_bytes()==data,'Backup verification failed')
    print('Private configuration backup:',dest,flush=True)
    return dest


def put(path, data, mode, replace=False):
    fd,tmp = tempfile.mkstemp(prefix='.setup-', dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(),mode)
            os.fsync(f.fileno())
        if replace:
            os.replace(tmp,path)
        else:
            os.link(tmp,path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def check_service(user, agent, gid):
    run('systemd-tmpfiles','--create',str(TMP))
    runtime_ok(user.pw_uid,gid)
    run('systemd-analyze','verify',str(SERVICE),str(TIMER))
    run('systemctl','daemon-reload')
    run('systemctl','start',SERVICE.name)
    runtime_ok(user.pw_uid,gid,True)
    data=as_user(agent,gid,['/usr/bin/cat',str(SNAP)],{})
    sample = json.loads(data)
    validate(sample)
    return sample


def clear_runtime():
    if os.path.lexists(RUNTIME) and stat.S_ISDIR(RUNTIME.lstat().st_mode):
        if os.path.lexists(SNAP) and stat.S_ISREG(SNAP.lstat().st_mode):
            SNAP.unlink()
        try:
            RUNTIME.rmdir()
        except OSError:
            print('Nonempty runtime directory retained:',RUNTIME)


def apply(new, user, agent, gid, old=None):
    # All changes concern only zabbix-jboss. Never call systemctl on JBoss or the agent.
    remove = new is None
    need(not remove or old, 'No installation to remove')
    created, dirs = [], []
    enabling = False
    if old:
        enabled = system_value(TIMER.name,'UnitFileState')
        active = system_value(TIMER.name,'ActiveState')
        need(enabled in ('enabled','disabled') and active in ('active','inactive'),
             'Inspect previous timer state before continuing')
        backup(old)
    try:
        if old:
            run('systemctl','stop',TIMER.name)
            run('systemctl','stop',SERVICE.name)
        if remove:
            run('systemctl','disable',TIMER.name)
            for p in old:
                p.unlink()
            run('systemctl','daemon-reload')
            clear_runtime()
            for p in (APP,CFG):
                try:
                    p.rmdir()
                except OSError:
                    print('Directory retained:',p)
            return
        if not old:
            for p in (APP,CFG):
                p.mkdir(mode=0o755)
                dirs.append(p)
                p.chmod(0o755)
        for p,(data,mode) in new.items():
            if old and p==ENV:
                continue
            put(p,data,mode,replace=bool(old))
            created.append(p)
        sample = check_service(user,agent,gid)
        enabling=True
        run('systemctl','enable','--now',TIMER.name)
        run('systemctl','is-active','--quiet',TIMER.name)
        return sample
    except BaseException:
        print('Change failed. Attempting rollback.',file=sys.stderr)
        if enabling:
            run('systemctl','disable','--now',TIMER.name)
        if old:
            for p,(data,mode) in old.items():
                put(p,data,mode,replace=True)
            run('systemctl','daemon-reload')
            run('systemctl','enable' if enabled=='enabled' else 'disable',TIMER.name)
            if active=='active':
                run('systemctl','start',TIMER.name)
        else:
            if SERVICE in created:
                subprocess.run(['systemctl','stop',SERVICE.name],timeout=80)
            if TIMER in created:
                clear_runtime()
            for p in reversed(created):
                p.unlink(missing_ok=True)
            for p in reversed(dirs):
                try:
                    p.rmdir()
                except OSError:
                    print('Inspect remaining directory:',p,file=sys.stderr)
            if SERVICE in created:
                run('systemctl','daemon-reload')
        raise



WIDTH = 72
BORDER = '=' * WIDTH
RULE = '-' * WIDTH


def panel(title, lines, stream=None):
    """Write each report together, including when stdout is redirected."""
    print('\n'.join(['', BORDER, title.center(WIDTH).rstrip(), BORDER,
                     *lines, BORDER]), file=stream, flush=True)


def host_guidance(username, snapshot, pools):
    """Compare the detected host to the stock template without editing Zabbix."""
    settings = [
        ('PROC.USER', username, 'appserver'),
        ('SNAPSHOT', str(snapshot), '/run/zabbix-jboss/snapshot.json'),
        ('DS.MATCHES', '.*', '.*'),
        ('DS.NOT_MATCHES', '^$', '^$'),
        ('DS.REQUIRED', '*', '*'),
    ]
    names = sorted(pools)
    width = len('{$JBOSS.ALERTS.ENABLED}')

    def row(key, value):
        return '  ' + ('{$JBOSS.' + key + '}').ljust(width) + ' = ' + value

    required = [row(k, v) for k, v, default in settings if v != default]
    defaults = [row(k, v) for k, v, default in settings if v == default]
    lines = [
        '  Compare effective values in the Zabbix frontend.',
        '  The installer does not edit Zabbix. Enter only the value on the right.',
        '', RULE, ' [1] REQUIRED HOST OVERRIDES', RULE,
        *(required or ['  None. Check for previous host overrides.']),
        '', RULE, ' [2] KEEP TEMPLATE DEFAULTS', RULE,
        *defaults, '',
        '  Leave these inherited unless you need a different policy.',
        '  .* discovers all eligible pools.',
        '  * disables only the required-pool check.',
        '', RULE, ' [3] OPTIONAL ALERT SETTINGS', RULE,
        '  Available datasources:',
        *('    - ' + name for name in names),
        '',
        '  Keep * unless one pool must always be readable.',
    ]
    if len(names) == 1:
        lines += ['  Example only, if this pool is mandatory:', row('DS.REQUIRED', names[0])]
    else:
        lines += ['  To require one pool, set {$JBOSS.DS.REQUIRED} to its exact name.']
    lines += [
        '', '  For quiet testing only, temporarily suppress template alerts:',
        row('ALERTS.ENABLED', '0'),
        '  After checking Latest data, restore the previous value (usually 1).',
    ]
    panel('ZABBIX HOST MACROS', lines)


def check_result(existing):
    command = 'bash install.sh ' + ('--verify' if existing else '--install')
    if not existing:
        # Only echo validated setup values, never arbitrary environment entries.
        opts = []
        for key, pattern in [('MANAGEMENT_PORT', r'[0-9]{1,5}'), ('COLLECT_JDBC', r'[01]')]:
            value = os.getenv(key)
            if value and re.fullmatch(pattern, value):
                opts.append(key + '=' + value)
        command = ' '.join(opts + [command])
    state = 'Existing installation detected.' if existing else 'Ready for a new installation.'
    panel('CHECK OK', ['  No changes. ' + state, '', '  NEXT STEP', '  ' + command])


def setup_result(sample, upgrade):
    panel('UPGRADE SUCCESSFUL' if upgrade else 'INSTALLATION SUCCESSFUL', [
        '  SETUP OK. zabbix-jboss.timer active.', '',
        '  Collector service    : OK',
        '  Systemd timer        : ACTIVE',
        '  Snapshot access      : OK',
        '  Datasources          : ' + str(len(sample['pools'])),
        '  Skipped datasources  : ' + str(sample['skipped']),
        '', '  NEXT STEP', '  bash install.sh --verify',
    ])


# The child opens the snapshot with the agent identity. Never execute a file
# from the application-writable runtime directory or log its raw contents.
READ_SNAPSHOT = """
import os, stat, sys
fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
with os.fdopen(fd, 'rb') as stream:
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_size > 1048576:
        sys.exit(1)
    sys.stdout.buffer.write(stream.read(1048577))
"""


def nonnegative(value):
    return type(value) is int and value >= 0


def check_snapshot(raw, cfg):
    need(len(raw) <= 1048576, 'Snapshot exceeds the verification size limit')
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError('Invalid snapshot JSON. Inspect the collector journal.') from None
    need(isinstance(data, dict) and nonnegative(data.get('ts')), 'Invalid snapshot timestamp')
    age = int(time.time()) - data['ts']
    need(-5 <= age < 120, 'Snapshot age outside the local check window: %d seconds' % age)
    print('[PASS] Snapshot JSON and freshness (%d seconds old)' % age)
    need(data.get('state') == 'running' and data.get('running') == 1, 'JBoss is not running')
    need(nonnegative(data.get('uptime')), 'Missing JVM uptime')
    for field, key in [('heap', 'used'), ('nonheap', 'used'), ('threads', 'thread-count')]:
        section = data.get(field)
        need(isinstance(section, dict) and nonnegative(section.get(key)),
             'Missing JVM metric: ' + field + '.' + key)
    print('[PASS] JVM state, uptime, heap, non-heap and threads')
    pools = data.get('pools')
    need(isinstance(pools, dict) and pools and data.get('skipped') == 0,
         'Missing or skipped standard pools. Check pool statistics and the collector journal.')
    warnings = []
    for name, metrics in pools.items():
        need(re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,79}', name), 'Invalid datasource name')
        need(isinstance(metrics, dict) and nonnegative(metrics.get('AvailableCount'))
             and nonnegative(metrics.get('ActiveCount')), 'Missing JDBC pool counters for ' + name)
        if metrics.get('valid') != 1:
            warnings.append('Capacity estimate unavailable for ' + name)
        if metrics['AvailableCount'] == 0:
            warnings.append('No available capacity for ' + name)
    discovery = data.get('discovery')
    need(isinstance(discovery, list) and len(discovery) == len(pools)
         and all(isinstance(row, dict) and isinstance(row.get('{#DS}'), str) for row in discovery)
         and {row['{#DS}'] for row in discovery} == set(pools),
         'Datasource discovery list does not match the collected pools')
    unit = 'pool' if len(pools) == 1 else 'pools'
    print('[PASS] JDBC pool counters and discovery (%d %s)' % (len(pools), unit))
    if data.get('extended') != 1:
        warnings.append('Optional counter collection incomplete. Inspect the service journal.')
    for option, section, counter in [('OLD_GC', 'oldgc', 'collection-count'),
                                     ('YOUNG_GC', 'younggc', 'collection-count'),
                                     ('CLASS_POOL', 'classmem', 'used')]:
        if cfg.get(option) and not (isinstance(data.get(section), dict)
                                   and nonnegative(data[section].get(counter))):
            warnings.append('Configured counter unavailable: ' + option)
    return pools, warnings


def verify(files):
    """Read installed state only. Do not run the CLI or publish a new snapshot."""
    check_layout(True)
    _, cfg, name, group = read_existing(files)
    print('[PASS] Installed collector, units, configuration and file permissions')
    need(system_value(TIMER.name, 'UnitFileState') == 'enabled'
         and system_value(TIMER.name, 'ActiveState') == 'active',
         'Timer must be enabled and active. Check systemctl status zabbix-jboss.timer')
    print('[PASS] Timer enabled and active')
    need(system_value(SERVICE.name, 'Result') == 'success'
         and system_value(SERVICE.name, 'ActiveState') in ('inactive', 'activating', 'active'),
         'Last collector run failed. Check journalctl -u zabbix-jboss.service -n 12')
    print('[PASS] Collector service result (oneshot can be inactive)')
    user, agent, gid, live_group, home, _, _ = identities()
    need((user.pw_name, live_group) == (name, group), 'Installed and running identities differ')
    need(Path(cfg['JBOSS_HOME']).resolve() == home.resolve(), 'JBOSS_HOME differs from running JVM')
    print('[PASS] One matching standalone Java process and expected service accounts')
    runtime_ok(user.pw_uid, gid, True)
    raw = as_user(agent, gid, PY + ['-c', READ_SNAPSHOT, str(SNAP)], {})
    print('[PASS] Snapshot permissions and read access as ' + agent.pw_name)
    pools, warnings = check_snapshot(raw, cfg)
    host_guidance(name, cfg['SNAPSHOT'], pools)
    status = 'WARNING' if warnings else 'HEALTHY'
    panel('LOCAL VERIFICATION', [
        '  Local monitoring status: ' + status,
        *('  [WARN] ' + warning for warning in warnings),
        '', '  NEXT STEP',
        '  Review the warnings above.' if warnings else '  Check Monitoring > Latest data in Zabbix.',
        '  Delivery and SQL access are untested.',
    ])
    return 2 if warnings else 0



def identities():
    import pwd,grp
    pid,uid,home,jdk,(agent_name,aid,gid),args=inspect_processes()
    user,agent,group=pwd.getpwuid(uid),pwd.getpwuid(aid),grp.getgrgid(gid).gr_name
    need(gid!=0 and uid!=aid,'Expected separate application and agent identities and non-root agent group')
    for name in [user.pw_name,agent.pw_name,group]:
        need(IDENTITY.fullmatch(name),'Unsupported user or group name')
    print('JBoss user:',user.pw_name,' PID:',pid,' Agent:',agent_name,agent.pw_name,' Group:',group)
    return user, agent, gid, group, home, pid, (jdk, args)


def probe(files,existing,show_guidance=True):
    user,agent,gid,group,home,pid,(jdk,args)=identities()
    uid=user.pw_uid
    code=files[SCRIPT.name]
    if existing:
        previous,cfg,name,grpname=existing
        if os.path.lexists(RUNTIME):
            runtime_ok(uid,gid)
        need((user.pw_name,group)==(name,grpname),'Service user or agent group changed')
        need(Path(cfg['JBOSS_HOME']).resolve()==home.resolve(),'JBOSS_HOME changed')
        env_bytes=previous[ENV][0]
        port=cfg.get('MANAGEMENT_PORT','9999')
    else:
        port=port_for(user,home,args,os.getenv('MANAGEMENT_PORT'))
        jdbc=os.getenv('COLLECT_JDBC','1')
        need(jdbc in ('0','1'),'COLLECT_JDBC must be 0 or 1')
        cfg=dict(JBOSS_HOME=str(home), JAVA_HOME=str(jdk), MANAGEMENT_PORT=port,
                 COLLECT_JDBC=jdbc, SNAPSHOT=str(SNAP))
    print('JBOSS_HOME='+str(home), 'JAVA_HOME='+cfg.get('JAVA_HOME','(system Java)'),
          'MANAGEMENT_PORT='+port, sep='\n')
    check_port(pid,port)
    if not existing:
        names=json.loads(as_user(user,user.pw_gid,PY+['-c',DISCOVER],cfg,code))
        cfg.update(optional_config(names))
        env_bytes=''.join(k+'='+v+'\n' for k,v in cfg.items()).encode()
    for k in ('CLASS_POOL','OLD_GC','YOUNG_GC'):
        print(k+'='+cfg.get(k,'(optional, not selected)'))
    sample = json.loads(as_user(user,user.pw_gid,PY+['-'],cfg,code))
    validate(sample)
    if show_guidance:
        host_guidance(user.pw_name, cfg['SNAPSHOT'], sample['pools'])
    return render(files,env_bytes,user.pw_name,group),user,agent,gid


def main(argv):
    action=argv[0] if argv else '--check'
    actions=('--check','--verify','--install','--upgrade','--check-remove','--remove','--help')
    need(len(argv)<=1 and action in actions, 'Expected one of '+' '.join(actions))
    if action=='--help':
        print('bash install.sh [--check|--verify|--install|--upgrade] or bash uninstall.sh [--check|--remove]')
        return
    need(sys.platform=='linux' and sys.version_info>=(3,9),'Requires Linux and Python 3.9+')
    need(os.geteuid()==0,'Run as root from a trusted package')
    import fcntl
    os.umask(0o077)
    removing=action in ('--check-remove','--remove')
    for name in (('systemctl',) if removing or action=='--verify' else ('ss','systemctl','systemd-analyze','systemd-tmpfiles')):
        need(shutil.which(name),'Missing '+name)
    files=sources()
    existing=action in ('--upgrade','--remove','--check-remove') or (action=='--check' and os.path.lexists(SERVICE))
    # Lock an existing directory inode so even --check creates no lock file.
    lock=os.open('/etc/systemd/system',os.O_RDONLY|os.O_DIRECTORY)
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if action=='--verify':
            need(os.path.lexists(SERVICE), 'No standard installation found. Run bash install.sh --check')
            return verify(files)
        check_layout(existing)
        current=read_existing(files) if existing else None
        old=current[0] if current else None
        if removing:
            print('Removal targets:',', '.join(map(str,old)),str(SNAP))
            if action=='--remove':
                apply(None,None,None,None,old)
                print('REMOVE OK. Backups retained.')
            else:
                print('CHECK OK. No changes. Run bash uninstall.sh --remove to back up and remove.')
            return
        plan=probe(files,current,show_guidance=(action=='--check'))
        if action=='--check':
            check_result(current is not None)
            return
        sample = apply(*plan,old=old)
        host_guidance(plan[1].pw_name, SNAP, sample['pools'])
        setup_result(sample, action=='--upgrade')
    finally:
        os.close(lock)


if __name__=='__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        label = '[FAIL] Local monitoring status: FAILED.' if sys.argv[1:]==['--verify'] else 'STOP:'
        panel('CHECK FAILED' if sys.argv[1:]==['--verify'] else 'STOPPED',
              ['  ' + label + ' ' + str(exc)], stream=sys.stderr)
        sys.exit(1)
