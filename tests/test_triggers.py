"""Replay the exported trigger expressions. This is a limited model, not a Zabbix server."""
import ast
import operator
import re
import unittest
from pathlib import Path
from test_template import read_export

DOC = read_export((Path(__file__).resolve().parents[1]/'template_jboss_standalone.yaml').read_text(encoding='utf-8'))
T = DOC['zabbix_export']['templates'][0]
LLD = T['discovery_rules'][0]
MACROS = {m['macro']:m['value'] for m in T['macros']}
ALL = T['items']+LLD['item_prototypes']
PROC = next(i['key'] for i in ALL if i['key'].startswith('proc.num['))
TR = []
for obj in ALL+[LLD]:
    TR.extend(obj.get('triggers',[])+obj.get('trigger_prototypes',[]))
RULES = {r['name'].split(': ',1)[1]:r for r in TR}
WARN='Sustained high utilization'
HIGH='Sustained critical utilization'
EMPTY='No available capacity'
REQUIRED='Required datasource missing or unreadable'
STALE='Missing or stale snapshot'
ABSENT='Java process absent'
DS='jbas.ds.'
PCT=DS+'pct_est[{#DS}]'
FREE=DS+'AvailableCount[{#DS}]'
OPS={ast.Gt:operator.gt,ast.GtE:operator.ge,ast.Lt:operator.lt,ast.LtE:operator.le,ast.Eq:operator.eq}

def logic(node):
    if isinstance(node,ast.Constant) and type(node.value) in (int,float):return node.value
    if isinstance(node,ast.UnaryOp) and isinstance(node.op,ast.USub):return -logic(node.operand)
    if isinstance(node,ast.BoolOp):
        fn=all if isinstance(node.op,ast.And) else any
        return fn(logic(child) for child in node.values)
    if isinstance(node,ast.Compare) and len(node.ops)==1:
        return OPS[type(node.ops[0])](logic(node.left),logic(node.comparators[0]))
    if isinstance(node,ast.BinOp) and isinstance(node.op,ast.Sub):
        return logic(node.left)-logic(node.right)
    raise ValueError(ast.dump(node))

def seconds(v):
    return int(v[:-1])*{'m':60,'s':1}[v[-1]]

class Replay:
    def __init__(self):
        self.clock=100000
        self.history={}
        self.macros=MACROS.copy()
        self.active=set()

    def add(self,key,value):
        self.history.setdefault(key,[]).append((self.clock,value))

    def expr(self,s):
        s=s.replace('/'+T['template']+'/'+PROC,'/process')
        s=s.replace('/'+T['template']+'/','/')
        s=s.replace(':"{#DS}"','')
        for k,v in self.macros.items():
            s=s.replace(k,v)
        def f(m):
            fn,key,params=m.groups()
            data=self.history.get(key,[])
            p=params.lstrip(',').split(',')
            if fn=='nodata':
                return str(int(not data or self.clock-data[-1][0]>=seconds(p[0])))
            if fn=='fuzzytime':
                return str(int(bool(data) and abs(data[-1][0]-data[-1][1])<=seconds(p[0])))
            if fn=='change':
                return str(data[-1][1]-data[-2][1] if len(data)>1 else 0)
            if p[0].startswith('#'):
                view=data[-int(p[0][1:]):]
            else:
                view=[x for x in data if x[0]>self.clock-seconds(p[0])]
            values=[v for _,v in view]
            if fn=='count':
                if len(p)==1:return str(len(values))
                if p[1]=='"lt"':return str(sum(v<float(p[2]) for v in values))
                if p[1]=='"like"':return str(sum(p[2].strip('"') in v for v in values))
                raise ValueError(p)
            return str({'max':max,'min':min}[fn](values))
        s=re.sub(r'(\w+)\(/([^,()]+)([^()]*)\)',f,s)
        s=re.sub(r'(?<![<>])=', '==', s)
        return logic(ast.parse(s,mode='eval').body)

    def tick(self,label):
        rule=RULES[label]
        if any(x['name'].split(': ',1)[1] in self.active for x in rule.get('dependencies',[])):
            return label in self.active
        if self.expr(rule['expression']):
            self.active.add(label)
        elif self.expr(rule.get('recovery_expression','1')):
            self.active.discard(label)
        return label in self.active

    def series(self,key,label,values,interval=61):
        results=[]
        for v in values:
            self.clock+=interval
            self.add(key,v)
            results.append(self.tick(label))
        return results

    def pool(self,values,step=61):
        result=[]
        for value in values:
            self.clock+=step
            self.add(PCT,value)
            self.add(FREE,100-value)
            active=[k for k in (EMPTY,HIGH,WARN) if self.tick(k)]
            if len(active)>1: raise AssertionError(active)
            result.append(active[0] if active else None)
        return result

class TriggerTests(unittest.TestCase):
    def test_graph(self):
        self.assertEqual(len(TR),13)
        self.assertEqual(len(RULES),13)
        full={x['name']:x for x in TR}
        self.assertEqual(sum('recovery_expression' in x for x in TR),11)
        def visit(r,seen):
            self.assertNotIn(r['name'],seen)
            self.assertIn('{$JBOSS.ALERTS.ENABLED}',r['expression'])
            if 'recovery_expression' in r:
                self.assertEqual(r['recovery_mode'],'RECOVERY_EXPRESSION')
                self.assertIn('{$JBOSS.ALERTS.ENABLED}=0',r['recovery_expression'])
            for parent in r.get('dependencies',[]):
                actual=full[parent['name']]
                for k in ('expression','recovery_expression'):
                    self.assertEqual(actual.get(k),parent.get(k))
                visit(actual,seen|{r['name']})
        for r in TR:visit(r,set())

    def test_spikes(self):
        self.assertEqual(Replay().pool([20,99,100,10,99,70]),[None]*6)

    def test_warning_boundary(self):
        r=Replay()
        self.assertEqual(r.pool([80]*5),[None]*4+[WARN])
        self.assertEqual(r.pool([79,76,75,74,74]),[WARN]*4+[None])

    def test_escalation(self):
        r=Replay()
        self.assertEqual(r.pool([81]*5+[96]*3)[-3:],[WARN,WARN,HIGH])
        self.assertEqual(r.pool([100,100,100]),[HIGH,EMPTY,EMPTY])
        self.assertEqual(r.pool([99,99,91,91]),[EMPTY,HIGH,HIGH,WARN])
        self.assertEqual(r.pool([20,25]),[WARN,None])

    def test_direct_exhaustion(self):
        r=Replay()
        self.assertEqual(r.pool([100]*7),[None]+[EMPTY]*6)
        self.assertEqual(r.pool([98,100,98,98]),[EMPTY,EMPTY,EMPTY,HIGH])
        self.assertEqual(r.pool([2,0]),[HIGH,None])

    def test_high_boundary(self):
        r=Replay()
        self.assertEqual(r.pool([95,95,95,94,97,94]),[None,None,HIGH,HIGH,HIGH,WARN])

    def test_irregular_polling(self):
        r=Replay()
        self.assertEqual(r.pool([99,99,99],90)[-1],HIGH)
        self.assertEqual(Replay().pool([99,99,99],181)[-1],None)
        self.assertEqual(Replay().pool([81]*5,90)[-1],WARN)

    def test_tier_separation_with_gaps(self):
        import random
        rng=random.Random(700)
        for _ in range(40):
            r=Replay()
            for _ in range(80):
                r.pool([rng.choice([0,74,75,80,84,90,94,95,96,99,100,100])],
                       rng.choice([60,60,90,120,300]))

    def test_pool_overrides(self):
        r=Replay()
        r.macros['{$JBOSS.POOL.WARN}']='65'
        r.macros['{$JBOSS.POOL.HIGH}']='85'
        self.assertEqual(r.pool([65]*5)[-1],WARN)
        self.assertEqual(r.pool([85]*3)[-1],HIGH)

    def test_memory(self):
        for key,label,v in [('heap','Heap',85),('classmem','Class memory',90)]:
            r=Replay()
            seq=r.series('jbas.'+key+'.pct',label+' utilization high',[v]*10+[v-1,v-5,v-6,v-6])
            self.assertEqual(seq,[False]*9+[True]*4+[False])

    def test_memory_no_false_recovery_on_gap(self):
        r=Replay()
        label='Heap utilization high'
        r.series('jbas.heap.pct',label,[92]*10)
        r.clock+=500
        self.assertEqual(r.series('jbas.heap.pct',label,[40,40]),[True,False])

    def test_exact_required(self):
        r=Replay()
        r.macros['{$JBOSS.DS.REQUIRED}']='Orders'
        self.assertEqual(r.series('jbas.ds.readable',REQUIRED,['|*|Orders2|']*2+['|*|Orders|']*2),[False,True,True,False])
        self.assertFalse(Replay().series('jbas.ds.readable',REQUIRED,['|*|']*3)[-1])

    def test_switch(self):
        r=Replay()
        r.pool([85]*5)
        r.macros['{$JBOSS.ALERTS.ENABLED}']='0'
        self.assertEqual(r.pool([85,99,99,99,100,100]),[None]*6)

    def test_process_priority(self):
        r=Replay()
        self.assertEqual(r.series('process',ABSENT,[0,0]),[False,True])
        self.assertFalse(r.tick(STALE))
        self.assertEqual(r.series('process',ABSENT,[1,1]),[True,False])
        self.assertTrue(r.tick(STALE))
        r.add('jbas.ts',r.clock)
        self.assertFalse(r.tick(STALE))

    def test_age_and_clock(self):
        r=Replay()
        r.add('jbas.ts',r.clock-280)
        self.assertTrue(r.tick(STALE))
        r.add('jbas.ts',r.clock)
        self.assertFalse(r.tick(STALE))
        r.clock+=241
        self.assertTrue(r.tick(STALE))

    def test_other_flags(self):
        for key,k,values in [('jbas.running','Server not in running state',[0,0,1,1]),
                              ('jbas.skipped','Some datasources skipped',[2,1,0,0]),
                              ('jbas.extended','Extended metrics unavailable',[0,0,1,1]),
                              (DS+'valid[{#DS}]','Capacity calculation unavailable',[0,0,1,1])]:
            self.assertEqual(Replay().series(key,k,values),[False,True,True,False])

    def test_restart(self):
        self.assertEqual(Replay().series('jbas.uptime','JVM restart detected',[500,561,5,66]),[False,False,True,False])
