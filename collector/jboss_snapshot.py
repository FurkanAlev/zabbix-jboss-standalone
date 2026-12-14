#!/usr/bin/python3
"""JBoss AS 7.1, Python 3.9+. CLI local authentication, read-only operations."""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOME = Path(os.getenv('JBOSS_HOME', '/opt/jboss'))
JAVA = os.getenv('JAVA_HOME','')
PORT = os.getenv('MANAGEMENT_PORT','9999')
OUT = Path(os.getenv('SNAPSHOT','/run/zabbix-jboss/snapshot.json'))
LIMIT = 32
OPTIONAL = {
    'classmem': ('memory-pool', os.getenv('CLASS_POOL',''), ':read-attribute(name=usage)'),
    'oldgc': ('garbage-collector', os.getenv('OLD_GC',''), ':read-resource(include-runtime=true)'),
    'younggc': ('garbage-collector', os.getenv('YOUNG_GC',''), ':read-resource(include-runtime=true)'),
}
BASE = '/core-service=platform-mbean/type='
DS = '/subsystem=datasources'
READ = ':read-resource(include-runtime=true)'
POOL = 'InUseCount ActiveCount AvailableCount AverageBlockingTime AverageCreationTime CreatedCount DestroyedCount MaxCreationTime MaxUsedCount MaxWaitTime TimedOut TotalBlockingTime TotalCreationTime'.split()
JDBC = ['PreparedStatementCache' + x for x in ('AccessCount','AddCount','CurrentSize','DeleteCount','HitCount','MissCount')]
THREAD = 'thread-count peak-thread-count daemon-thread-count total-started-thread-count'.split()
SAFE = re.compile(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,79}')
ATTR = ':read-attribute(name={})'
JVM = [
    ('state', ATTR.format('server-state')),
    ('uptime', BASE+'runtime'+ATTR.format('uptime')),
    ('heap', BASE+'memory'+ATTR.format('heap-memory-usage')),
    ('nonheap', BASE+'memory'+ATTR.format('non-heap-memory-usage')),
    ('threads', BASE+'threading'+READ),
    ('names', DS+':read-children-names(child-type=data-source)'),
]

def targets(r):
    if not isinstance(r['names'],list):
        raise ValueError('invalid datasource list')
    safe=sorted(set(n for n in r['names'] if isinstance(n,str) and SAFE.fullmatch(n)))
    return safe[:LIMIT]


def commands(names, extra=True):
    jobs=list(JVM)
    for name in names:
        if not isinstance(name,str) or not SAFE.fullmatch(name):
            raise ValueError('unsafe datasource name')
        prefix=DS+'/data-source='+name
        jobs.extend([(name+'.max',prefix+ATTR.format('max-pool-size')),
                     (name+'.min',prefix+ATTR.format('min-pool-size')),
                     (name+'.pool',prefix+'/statistics=pool'+READ)])
        if extra and os.getenv('COLLECT_JDBC','1')=='1':
            jobs.append((name+'.jdbc',prefix+'/statistics=jdbc'+READ))
    if extra:
        for key,(kind,resource,operation) in OPTIONAL.items():
            if not resource:
                continue
            if not SAFE.fullmatch(resource):
                raise ValueError('invalid JVM resource name')
            jobs.append((key,BASE+kind+'/name='+resource+operation))
    return jobs


# Convert just the restricted DMR subset returned by the queries above.
# Never eval CLI output. Do not pass CLI output or error messages to the agent.
TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|=>|\bundefined\b|(-?\d+)L\b')
def parse(raw, jobs):
    raw = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', raw)
    def convert(m):
        s = m[0]
        if s.startswith('"'):
            return s
        return m[1] or (':' if s == '=>' else 'null')
    data = TOKEN.sub(convert,raw)
    pos = 0
    result = {}
    for label,_ in jobs:
        match = re.search(r'\{\s*"outcome"\s*:',data[pos:])
        if not match:
            raise ValueError('missing response for '+label)
        obj,pos = json.JSONDecoder().raw_decode(data,pos+match.start())
        if obj.get('outcome') != 'success' or 'result' not in obj:
            raise ValueError('operation failed: '+label)
        result[label]=obj['result']
    if re.search(r'\{\s*"outcome"\s*:',data[pos:]):
        raise ValueError('unexpected response count')
    return result

def query(jobs):
    if not PORT.isdigit() or not 1<=int(PORT)<=65535 or not HOME.is_absolute():
        raise ValueError('invalid local controller port or home')
    env = dict(os.environ,JBOSS_HOME=str(HOME),LC_ALL='C')
    if JAVA:
        env['JAVA_HOME']=JAVA
    else:
        env.pop('JAVA_HOME',None)
    with tempfile.TemporaryDirectory(prefix='as7-') as td:
        f = Path(td)/'metrics.cli'
        f.write_text(''.join(cmd+'\n' for _,cmd in jobs),encoding='ascii')
        p = subprocess.Popen(['/bin/sh',str(HOME/'bin/jboss-cli.sh'),
            '--connect','--controller=127.0.0.1:'+PORT,'--file='+str(f)],
            cwd=str(HOME/'bin'),env=env,stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
        try:
            stdout,_ = p.communicate(timeout=11)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.communicate()
            raise ValueError('local CLI timeout')
        result=parse(stdout.decode('utf-8','replace'),jobs)
        if p.returncode:
            raise ValueError('CLI exit code '+str(p.returncode))
        return result

def number(x):
    if type(x) is int and x>=0:
        return x
    if isinstance(x,str) and re.fullmatch(r'[0-9]+',x):
        return int(x)
    raise ValueError('missing or invalid numeric counter')

def counters(x,keys):
    return {k:number(x[k]) for k in keys if x.get(k) not in (None,-1,'-1')}


def stats(r,n):
    pool=counters(r[n+'.pool'],POOL)
    for key in ('min','max'):
        if r.get(n+'.'+key) is not None:
            pool[key]=number(r[n+'.'+key])
    if n+'.jdbc' in r:
        pool.update(counters(r[n+'.jdbc'],JDBC))
    limit,free,active=pool.get('max'),pool.get('AvailableCount'),pool.get('ActiveCount')
    busy=pool.get('InUseCount')
    if busy is None and limit and free is not None:
        busy=limit-free
    pool['valid']=int(bool(limit and busy is not None and active is not None and
                          free is not None and free<=limit and 0<=busy<=active<=limit))
    if pool['valid']:
        pool.update(busy_est=busy,idle_est=active-busy,pct_est=round(100*busy/limit,3))
    return pool


def build(r,names,extended):
    if not isinstance(r['state'],str):
        raise ValueError('invalid server state')
    selected=targets(r)
    out=dict(ts=int(time.time()),state=r['state'],running=int(r['state']=='running'),
             uptime=number(r['uptime'])//1000,threads=counters(r['threads'],THREAD),
             pools={},discovery=[],names=selected,extended=int(extended))
    for part in ('heap','nonheap','classmem'):
        if part in r and isinstance(r[part],dict):
            mem=counters(r[part],['used','committed','max'])
            if mem.get('max') and 'used' in mem:
                mem['pct']=round(100*mem['used']/mem['max'],3)
            out[part]=mem
    for gc in ('oldgc','younggc'):
        if gc in r and isinstance(r[gc],dict):
            out[gc]=counters(r[gc],['collection-count','collection-time'])
    for key,(_,resource,_) in OPTIONAL.items():
        if resource and not out.get(key):
            out['extended']=0
    for n in selected:
        if n in names and isinstance(r.get(n+'.pool'),dict):
            out['pools'][n]=stats(r,n)
            out['discovery'].append({'{#DS}':n})
    out['skipped']=len(r['names'])-sum('AvailableCount' in v for v in out['pools'].values())
    return out


def collect(cached=None,basic=False):
    # Cold start: discover first. Normally a single invocation per cycle.
    if cached is None:
        base=query(JVM)
        cached=targets(base)
    names=cached
    for attempt in range(2):
        jobs=commands(names,not basic)
        try:
            r=query(jobs)
        except ValueError as err:
            print('CLI batch failed, retrying core counters:',err,file=sys.stderr)
            base=query(JVM)
            names=targets(base)
            try:
                return build(query(commands(names,False)),names,False)
            except ValueError as err:
                print('Pool batch unavailable:',err,file=sys.stderr)
                return build(base,[],False)
        if targets(r)==names:
            break
        names=targets(r)
    return build(r,names,not basic)


def publish(obj):
    if not OUT.is_absolute() or OUT.suffix!='.json':
        raise ValueError('snapshot must be an absolute .json path')
    fd,path=tempfile.mkstemp(dir=str(OUT.parent),prefix='.metrics-')
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            json.dump(obj,stream,allow_nan=False,separators=(',',':'))
            stream.flush()
            os.fchmod(stream.fileno(),0o640)
        os.replace(path,OUT)
    finally:
        if os.path.exists(path):
            os.unlink(path)


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--publish',action='store_true',help='write the snapshot atomically')
    ap.add_argument('--basic',action='store_true',help='skip optional GC, class memory and JDBC details')
    args=ap.parse_args()
    cached=None
    if args.publish:
        try:
            previous=json.loads(OUT.read_text(encoding='utf-8'))
            cached=targets(previous)
        except (OSError,ValueError,TypeError,KeyError):
            pass
    data=collect(cached,args.basic)
    if args.publish:
        publish(data)
    else:
        print(json.dumps(data,indent=2,sort_keys=True))


if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,KeyError,TypeError,AttributeError) as err:
        print('Collection failed:',err,file=sys.stderr)
        sys.exit(1)
