"""Validate the exported template structure and optionally cross-check PyYAML."""
import re
import unittest
from pathlib import Path
try:
    import yaml
except ImportError:
    yaml=None


def read_export(text):
    """Parse the restricted block layout of this export when PyYAML is absent."""
    lines=text.splitlines()
    def block(ix,depth):
        seq=lines[ix].strip().startswith('-')
        obj=[] if seq else {}
        while ix<len(lines):
            line=lines[ix]
            indent=len(line)-len(line.lstrip(' '))
            if indent<depth:
                break
            if indent!=depth:
                raise ValueError('invalid nesting')
            token=line.strip()
            ix+=1
            if seq:
                if re.fullmatch("- '(?:[^']|'')*'",token):
                    obj.append(token[3:-1].replace("''","'"))
                    continue
                if token!='-':
                    raise ValueError('invalid list')
                child,ix=block(ix,depth+2)
                obj.append(child)
            else:
                key,sep,val=token.partition(':')
                if not sep or key in obj or not re.fullmatch('[a-zA-Z_0-9]+',key):
                    raise ValueError('invalid key')
                if not val:
                    obj[key],ix=block(ix,depth+2)
                elif re.fullmatch(" '(?:[^']|'')*'",val):
                    obj[key]=val[2:-1].replace("''","'")
                else:
                    raise ValueError('expected a quoted scalar')
        return obj,ix
    result,offset=block(0,0)
    if offset!=len(lines):
        raise ValueError('extra document content')
    if yaml is not None and yaml.safe_load(text)!=result:
        raise ValueError('PyYAML mismatch')
    return result


class Template(unittest.TestCase):
    def setUp(self):
        path=Path(__file__).resolve().parents[1]/'template_jboss_standalone.yaml'
        self.src=path.read_text(encoding='utf8')
        self.z=read_export(self.src)['zabbix_export']
        self.t=self.z['templates'][0]
        self.d=self.t['discovery_rules'][0]

    def test_items(self):
        master=self.t['items'][0]['key']
        self.assertIn('{$JBOSS.SNAPSHOT}',master)
        keys=set()
        for item in self.t['items']+self.d['item_prototypes']+[self.d]:
            self.assertNotIn(item['key'],keys)
            keys.add(item['key'])
            if item.get('type')=='DEPENDENT':
                self.assertEqual(item['master_item']['key'],master)
            for trigger in item.get('triggers',[])+item.get('trigger_prototypes',[]):
                self.assertIn('{$JBOSS.ALERTS.ENABLED}',trigger['expression'])
        for g in self.z['graphs']+self.d['graph_prototypes']:
            for y in g['graph_items']:
                self.assertIn(y['item']['key'],keys)

    def test_macros(self):
        used=set(re.findall(r'\{\$JBOSS\.[A-Z._]+',self.src))
        defined={x['macro'][:-1] for x in self.t['macros']}
        self.assertEqual(used,defined)
        self.assertEqual(self.d['filter']['evaltype'],'AND')

    def widgets(self):
        for page in self.t['dashboards'][0]['pages']:
            for w in page['widgets']:
                yield w, {f['name']: f['value'] for f in w['fields']}

    def widgets(self):
        for page in self.t['dashboards'][0]['pages']:
            for w in page['widgets']:
                yield w, {f['name']: f['value'] for f in w['fields']}

    def test_dashboard(self):
        pages = self.t['dashboards'][0]['pages']
        self.assertEqual([p['name'] for p in pages], [
            'Overview', 'JVM Performance', 'JDBC Connection Pools', 'Diagnostics'])
        names = {g['name'] for g in self.z['graphs'] + self.d['graph_prototypes']}
        refs, used = set(), set()
        for w, f in self.widgets():
            if w['type'] not in ('graph', 'graphprototype'):
                continue
            self.assertEqual(f['graphid.0']['host'], self.t['template'])
            used.add(f['graphid.0']['name'])
            self.assertEqual(f['time_period._reference'], 'DASHBOARD._timeperiod')
            self.assertRegex(f['reference'], r'^[A-Z]{5}$')
            self.assertNotIn(f['reference'], refs)
            refs.add(f['reference'])
        self.assertEqual(len(refs), 8)
        self.assertEqual(names, used)

    def test_widget_layout(self):
        for page in self.t['dashboards'][0]['pages']:
            cells = set()
            for w in page['widgets']:
                x, y, width, height = [int(w[k]) for k in ('x','y','width','height')]
                self.assertTrue(0 <= x < x + width <= 72)
                self.assertTrue(0 <= y < y + height <= 64)
                area = {(i,j) for i in range(x,x+width) for j in range(y,y+height)}
                self.assertFalse(area & cells, w)
                cells.update(area)

    def test_widget_fields(self):
        from collections import Counter
        counts = Counter()
        for w, f in self.widgets():
            counts[w['type']] += 1
            self.assertEqual(len(f), len(w['fields']))
            for field in w['fields']:
                dtype = field['type']
                self.assertIn(dtype, ['STRING','INTEGER','ITEM','GRAPH','GRAPH_PROTOTYPE'])
                if dtype == 'INTEGER':
                    self.assertRegex(field['value'],r'^\d+$')
                if field['name'].endswith('color'):
                    self.assertRegex(field['value'],r'^[A-F0-9]{6}$')
        self.assertEqual(counts, dict(item=15, gauge=3, graph=4, graphprototype=4, topitems=5))

    def test_current_values(self):
        items = {i['key']:i for i in self.t['items']}
        for w,f in self.widgets():
            if w['type'] not in ('gauge','item'):
                continue
            self.assertEqual(f['itemid.0']['host'], self.t['template'])
            item = items[f['itemid.0']['key']]
            self.assertNotEqual(item.get('history'), '0')
            if w['type']=='gauge':
                self.assertEqual(item['units'], '%')
                self.assertEqual((f['min'],f['max']), ('0','100'))
                self.assertEqual([f['show.'+str(i)] for i in range(3)], ['2','4','5'])
            else:
                self.assertEqual(f['show.1'], '3')
                self.assertIn(f['show.0'], ('1','2'))
                if f['show.0']=='1':
                    self.assertTrue(f['description'].startswith('{{ITEM.LASTVALUE}.regrepl('))
                    self.assertNotEqual(f['time_v_pos'],f['desc_v_pos'])
                    self.assertEqual(f['desc_h_pos'],'1')
                else:
                    self.assertNotEqual(f['time_v_pos'], f.get('value_v_pos','1'))
                if 'thresholds.0.threshold' in f:
                    self.assertEqual(item['value_type'], 'UNSIGNED')

    def test_pool_selectors(self):
        from fnmatch import fnmatchcase
        prototypes = self.d['item_prototypes']
        for w,f in self.widgets():
            if w['type']!='topitems':
                continue
            pattern = f['columns.0.items.0']
            self.assertTrue(pattern.startswith('JDBC *: '))
            for pool in ['Orders', 'Billing-02', 'Search.Valid_1']:
                match = [p for p in prototypes if fnmatchcase(p['name'].replace('{#DS}',pool),pattern)]
                self.assertEqual(len(match),1,pattern)
                self.assertEqual(match[0]['name'].replace('{#DS}', '*'),pattern)
            if f['columns.0.display']=='2':
                self.assertEqual(match[0]['units'],'%')
                self.assertEqual((f['columns.0.min'], f['columns.0.max']), ('0','100'))
            self.assertEqual(f['item_ordering_order_by'],'3')
            self.assertEqual(f['item_ordering_order'], '3' if pattern.endswith(('AvailableCount','valid')) else '2')


    def render_label(self, key, raw):
        """Replay the literal replacement pairs in the shipped widget descriptions."""
        import json
        fields = [f for w,f in self.widgets() if f.get('itemid.0',{}).get('key') == key]
        self.assertTrue(fields)
        self.assertEqual(len({f['description'] for f in fields}),1)
        m = re.fullmatch(r'\{\{ITEM\.LASTVALUE\}\.regrepl\((.*)\)\}', fields[0]['description'])
        self.assertIsNotNone(m)
        pairs = json.loads('['+m.group(1)+']')
        self.assertEqual(len(pairs)%2,0)
        for pat,repl in zip(pairs[::2],pairs[1::2]):
            raw = re.sub(pat,repl,raw)
        return raw

    def test_status_labels(self):
        for key,yes,no in [('jbas.running','RUNNING','NOT RUNNING'),
                           ('jbas.extended','COMPLETE','INCOMPLETE')]:
            for val,expected in [('1',yes),('0',no),('1.00',yes),('0.0',no),
                                 ('*UNKNOWN*','*UNKNOWN*'),('10','10')]:
                self.assertEqual(self.render_label(key,val),expected)

    def test_readable_pool_labels(self):
        for val,expected in [('|*|','No readable pools'),('|*|Orders|','Orders'),
                             ('|*|Billing_1|Orders-2|Search.v1|','Billing_1, Orders-2, Search.v1'),
                             ('*UNKNOWN*','*UNKNOWN*')]:
            self.assertEqual(self.render_label('jbas.ds.readable',val),expected)
        self.assertEqual(self.render_label('jbas.ds.readable','|*|'+'a'*80+'|'), 'a'*80)

    def test_integer_widgets(self):
        keys = set()
        for w,f in self.widgets():
            key=f.get('itemid.0',{}).get('key','').split('[')[0]
            if key in ['jbas.threads.thread-count','proc.num','jbas.skipped']:
                self.assertEqual(f['decimal_places'],'0')
                keys.add(key)
        self.assertEqual(len(keys),3)

    def test_visual_ranges(self):
        for w,f in self.widgets():
            if w['type']=='gauge':
                self.assertNotIn('value_arc_color',f)
                self.assertEqual(f['th_show_arc'],'1')
                amber = 85 if f['itemid.0']['key']=='jbas.heap.pct' else 90
                prefix='thresholds.'
            elif w['type']=='topitems' and f['columns.0.display']=='2':
                amber=80
                prefix='columns.0.thresholds.'
            else:
                continue
            bands=[(int(f[prefix+str(i)+'.threshold']),f[prefix+str(i)+'.color']) for i in range(3)]
            self.assertEqual([lo for lo,c in bands],[0,amber,95])
            for n,color in [(0,'129987'),(amber-0.1,'129987'),(amber,'E99B21'),
                            (94.9,'E99B21'),(95,'DF495C'),(100,'DF495C')]:
                self.assertEqual([c for lo,c in bands if n>=lo][-1],color)

    def test_compact_rankings(self):
        for w,f in self.widgets():
            if w['type']=='topitems':
                self.assertEqual(f['show_column_header'],'0')
                self.assertEqual(f['item_ordering_limit'],'5')
                self.assertEqual(w['height'],'3')


    def test_identifiers(self):
        ids=re.findall(r"uuid: '([0-9a-f]{32})'",self.src)
        self.assertEqual(len(ids),len(set(ids)))
        self.assertGreater(len(ids),70)
