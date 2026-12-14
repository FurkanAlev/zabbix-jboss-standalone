"""Offline tests. Only synthetic resources are used."""
import importlib.util
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

file = Path(__file__).resolve().parents[1]/'collector'/'jboss_snapshot.py'
spec=importlib.util.spec_from_file_location('snapshot', file)
s=importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


def sample(names=('Orders','Search')):
    r=dict(state='running',uptime=9000123,names=list(names),
           threads={'thread-count':12},heap=dict(used=200,max=800),
           nonheap=dict(used=55,max=-1))
    for name in names:
        r[name+'.max']=20
        r[name+'.min']=2
        r[name+'.pool']=dict(ActiveCount='9',AvailableCount='16')
        r[name+'.jdbc']={'PreparedStatementCacheHitCount':'8'}
    return r


class Snapshot(unittest.TestCase):
    def setUp(self):
        reset=patch.object(s,'OPTIONAL',{})
        reset.start()
        self.addCleanup(reset.stop)
        env=patch.dict(os.environ,{'COLLECT_JDBC':'1'})
        env.start()
        self.addCleanup(env.stop)

    def test_dmr(self):
        jobs=s.commands(['Orders','Search'])
        data=sample()
        raw=''.join(json.dumps(dict(outcome='success',result=data[k])).replace(
             '": ','" => ').replace('9000123','9000123L')+'\n' for k,_ in jobs)
        self.assertEqual(s.parse(raw,jobs),data)
        for v in (raw+raw,raw[:-10],raw.replace('success','failed')):
            with self.assertRaises(ValueError):
                s.parse(v,jobs)

    def test_read_only(self):
        for _,cmd in s.commands(['Orders']):
            self.assertRegex(cmd,r':read-(attribute|resource|children-names)\(')
            self.assertNotIn('recursive',cmd)

    def test_two_pools(self):
        out=s.build(sample(),['Orders','Search'],True)
        self.assertEqual(out['discovery'],[{'{#DS}':'Orders'},{'{#DS}':'Search'}])
        self.assertEqual(out['heap']['pct'],25)
        self.assertNotIn('pct',out['nonheap'])
        p=out['pools']['Orders']
        self.assertEqual((p['busy_est'],p['idle_est'],p['pct_est']),(4,5,20))

    def test_direct_counter(self):
        r=sample()
        r['Search.pool']['InUseCount']='2'
        self.assertEqual(s.stats(r,'Search')['busy_est'],2)

    def test_full(self):
        r=sample()
        r['Orders.pool'].update(ActiveCount=20,AvailableCount=0)
        self.assertEqual(s.stats(r,'Orders')['pct_est'],100)

    def test_unknown_max(self):
        r=sample()
        r['Orders.max']=None
        self.assertNotIn('pct_est',s.stats(r,'Orders'))

    def test_inconsistent(self):
        r=sample()
        r['Search.pool']['AvailableCount']=55
        self.assertEqual(s.stats(r,'Search')['valid'],0)

    def test_no_pool(self):
        with patch.object(s,'query',return_value=sample([])):
            self.assertEqual(s.collect()['discovery'],[])

    def test_new_pool(self):
        with patch.object(s,'query',side_effect=[sample(),sample()]) as f:
            self.assertEqual(len(s.collect(['Search'])['pools']),2)
            self.assertEqual(f.call_count,2)

    def test_removed_pool(self):
        live=sample(['Search'])
        with patch.object(s,'query',side_effect=[ValueError('resource removed'),live,live]):
            result=s.collect(['Orders','Search'])
        self.assertEqual(list(result['pools']),['Search'])
        self.assertEqual(result['extended'],0)

    def test_unreadable_pool(self):
        with patch.object(s,'query',side_effect=[ValueError('failed'),sample(),ValueError('failed')]):
            out=s.collect(['Search'])
        self.assertEqual(out['skipped'],2)
        self.assertEqual(out['pools'],{})

    def test_sanitization(self):
        for name in ('bad/name','unknown:operation','two\nlines','', 'x'*81):
            self.assertNotIn(name,s.targets(dict(names=[name])))
            with self.assertRaises(ValueError):
                s.commands([name])
        self.assertEqual(len(s.targets(dict(names=['P'+str(i) for i in range(48)]))),32)

    def test_optional_resources(self):
        opts={'classmem':('memory-pool','ClassPool',s.ATTR.format('usage')),
              'oldgc':('garbage-collector','MajorGC',s.READ)}
        with patch.object(s,'OPTIONAL',opts):
            r=sample()
            r.update(classmem=dict(used=3,max=12),oldgc={'collection-count':9})
            self.assertIn('MajorGC',s.commands([])[-1][1])
            self.assertEqual(s.build(r,[],True)['classmem']['pct'],25)
            self.assertEqual(s.build(r,[],True)['oldgc']['collection-count'],9)

    @unittest.skipUnless(hasattr(os,'fchmod'),'POSIX permissions')
    def test_atomic_output(self):
        with tempfile.TemporaryDirectory() as td:
            dest=Path(td)/'metrics.json'
            with patch.object(s,'OUT',dest):
                s.publish({'ts':2})
                self.assertEqual(stat.S_IMODE(dest.stat().st_mode),0o640)
                with self.assertRaises(ValueError):
                    s.publish({'ts':float('nan')})
                self.assertEqual(json.loads(dest.read_text()),{'ts':2})


if __name__=='__main__':
    unittest.main()
