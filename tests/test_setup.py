"""Synthetic installer tests. No real systemd, JBoss, or host configuration changes."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('jboss_setup', ROOT/'setup/jboss_setup.py')
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


def sample(**updates):
    data = dict(ts=int(time.time()), state='running', running=1, skipped=0, extended=1,
                pools={'Demo': {'AvailableCount': 12, 'valid': 1}})
    return dict(data, **updates)


class Setup(unittest.TestCase):
    def setUp(self):
        ctx = contextlib.ExitStack()
        self.addCleanup(ctx.close)
        ctx.enter_context(contextlib.redirect_stdout(io.StringIO()))
        ctx.enter_context(contextlib.redirect_stderr(io.StringIO()))
        d = Path(ctx.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.root = d
        self.user = SimpleNamespace(pw_name='demo', pw_uid=1001, pw_gid=1001)
        self.agent = SimpleNamespace(pw_name='monitor', pw_uid=1002, pw_gid=1002)
        ctx.enter_context(patch.multiple(s, APP=d/'app', CFG=d/'config', RUNTIME=d/'runtime',
                          SNAP=d/'runtime/snapshot.json', ENV=d/'config/collector.env',
                          SCRIPT=d/'app/jboss_snapshot.py', SERVICE=d/'zabbix-jboss.service',
                          TIMER=d/'zabbix-jboss.timer', TMP=d/'tmpfiles.conf', LEGACY=(),
                          PROC=d/'proc', BACKUPS=d/'backups'))
        self.raw = b'# operator comment\nJBOSS_HOME=/opt/server\nSNAPSHOT='+str(s.SNAP).encode()+b'\n'
        self.files = s.sources()
        self.layout = s.render(self.files,self.raw,'demo','monitor')
        self.plan = (self.layout,self.user,self.agent,1002)
        self.run = ctx.enter_context(patch.object(s,'run'))
        ctx.enter_context(patch.object(s,'trusted'))
        ctx.enter_context(patch.object(s,'system_value',side_effect=lambda _,key:
                                      {'UnitFileState':'enabled','ActiveState':'active'}[key]))
        ctx.enter_context(patch.object(s,'check_service'))
        ctx.enter_context(patch.object(s.subprocess,'run'))
        if os.name != 'posix':
            ctx.enter_context(patch.object(os,'fchmod',create=True))
            # Windows rename fails if the destination exists, like our no-clobber link.
            ctx.enter_context(patch.object(os,'link',side_effect=os.rename))

    def test_package_checksums(self):
        self.assertEqual(len(self.files),3)
        with patch.object(s,'EXPECTED',{'collector/jboss_snapshot.py':'0'*64}):
            with self.assertRaises(ValueError):
                s.sources()

    def test_valid_and_bad_snapshots(self):
        s.validate(sample())
        for bad in (dict(skipped=1),dict(running=0),dict(pools={}),dict(extended=0),
                    dict(ts=0),dict(pools={'Demo':{}})):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                s.validate(sample(**bad))

    def test_cms_and_optional(self):
        names = {'memory-pool':['CMS_Perm_Gen'],'garbage-collector':['ParNew','ConcurrentMarkSweep']}
        self.assertEqual(s.optional_config(names),dict(CLASS_POOL='CMS_Perm_Gen',
                         OLD_GC='ConcurrentMarkSweep',YOUNG_GC='ParNew'))
        self.assertEqual(s.optional_config({}),{})

    def test_multiple_jvms(self):
        for n in ('101','102'):
            p = s.PROC/n
            p.mkdir(parents=True)
            (p/'comm').write_text('java')
            (p/'cmdline').write_bytes(b'java\0org.jboss.as.standalone\0')
            (p/'exe').touch()
        with self.assertRaisesRegex(ValueError,'found 2'):
            s.inspect_processes()

    def test_port_owner_and_address(self):
        line = 'LISTEN 0 50 127.0.0.1:9999 0.0.0.0:* users:(("java",pid=145,fd=4))'
        with patch.object(subprocess,'check_output',return_value=line):
            s.check_port('145','9999')
            for wrong in [('45','9999'),('145','9990'),('145','99999')]:
                with self.assertRaises(ValueError):
                    s.check_port(*wrong)

    def test_native_binding_with_offset(self):
        xml = self.root/'test.xml'
        xml.write_text('<server xmlns="urn:jboss:domain:1.2">'
                       '<socket-binding-group port-offset="100">'
                       '<socket-binding name="management-native" port="$'+'{jboss.management.native.port:9999}"/>'
                       '</socket-binding-group></server>')
        def probe(user, gid, cmd, cfg, payload):
            buf = io.StringIO()
            with patch.object(sys,'stdin',io.StringIO(payload.decode())), contextlib.redirect_stdout(buf):
                exec(cmd[-1],{})
            return buf.getvalue().encode()
        args=['-c','test.xml','-Djboss.server.config.dir='+str(self.root),
              '-Djboss.management.native.port=9988']
        with patch.object(s,'as_user',side_effect=probe):
            self.assertEqual(s.port_for(self.user,self.root,args),'10088')
            self.assertEqual(s.port_for(self.user,self.root,[]),'9999')
            self.assertEqual(s.port_for(self.user,self.root,args,'10100'),'10100')

    def test_no_unknown_env(self):
        raw = b'JBOSS_HOME=/opt/server\nSNAPSHOT=/run/collector/snapshot.json\n'
        with patch.object(s,'SNAP','/run/collector/snapshot.json'):
            self.assertEqual(s.parse_env(raw)['JBOSS_HOME'],'/opt/server')
            for extra in [b'PATH=/tmp',b'JAVA_HOME=$(id)',b'JBOSS_HOME=/other']:
                with self.assertRaises(ValueError):
                    s.parse_env(raw+extra)

    def test_collision_and_overrides(self):
        with patch.object(s,'system_value',side_effect=lambda _,key:
                          'not-found' if key=='LoadState' else ''), patch.object(s,'LEGACY',(self.root,)):
            with self.assertRaisesRegex(ValueError,'Legacy'):
                s.check_layout(False)
        with patch.object(s,'system_value',side_effect=['not-found','override.conf']):
            with self.assertRaisesRegex(ValueError,'overrides'):
                s.check_layout(False)

    def test_create_and_backed_up_upgrade(self):
        s.apply(*self.plan)
        self.assertIn(b'User=demo\n',s.SERVICE.read_bytes())
        self.assertEqual(s.TMP.read_bytes(),b'd /run/zabbix-jboss 2750 demo monitor -\n')
        self.assertIn(('systemctl','enable','--now',s.TIMER.name),[c.args for c in self.run.call_args_list])
        s.apply(*self.plan,old=self.layout)
        self.assertEqual(s.ENV.read_bytes(),self.raw)
        self.assertEqual(next(s.BACKUPS.glob('*/collector.env')).read_bytes(),self.raw)

    def test_remove_is_scoped(self):
        s.apply(*self.plan)
        other = self.root/'unrelated'
        other.write_bytes(b'keep')
        s.apply(None,None,None,None,old=self.layout)
        self.assertFalse(any(p.exists() for p in self.layout))
        self.assertEqual(other.read_bytes(),b'keep')
        self.assertEqual(next(s.BACKUPS.glob('*/collector.env')).read_bytes(),self.raw)

    def test_fresh_rollback(self):
        s.check_service.side_effect = ValueError('bad snapshot')
        with self.assertRaises(ValueError):
            s.apply(*self.plan)
        self.assertFalse(list(self.root.iterdir()))
        self.assertFalse(any('enable' in c.args for c in self.run.call_args_list))

    def test_upgrade_rollback(self):
        s.apply(*self.plan)
        s.check_service.side_effect = ValueError('no pool')
        changed = dict(self.layout)
        changed[s.TIMER] = (b'bad timer',0o644)
        with self.assertRaises(ValueError):
            s.apply(changed,self.user,self.agent,1002,old=self.layout)
        self.assertEqual(s.TIMER.read_bytes(),self.layout[s.TIMER][0])
        self.assertEqual(self.run.call_args.args,('systemctl','start',s.TIMER.name))

    def test_bad_arguments(self):
        for args in (['--remove','--install'],['--force'],['--update']):
            with self.assertRaises(ValueError):
                s.main(args)

    def test_default_does_not_apply(self):
        fake = SimpleNamespace(LOCK_EX=1,LOCK_NB=2,flock=Mock())
        with patch.dict(sys.modules,{'fcntl':fake}), patch.object(sys,'platform','linux'), \
             patch.object(os,'geteuid',create=True,return_value=0), patch.object(os,'umask'), \
             patch.object(os,'open'),patch.object(os,'close'),patch.object(os,'O_DIRECTORY',create=True,new=1), \
             patch.object(s.shutil,'which',return_value='present'),patch.object(s,'check_layout'), \
             patch.object(s,'probe',return_value=self.plan),patch.object(s,'apply') as apply:
            s.main([])
            apply.assert_not_called()
            self.assertFalse(list(self.root.iterdir()))

    @unittest.skipUnless(sys.platform=='linux','Linux Bash entry points')
    def test_shell_entry_points(self):
        for name in ('install.sh','uninstall.sh'):
            subprocess.check_call(['/bin/bash','-n',str(ROOT/name)])
            subprocess.check_call(['/bin/bash',str(ROOT/name),'--help'],cwd=self.root)
