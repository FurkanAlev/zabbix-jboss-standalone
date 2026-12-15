"""Offline acceptance checks for installation guidance and local verification."""
import importlib.util
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('verify_setup', ROOT/'setup/jboss_setup.py')
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


class LocalChecks(unittest.TestCase):
    def setUp(self):
        self.stdout = io.StringIO()
        capture = redirect_stdout(self.stdout)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)
        clock = patch.object(s.time, 'time', return_value=1000)
        clock.start()
        self.addCleanup(clock.stop)
        self.data = dict(ts=987, running=1, state='running', uptime=200,
                         heap={'used': 42}, nonheap={'used': 10}, threads={'thread-count': 14},
                         skipped=0, extended=1, discovery=[{'{#DS}': 'Orders'}],
                         pools={'Orders': dict(AvailableCount=91, ActiveCount=11, valid=1)})
        self.user = SimpleNamespace(pw_name='demoapp', pw_uid=111, pw_gid=222)
        self.agent = SimpleNamespace(pw_name='monitor')
        self.cfg = {'JBOSS_HOME': str(ROOT), 'SNAPSHOT': str(s.SNAP)}
        self.states = {(s.TIMER.name, 'UnitFileState'): 'enabled',
                       (s.TIMER.name, 'ActiveState'): 'active',
                       (s.SERVICE.name, 'Result'): 'success',
                       (s.SERVICE.name, 'ActiveState'): 'inactive'}

    def test_stock_values_match_yaml(self):
        s.host_guidance('appserver', '/run/zabbix-jboss/snapshot.json', ['Orders'])
        report = self.stdout.getvalue()
        self.assertIn('None. Check for previous host overrides.', report)
        template = (ROOT/'template_jboss_standalone.yaml').read_text(encoding='utf-8')
        values = [line.strip().split(' = ') for line in report.splitlines() if ' = ' in line]
        self.assertEqual(len(values), 5)
        for macro, value in values:
            self.assertIn("macro: '%s'\n          value: '%s'" % (macro, value), template)

    def test_one_pool_is_optional(self):
        s.host_guidance('demoapp', '/run/zabbix-jboss/snapshot.json', ['Orders'])
        required, rest = self.stdout.getvalue().split('KEEP TEMPLATE DEFAULTS')
        self.assertIn('{$JBOSS.PROC.USER} = demoapp', required)
        self.assertNotIn('DS.', required)
        self.assertNotIn('SNAPSHOT', required)
        self.assertIn('{$JBOSS.DS.REQUIRED} = *', rest)
        self.assertIn('Available choices: Orders', rest)
        self.assertNotIn('DS.REQUIRED} = Orders', rest)

    def test_two_pools_and_custom_path(self):
        s.host_guidance('appserver', '/tmp/example.json', ['Search', 'Orders'])
        required, rest = self.stdout.getvalue().split('KEEP TEMPLATE DEFAULTS')
        self.assertIn('SNAPSHOT} = /tmp/example.json', required)
        self.assertIn('Available choices: Orders, Search', rest)

    def test_bad_json(self):
        for raw in (b'{', b'null', b'[]', b' ' * 1048577):
            with self.assertRaises(ValueError):
                s.check_snapshot(raw, {})

    def test_missing_or_stale_data(self):
        for key, value in [('ts', 880), ('ts', 1006), ('ts', None), ('running', 0),
                           ('state', 'starting'), ('heap', {}), ('threads', None),
                           ('uptime', -1), ('skipped', 1), ('pools', {}), ('discovery', []),
                           ('discovery', [{'{#DS}': 'Other'}])]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                s.check_snapshot(json.dumps(dict(self.data, **{key: value})).encode(), {})

    def test_bad_counter(self):
        for bad in (True, -1, '0', None):
            self.data['pools']['Orders']['AvailableCount'] = bad
            with self.assertRaises(ValueError):
                s.check_snapshot(json.dumps(self.data).encode(), {})

    def test_optional_metrics(self):
        self.data['extended'] = 0
        self.data['pools']['Orders'].update(valid=0, AvailableCount=0)
        _, warnings = s.check_snapshot(json.dumps(self.data).encode(), {'OLD_GC': 'Example'})
        self.assertEqual(len(warnings), 4)

    def verify(self, group='agent', read_error=None):
        live = (self.user, self.agent, 333, group, ROOT, '45', (ROOT, []))
        with patch.object(s, 'check_layout'), \
             patch.object(s, 'read_existing', return_value=({}, self.cfg, 'demoapp', 'agent')), \
             patch.object(s, 'identities', return_value=live), \
             patch.object(s, 'system_value', side_effect=lambda *args: self.states[args]), \
             patch.object(s, 'runtime_ok') as permissions, \
             patch.object(s, 'as_user', return_value=json.dumps(self.data).encode(),
                          side_effect=read_error) as read, \
             patch.object(s, 'run') as run, patch.object(s, 'apply') as apply, \
             patch.object(s, 'probe') as probe:
            result = s.verify(s.sources())
            permissions.assert_called_once_with(111, 333, True)
            read.assert_called_once_with(self.agent, 333, s.PY+['-c', s.READ_SNAPSHOT, str(s.SNAP)], {})
            compile(s.READ_SNAPSHOT, 'read_snapshot', 'exec')
            run.assert_not_called()
            apply.assert_not_called()
            probe.assert_not_called()
            return result

    def test_inactive_oneshot_is_normal(self):
        self.assertEqual(self.verify(), 0)
        self.assertIn('HEALTHY', self.stdout.getvalue())

    def test_warning_exit(self):
        self.data['pools']['Orders']['valid'] = 0
        self.assertEqual(self.verify(), 2)
        self.assertIn('WARNING', self.stdout.getvalue())

    def test_service_and_timer_failures(self):
        for key, good in list(self.states.items()):
            self.states[key] = 'failed'
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify()
            self.states[key] = good

    def test_permissions_and_identity(self):
        with self.assertRaises(PermissionError):
            self.verify(read_error=PermissionError())
        with self.assertRaises(ValueError):
            self.verify(group='other')

    def test_verify_command(self):
        fake = SimpleNamespace(LOCK_EX=1, LOCK_NB=2, flock=Mock())
        with patch.dict(sys.modules, {'fcntl': fake}), patch.object(sys, 'platform', 'linux'), \
             patch.object(s.os, 'geteuid', create=True, return_value=0), patch.object(s.os, 'umask'), \
             patch.object(s.os, 'open'), patch.object(s.os, 'close'), \
             patch.object(s.os, 'O_DIRECTORY', create=True, new=1), \
             patch.object(s.os.path, 'lexists', return_value=True), \
             patch.object(s.shutil, 'which', return_value='present'), \
             patch.object(s, 'verify', return_value=2) as verify, patch.object(s, 'apply') as apply:
            self.assertEqual(s.main(['--verify']), 2)
            verify.assert_called_once()
            apply.assert_not_called()
        self.assertIn('--verify', (ROOT/'install.sh').read_text(encoding='utf-8'))
        s.main(['--help'])
        self.assertIn('--verify', self.stdout.getvalue())

    def test_preflight(self):
        live = (self.user, self.agent, 333, 'agent', ROOT, '45', (ROOT, []))
        with patch.object(s, 'identities', return_value=live), patch.object(s, 'check_port'), \
             patch.object(s, 'port_for', return_value='9999'), patch.object(s, 'optional_config', return_value={}), \
             patch.object(s, 'as_user', side_effect=[b'{}', json.dumps(self.data).encode()]):
            s.probe(s.sources(), None)
        for line in ('REQUIRED HOST OVERRIDES', 'KEEP TEMPLATE DEFAULTS', 'OPTIONAL ALERT SETTINGS'):
            self.assertIn(line, self.stdout.getvalue())

    def test_quick_start_sequence(self):
        guide = (ROOT/'QUICKSTART.md').read_text(encoding='utf-8')
        self.assertEqual(guide.count('# Monitor your first JBoss'), 1)
        headings = [line.split()[1] for line in guide.splitlines() if line.startswith('## ')]
        self.assertEqual(headings, ['1.', '2.', '3.', '4.', '5.', 'If'])
        self.assertEqual(guide.count('bash install.sh --install &&'), 1)
        self.assertIn(r'^Orders\.EU$', guide)
