#!/usr/bin/env python3
"""Isolated Runtime HTTP hook contracts; no user Runtime or CLI is accessed."""
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'hooks'))
SECRET = 'sk-' + 'q7xkwm2vbnr8tzc41p9e'


class RuntimeHookCases:
    runner = None

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='zcode-runtime-')
        self.addCleanup(self.temp.cleanup)
        self.case = Path(self.temp.name)
        self.log = self.case / 'hook.log'
        self.config = self.case / 'config.json'
        self.health_status = 200
        self.recall_status = 200
        self.health = {'status':'ready', 'instance_id':'fixture-instance', 'capabilities':['openapi.v1'],
                       'account_id':'fixture-account', 'generation':1,
                       'session':{'has_token':True, 'user':'tester'}, 'local_total':42}
        self.recall = {'hits':[{'memory':{'id':'aaaaaaaaaaaaaaaa', 'title':'fixture fact',
                                        'content':'BODY MUST NOT BE INJECTED'}, 'score':0.9}]}
        self.requests = []
        case = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.reply()

            def do_POST(self):
                self.reply()

            def reply(self):
                body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
                payload = json.loads(body) if body else None
                case.requests.append((self.command, self.path, self.headers.get('Authorization'), payload))
                if self.headers.get('Authorization') != 'Bearer fixture-access':
                    status, result = 401, {'detail':'unauthorized'}
                elif self.path == '/v1/health':
                    status, result = case.health_status, case.health
                elif self.path == '/v1/memories/recall':
                    status, result = case.recall_status, case.recall
                else:
                    status, result = 404, {'detail':'unexpected fixture route'}
                wire = result if isinstance(result, bytes) else json.dumps(result).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(wire)))
                self.end_headers()
                self.wfile.write(wire)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval':0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_port
        self.runtime_root = self.case / 'runtime-root'
        runtime = self.runtime_root / 'runtime'
        runtime.mkdir(parents=True)
        (runtime / 'token').write_text('fixture-access\n', encoding='utf-8')
        self.endpoint = runtime / 'endpoint.json'
        self.endpoint.write_text(json.dumps({'url':f'http://127.0.0.1:{self.port}',
                                             'instance_id':'fixture-instance'}), encoding='utf-8')
        self.env = {k:v for k,v in os.environ.items() if k.upper() in {
            'PATH','SYSTEMROOT','WINDIR','PATHEXT','TEMP','TMP','COMSPEC'}}
        self.env.update(RESPITE_CONFIG=str(self.config), RESPITE_LOG=str(self.log),
                        RESPITE_DATA=str(self.case / 'plugin-data'),
                        RESPITE_TURN_STATE=str(self.case / 'turn-state'),
                        RESPITE_NUDGE_STATE=str(self.case / 'nudge'),
                        RSRS_DATA_DIR=str(self.runtime_root), RSRS_RPC_PORT=str(self.port),
                        HOME=str(self.case / 'home'), USERPROFILE=str(self.case / 'home'),
                        TEST_HOOK=str(ROOT / 'hooks/respire.py'),
                        PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1', RESPITE_TEST_FAST='1')
        self.config.write_text('{}', encoding='utf-8')

    def call(self, prompt='', event='UserPromptSubmit', active=False, every=1, session='s1',
             extra_env=None, guard_command=None, guard_tool='Bash', tool_input=None, config=None):
        cfg = {'session_rules':True, 'store_nudge_every':every}
        cfg.update(config or {})
        self.config.write_text(json.dumps(cfg), encoding='utf-8')
        payload = {'prompt':prompt, 'hook_event_name':event, 'stop_hook_active':active}
        if session is not None:
            payload['session_id'] = session
        if event == 'PreToolUse':
            payload.update(tool_name=guard_tool, tool_input=tool_input if tool_input is not None else {'command':guard_command})
        env = dict(self.env, **(extra_env or {}))
        if self.runner:
            argv = [self.runner, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                    '-File', str(ROOT / 'scripts/respire.ps1'), event]
        else:
            launcher = ("import sys,runpy; sys.path.insert(0,sys.argv[1]); "
                        "sys.addaudithook(lambda event,args: (_ for _ in ()).throw(AssertionError('subprocess forbidden')) "
                        "if event=='subprocess.Popen' else None); "
                        "sys.argv=[sys.argv[2],sys.argv[3]]; runpy.run_path(sys.argv[0],run_name='__main__')")
            argv = [sys.executable, '-B', '-c', launcher, str(ROOT / 'hooks'), str(ROOT / 'hooks/respire.py'), event]
        result = subprocess.run(argv, input=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                                capture_output=True, env=env, cwd=self.case, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', 'replace'))
        self.assertEqual(result.stderr, b'')
        return result.stdout.decode('utf-8').strip()

    def recorded(self):
        return self.requests

    def test_runtime_recall_uses_bearer_and_native_shape(self):
        out = self.call('项目约定 Runtime migration')
        self.assertIn('Memory: 1 found', out)
        self.assertIn('fixture fact', out)
        self.assertNotIn('BODY MUST NOT BE INJECTED', out)
        self.assertEqual([(r[0],r[1]) for r in self.requests],
                         [('GET','/v1/health'),('POST','/v1/memories/recall')])
        self.assertEqual(self.requests[-1][3], {'query':'项目约定 Runtime migration','top_k':5})
        self.assertTrue(all(r[2] == 'Bearer fixture-access' for r in self.requests))

    def test_recall_empty_failure_and_malformed_are_distinct(self):
        self.recall = {'hits':[]}
        self.assertIn('Memory: no match', self.call('empty fixture'))
        for response in ({'hits':{}}, {'hits':[{}]}, b'invalid json'):
            self.recall = response
            self.assertIn('Memory: unavailable', self.call('malformed fixture'))
        self.recall_status = 503
        self.assertIn('Memory: unavailable', self.call('failed fixture'))

    def test_sensitive_titles_threshold_limit_and_budget(self):
        self.recall = {'hits':[{'score':score, 'memory':{'id':str(index)*16, 'title':title}}
                               for index, (score,title) in enumerate([
                                   (0.99,'api_key: sensitive-fixture-title'), (0.9,'first'), (0.8,'second'), (0.1,'below')])]}
        out = self.call('filter fixture', config={'recall_threshold':0.5, 'recall_limit':1})
        self.assertIn('Memory: 1 found', out)
        self.assertIn('first', out)
        self.assertNotIn('second', out)
        self.assertNotIn('sensitive-fixture-title', out)
        out = self.call('budget fixture', config={'budget_chars':100})
        self.assertIn('Memory: 1 found', out)

    def test_skip_and_secret_inputs_have_zero_requests(self):
        for prompt in ('/nomem example', '#nomem example', 'a', 'api_key: '+SECRET,
                       'rk_live_'+'fixturekeyvalue'):
            self.assertIn('Memory: skipped', self.call(prompt))
        self.assertEqual(self.requests, [])
        self.assertNotIn(SECRET, self.log.read_text(encoding='utf-8-sig'))

    def test_off_mode_skips_recall_and_readonly_mode_allows_reads(self):
        self.health['workspace_mode'] = 'off'
        self.assertIn('Memory: skipped', self.call('off mode fixture'))
        self.assertEqual([r[1] for r in self.requests], ['/v1/health'])
        self.health['workspace_mode'] = 'readonly'
        self.assertIn('Memory: 1 found', self.call('readonly fixture'))

    def test_store_prefix_is_pending_and_zero_write(self):
        out = json.loads(self.call('记：repair the deployment'))['additionalContext']
        for text in ('Save: needs review', 'nothing was written', 'only as a fact',
                     '/v1/prompt', '/v1/agent-config', 'update > merge > attach > new',
                     'remain pending', 'DO NOT retry automatically'):
            self.assertIn(text, out)
        self.assertEqual(self.requests, [])

    def test_health_extended_fields_drive_session_guidance(self):
        out = self.call(event='SessionStart')
        self.assertIn('memory layer · attached', out)
        self.assertNotIn('not signed in', out)
        self.assertEqual(len(self.requests), 1)
        self.health['session'] = {'has_token':False,'user':''}
        self.health['local_total'] = 0
        out = self.call(event='SessionStart')
        self.assertIn('not signed in', out)
        self.assertIn('empty or nearly empty', out)
        self.health.pop('session')
        self.health.pop('local_total')
        out = self.call(event='SessionStart')
        self.assertNotIn('not signed in', out)
        self.assertNotIn('empty or nearly empty', out)

    def test_endpoint_priority_and_token_environment_priority(self):
        out = self.call('discovery priority', extra_env={'RSRS_RPC_PORT':'invalid'})
        self.assertIn('Memory: 1 found', out)
        out = self.call('bad token', extra_env={'RSRS_RPC_TOKEN':'wrong-fixture-access'})
        self.assertIn('Memory: unavailable', out)
        self.assertEqual(self.requests[-1][1], '/v1/health')
        out = self.call('environment token', extra_env={'RSRS_RPC_TOKEN':'fixture-access'})
        self.assertIn('Memory: 1 found', out)

    def test_missing_endpoint_uses_port_and_ignores_root_runtime_json(self):
        self.endpoint.unlink()
        (self.runtime_root / 'runtime.json').write_text('{invalid legacy discovery', encoding='utf-8')
        self.assertIn('Memory: 1 found', self.call('port discovery fixture'))

    def test_unreachable_endpoint_uses_port(self):
        self.endpoint.write_text(json.dumps({'url':'http://127.0.0.1:0'}), encoding='utf-8')
        self.assertIn('Memory: 1 found', self.call('unreachable discovery fixture'))

    def test_invalid_endpoint_identity_health_and_http_never_fall_back(self):
        for metadata in ({'url':'http://example.invalid'}, {'url':f'http://127.0.0.1:{self.port}', 'instance_id':'wrong'}):
            self.endpoint.write_text(json.dumps(metadata), encoding='utf-8')
            before = len(self.requests)
            self.assertIn('Memory: unavailable', self.call('invalid discovery fixture'))
            self.assertLessEqual(len(self.requests)-before, 1)
        self.endpoint.write_text('{invalid json', encoding='utf-8')
        before = len(self.requests)
        self.assertIn('Memory: unavailable', self.call('invalid json discovery'))
        self.assertEqual(len(self.requests), before)
        self.endpoint.write_text(json.dumps({'url':f'http://127.0.0.1:{self.port}'}), encoding='utf-8')
        for status in (401,403,503):
            self.health_status = status
            before = len(self.requests)
            self.assertIn('Memory: unavailable', self.call('http discovery error'))
            self.assertEqual(len(self.requests)-before, 1)
        self.health_status = 200
        for health in (None, {'status':'ready'}):
            self.health = health
            before = len(self.requests)
            self.assertIn('Memory: unavailable', self.call('invalid health fixture'))
            self.assertEqual(len(self.requests)-before, 1)
        self.health = {'status':'ready'}
        self.assertIn('Memory: unavailable', self.call('invalid health fixture'))

    def test_all_six_mcp_tools_denied_without_network(self):
        matcher = json.loads((ROOT/'hooks/hooks.json').read_text(encoding='utf-8'))['hooks']['PreToolUse'][0]['matcher']
        for verb in ('remember','update','attach','extract','forget','restore'):
            for prefix in ('', 'mcp__respire__'):
                tool = prefix+'memory_'+verb
                self.assertIsNotNone(re.fullmatch(matcher, tool))
                out = json.loads(self.call(event='PreToolUse', guard_tool=tool))
                self.assertEqual(out['hookSpecificOutput']['permissionDecision'], 'deny', tool)
        self.assertEqual(self.requests, [])

    def test_shell_direct_writes_dequoted_and_short_flags_denied(self):
        for tool in ('Bash','Shell','PowerShell'):
            commands = [
                'curl -X POST http://localhost/v1/memories',
                'curl "-X" "PATCH" "http://localhost/v1/memories/abc"',
                "curl '-XDELETE' 'http://localhost/v1/memories/abc'",
                'curl -sSXPOST http://localhost/v1/memories',
                'curl -sSX POST http://localhost/v1/memories',
                'curl -d{} http://localhost/v1/memories',
                'curl -sSd "{}" http://localhost/v1/memories',
                'curl --json={} http://localhost/v1/memories',
                'curl -Fcontent=fact http://localhost/v1/memories',
                'curl -Tfile http://localhost/v1/memories/abc',
                'Invoke-RestMethod -Method Post -Uri "http://localhost/v1/memories" -Body "{}"',
                'irm -Method=Delete http://localhost/v1/memories/abc',
                'bash -c \'curl -XPOST http://localhost/v1/memories\'',
            ]
            for command in commands:
                out = json.loads(self.call(event='PreToolUse', guard_command=command, guard_tool=tool))
                self.assertEqual(out['hookSpecificOutput']['permissionDecision'], 'deny', command)
        self.assertEqual(self.requests, [])

    def test_shell_curl_next_checks_each_transfer(self):
        for command, denied in (
                ('curl -XPOST http://localhost/v1/memories --next -XGET http://localhost/v1/health', True),
                ('curl -XGET http://localhost/v1/health --next -XDELETE http://localhost/v1/memories/abc', True),
                ('curl -G http://localhost/v1/health --next -d{} http://localhost/v1/memories', True),
                ('curl -XPOST -H "--next" http://localhost/v1/memories', True),
                ('curl -: -XPOST http://localhost/v1/memories -: -XGET http://localhost/v1/health', True),
                ('curl -XPOST http://localhost/v1/memories -: -XGET http://localhost/v1/health', True),
                ('curl -XGET http://localhost/v1/health -: -XDELETE http://localhost/v1/memories/abc', True),
                ('curl -G http://localhost/v1/health -: -d{} http://localhost/v1/memories', True),
                ('curl -XPOST -H "-:" http://localhost/v1/memories', True),
                ('curl -XPOST http://localhost/v1/memories -s: -XGET http://localhost/v1/health', True),
                ('curl -XPOST http://localhost/v1/memories -sS: -XGET http://localhost/v1/health', True),
                ('curl -XPOST http://localhost/v1/memories -L: -XGET http://localhost/v1/health', True),
                ('curl -XPOST http://localhost/v1/memories -k: -XGET http://localhost/v1/health', True),
                ('curl -XPOST http://localhost/v1/memories -:s -XGET http://localhost/v1/health', True),
                ('curl -XPOST http://localhost/v1/memories -s:S -XGET http://localhost/v1/health', True),
                ('curl -G http://localhost/v1/health -s: -d{} http://localhost/v1/memories', True),
                ('curl -G http://localhost/v1/health -sS: -d{} http://localhost/v1/memories', True),
                ('curl -XPOST -H "-s:" http://localhost/v1/memories', True),
                ('curl -XPOST -H "-sS:" http://localhost/v1/memories', True),
                ('curl -XPOST http://localhost/v1/health -s: http://localhost/v1/memories', False),
                ('curl -XPOST http://localhost/v1/health -sS: http://localhost/v1/memories', False),
                ('curl -XPOST http://localhost/v1/memories/recall -s: -XPOST http://localhost/v1/memories/candidates', False),
                ('curl -XPOST http://localhost/v1/memories/recall -sS: -XPOST http://localhost/v1/memories/candidates', False),
                ('curl -XGET http://localhost/v1/memories -: -XGET http://localhost/v1/health', False),
                ('curl -XPOST http://localhost/v1/memories/recall -: -XPOST http://localhost/v1/memories/candidates', False),
                ('curl -XPOST http://localhost/v1/health -: http://localhost/v1/memories', False),
                ('curl -XGET http://localhost/v1/memories --next -XGET http://localhost/v1/health', False),
                ('curl -XPOST http://localhost/v1/memories/recall --next -XPOST http://localhost/v1/memories/candidates', False),
                ('curl -XPOST http://localhost/v1/health --next http://localhost/v1/memories', False)):
            with self.subTest(command=command):
                out = self.call(event='PreToolUse', guard_tool='Shell', guard_command=command)
                if denied:
                    self.assertEqual(json.loads(out)['hookSpecificOutput']['permissionDecision'], 'deny')
                else:
                    self.assertEqual(out, '')
        self.assertEqual(self.requests, [])

    def test_shell_checks_both_fields_and_nested_inputs(self):
        bad = 'curl -XPOST http://localhost/v1/memories'
        for input_value in ({'command':'echo harmless', 'cmd':bad}, {'command':[bad]}, {'cmd':{'script':bad}}):
            out = json.loads(self.call(event='PreToolUse', guard_tool='Shell', tool_input=input_value))
            self.assertEqual(out['hookSpecificOutput']['permissionDecision'], 'deny')
        self.assertEqual(self.requests, [])

    def test_shell_reads_and_unrelated_tools_pass(self):
        for command in ('echo harmless', 'curl http://localhost/v1/memories',
                        'curl -G -d query=fact http://localhost/v1/memories',
                        'curl -XGET -d query=fact http://localhost/v1/memories',
                        'curl -sSI http://localhost/v1/memories',
                        'curl -H "-XPOST" http://localhost/v1/memories',
                        'curl -XPOST --json=\'{}\' http://localhost/v1/memories/recall',
                        'curl --request POST --json=\'{}\' http://localhost/v1/memories/candidates',
                        'irm -Method Get http://localhost/v1/memories/abc'):
            self.assertEqual(self.call(event='PreToolUse', guard_command=command, guard_tool='Shell'), '', command)
        self.assertEqual(self.call(event='PreToolUse', guard_command='curl -XPOST http://localhost/v1/memories', guard_tool='Read'), '')
        self.assertEqual(self.call(event='PreToolUse', guard_tool='memory_recall'), '')
        self.assertEqual(self.requests, [])

    def test_disabled_and_unknown_events_have_zero_requests(self):
        self.assertEqual(self.call('fixture', config={'enabled':False}), '')
        self.assertEqual(self.call(event='Unknown'), '')
        self.assertEqual(self.requests, [])

    def test_stop_missing_or_unreachable_runtime_is_silent(self):
        self.call('/nomem first request')
        self.endpoint.unlink()
        (self.runtime_root / 'runtime/token').unlink()
        with self.subTest(runtime='unconfigured'):
            self.assertEqual(self.call(event='Stop', extra_env={'RSRS_RPC_PORT':'invalid'}), '')
            self.assertEqual(self.requests, [])
        import socket
        with socket.socket() as unavailable, self.subTest(runtime='unreachable'):
            unavailable.bind(('127.0.0.1', 0))
            port = unavailable.getsockname()[1]
            self.endpoint.write_text(json.dumps({'url':f'http://127.0.0.1:{port}'}), encoding='utf-8')
            self.assertEqual(self.call(event='Stop', extra_env={'RSRS_RPC_PORT':str(port)}), '')
            self.assertEqual(self.requests, [])
        self.endpoint.unlink()
        self.assertEqual(json.loads(self.call(event='Stop', extra_env={'RSRS_RPC_TOKEN':'fixture-access'}))['decision'], 'block')
        self.assertEqual([(r[0], r[1]) for r in self.requests], [('GET','/v1/health')])

    def test_stop_once_active_and_rearm_only_probe_health(self):
        self.call('/nomem first request')
        self.assertEqual(json.loads(self.call(event='Stop'))['decision'], 'block')
        self.assertEqual(self.call(event='Stop'), '')
        before = len(self.requests)
        self.assertEqual(self.call(event='Stop', active=True), '')
        self.assertEqual(len(self.requests), before)
        self.call('/nomem next request')
        self.assertEqual(json.loads(self.call(event='Stop'))['decision'], 'block')
        self.assertTrue(self.requests)
        self.assertTrue(all(r[:2] == ('GET','/v1/health') for r in self.requests))

    def test_denied_write_does_not_suppress_stop(self):
        self.call('/nomem first request')
        self.call(event='PreToolUse', guard_tool='memory_restore')
        self.assertEqual(json.loads(self.call(event='Stop'))['decision'], 'block')
        self.assertEqual([(r[0], r[1]) for r in self.requests], [('GET','/v1/health')])

    def test_internal_prompt_does_not_rearm_latch(self):
        self.call('/nomem first request')
        self.call(event='Stop')
        self.assertEqual(self.call('Host internal recap: summary', config={'skip_prefixes':['Host internal recap']}), '')
        self.assertEqual(self.call(event='Stop'), '')


class CredentialGuard(RuntimeHookCases, unittest.TestCase):
    def test_prompt_registration_failure_invalidates_old_receipt(self):
        # 第四轮①：旧请求已存（同代新鲜凭证）→ 持事务锁令新 prompt 状态更新失败
        # → 释放锁 → 新请求 Stop 不得凭旧记录免催（gen 标记已推进，旧凭证立即失效）
        import importlib.util as iu4, time as _t
        from pathlib import Path as P4
        import os as os4
        spec = iu4.spec_from_file_location('rh5', P4(self.env['TEST_HOOK']))
        mod = iu4.module_from_spec(spec); spec.loader.exec_module(mod)
        base = P4(self.env['RESPITE_TURN_STATE'])
        old = os4.environ.get('RESPITE_TURN_STATE')
        try:
            os4.environ['RESPITE_TURN_STATE'] = str(base)
            base.mkdir(parents=True, exist_ok=True)
            sid = 'failreg'
            gen1 = mod.mark_prompt(sid)
            mod.mark_store(sid, gen1)
            self.assertTrue(mod.turn_stored(sid))   # 0.1.16：同代新鲜凭证可归属 → 免催
            lock = mod._map_lock(sid, wait_s=0.05)
            self.assertIsNotNone(lock)
            try:
                gen2 = mod.mark_prompt(sid)
                self.assertGreater(gen2, gen1)
                self.assertFalse(mod.turn_stored(sid))  # 标记已推进：旧凭证失效
            finally:
                mod._release_lock(lock)
            self.assertFalse(mod.turn_stored(sid))
            mod.mark_store(sid, gen2)
            # 登记带当前 gen（marker 真值来源）→ 与当前代一致 → 免催；状态 prompt_ts 陈旧无关
            self.assertTrue(mod.turn_stored(sid))
            # 恢复路径：锁已释放，下一请求 gen3 正常登记+写入
            gen3 = mod.mark_prompt(sid)
            mod.mark_store(sid, gen3)
            self.assertTrue(mod.turn_stored(sid))
        finally:
            if old is not None:
                os4.environ['RESPITE_TURN_STATE'] = old

    def test_common_write_failure_poisons_old_receipt(self):
        # 第五轮残余（复审点名顺序）：播种旧成功凭证 → 普通 marker/state/POISON 三写均失败
        # 期间调用 mark_prompt → 恢复写能力但不再调用 mark_prompt、不手动写 POISON
        # → 当前请求 Stop 不得凭旧记录免催 → 正常登记后免催恢复。
        # 关键：失效靠 _invalidate_state 的 unlink（不需要磁盘空间）——三写全失败仍生效。
        import importlib.util as iu6
        from pathlib import Path as P6
        import os as os6, tempfile as tf6, shutil as sh6
        spec = iu6.spec_from_file_location('rh7', P6(self.env['TEST_HOOK']))
        mod = iu6.module_from_spec(spec); spec.loader.exec_module(mod)
        base = P6(tf6.mkdtemp(prefix='zcode-r5b-'))
        self.addCleanup(sh6.rmtree, base, True)
        old = os6.environ.get('RESPITE_TURN_STATE')
        os6.environ['RESPITE_TURN_STATE'] = str(base)
        try:
            sid = 'poison'
            gen1 = mod.mark_prompt(sid)
            mod.mark_store(sid, gen1)
            self.assertTrue(mod.turn_stored(sid))       # 0.1.16：同代新鲜凭证可归属 → 免催
            state_p = P6(mod._state_path(sid))
            self.assertTrue(state_p.exists())
            # 三写全部失败（同一磁盘故障）：marker/POISON/state 均返回 False
            orig_w, orig_u = mod._write_gen_marker, mod._map_update
            mod._write_gen_marker = lambda s2, g2: False
            mod._map_update = lambda s2, p2: False
            mod.mark_prompt(sid)                        # 真实调用：unlink 删旧状态（未被 mock）
            mod._write_gen_marker = orig_w             # 恢复写能力
            mod._map_update = orig_u
            # 不再调用 mark_prompt、不手动写 POISON——当前请求 Stop：
            self.assertFalse(state_p.exists())          # 旧状态文件已物理删除
            self.assertFalse(mod.turn_stored(sid))     # 状态已 unlink、无凭证可归属 → 不免催（宁催勿漏）
            gen3 = mod.mark_prompt(sid)                 # 恢复路径（下一请求）
            mod.mark_store(sid, gen3)
            self.assertTrue(mod.turn_stored(sid))      # 0.1.16：恢复后同代凭证 → 免催
        finally:
            if old is not None:
                os6.environ['RESPITE_TURN_STATE'] = old
            else:
                os6.environ.pop('RESPITE_TURN_STATE', None)

    def test_lock_ownership_no_steal_no_wrong_release(self):
        # 第四轮②：活持有者暂停期间第二进程不得抢锁；释放只删自己的锁（token 校验）
        import importlib.util as iu5
        from pathlib import Path as P5
        import os as os5
        spec = iu5.spec_from_file_location('rh6', P5(self.env['TEST_HOOK']))
        mod = iu5.module_from_spec(spec); spec.loader.exec_module(mod)
        base = P5(self.env['RESPITE_TURN_STATE'])
        old = os5.environ.get('RESPITE_TURN_STATE')
        try:
            os5.environ['RESPITE_TURN_STATE'] = str(base)
            base.mkdir(parents=True, exist_ok=True)
            sid = 'locks'
            first = mod._map_lock(sid, wait_s=0.05)
            self.assertIsNotNone(first)
            self.assertIsNone(mod._map_lock(sid, wait_s=0.05))  # 无年龄抢占：等待超窗放弃
            self.assertIsNone(mod._map_lock(sid, wait_s=0.05))
            from pathlib import Path as _LP
            lp = _LP(first[0])
            lp.write_text('other-holder-token', encoding='utf-8')  # 后继持有者接管
            mod._release_lock(first)                                # token 不匹配：不删
            self.assertTrue(lp.exists())
            lp.write_text(first[1], encoding='utf-8')
            mod._release_lock(first)
            self.assertFalse(lp.exists())
        finally:
            if old is not None:
                os5.environ['RESPITE_TURN_STATE'] = old

    def test_stale_request_receipt_does_not_suppress_new_request(self):
        # 第三轮复核①：同会话 R1 写暂停 → R2 prompt → R1 完成——R1 凭证带旧 gen，不免催 R2
        import importlib.util as iu2
        from pathlib import Path as P2
        spec = iu2.spec_from_file_location('rh3', P2(self.env['TEST_HOOK']))
        mod = iu2.module_from_spec(spec); spec.loader.exec_module(mod)
        base = P2(self.env['RESPITE_TURN_STATE'])
        import os as os2
        old = os2.environ.get('RESPITE_TURN_STATE')
        try:
            os2.environ['RESPITE_TURN_STATE'] = str(base)
            base.mkdir(parents=True, exist_ok=True)
            sid = 'genbind'
            gen1 = mod.mark_prompt(sid)          # R1 请求开始
            # R1 的 remember 「暂停」——期间 R2 到来：
            gen2 = mod.mark_prompt(sid)          # R2 真实新请求（prompt_ts 推进）
            self.assertGreater(gen2, gen1)
            mod.mark_store(sid, gen1)            # R1 的写此刻才完成
            self.assertFalse(mod.turn_stored(sid))  # 免催已取消：任何磁盘凭证都不免催（复核⑥）
        finally:
            if old is not None:
                os2.environ['RESPITE_TURN_STATE'] = old

    def test_same_session_rmw_is_transactional(self):
        import time as _t
        # 第三轮复核②：旧进程已读快照 → 新 prompt 提交 → 旧进程写回——事务锁保证新 prompt 不回滚
        import importlib.util as iu2
        from pathlib import Path as P2
        spec = iu2.spec_from_file_location('rh4', P2(self.env['TEST_HOOK']))
        mod = iu2.module_from_spec(spec); spec.loader.exec_module(mod)
        base = P2(self.env['RESPITE_TURN_STATE'])
        import os as os2, json as j2
        old = os2.environ.get('RESPITE_TURN_STATE')
        try:
            os2.environ['RESPITE_TURN_STATE'] = str(base)
            base.mkdir(parents=True, exist_ok=True)
            sid = 'rmtx'
            mod.mark_prompt(sid)
            sp = P2(mod._state_path(sid))
            stale = j2.loads(sp.read_text(encoding='utf-8'))   # 旧进程读到旧快照
            gen2 = mod.mark_prompt(sid)                         # 新 prompt 提交（prompt_ts 前进）
            self.assertFalse(mod.turn_stored(sid))              # 新代未写：不免催
            # 事务锁保证：本进程持锁读改写期间，另一持锁进程不可能交错写回
            # （直接验证锁的互斥；外部无锁裸写不在插件控制面内）
            self.assertTrue(mod._map_update(sid, {'store_ts': _t.time(), 'store_req_ts': gen2}))
            self.assertTrue(mod.turn_stored(sid))               # 0.1.16：当前代凭证 → 免催
            # 旧代凭证（gen1）完成后写回：store_req_ts 回到旧代 → 不免催新代（复审①交错）
            self.assertTrue(mod._map_update(sid, {'store_ts': _t.time(), 'store_req_ts': stale.get('prompt_ts', 0)}))
            self.assertFalse(mod.turn_stored(sid))
            # 持锁期间另一进程的 _map_update 保守放弃（新鲜锁不抢、等待超窗返回 False）
            lock = mod._map_lock(sid, wait_s=0.05)
            try:
                self.assertIsNotNone(lock)
                self.assertFalse(mod._map_update(sid, {'store_ts': 1.0, 'store_req_ts': stale.get('prompt_ts', 0)}))
            finally:
                mod._release_lock(lock)  # token 所有权释放
            # 解锁后正常更新可用（写入仅作诊断，不再免催）
            gen_now = mod._map_load(sid).get('prompt_ts')
            self.assertTrue(mod._map_update(sid, {'store_ts': _t.time(), 'store_req_ts': gen_now}))
            self.assertTrue(mod.turn_stored(sid))  # 0.1.16：当前代凭证 → 免催
        finally:
            if old is not None:
                os2.environ['RESPITE_TURN_STATE'] = old

    def test_stop_only_probes_health(self):
        for prompt in ('first fixture', 'second fixture'):
            self.call(prompt)
            before = len(self.requests)
            self.assertEqual(json.loads(self.call(event='Stop'))['decision'], 'block')
            self.assertEqual([(r[0], r[1]) for r in self.requests[before:]], [('GET','/v1/health')])

    def test_latch_is_per_session_and_permanent_until_new_prompt(self):
        # A→B→A：B 的新请求不得消耗/解除 A 的一次收尾锁（会话隔离）
        self.call('session A first request', session='A')
        self.assertEqual(json.loads(self.call(event='Stop', session='A'))['decision'], 'block')
        self.call('session B unrelated request', session='B')
        self.assertEqual(json.loads(self.call(event='Stop', session='B'))['decision'], 'block')
        self.assertEqual(self.call(event='Stop', session='A'), '')  # A 未再收到新请求：锁仍在
        self.call('session A second request', session='A')          # 只有 A 的新请求重新武装
        self.assertEqual(json.loads(self.call(event='Stop', session='A'))['decision'], 'block')

    def test_turn_state_is_per_session_no_shared_map(self):
        # 复核2轮#1（屏障）：共享 turn_map 的跨进程 RMW 已从结构上消灭——每会话独立
        # st_<sidkey>.json。旧交错 B-load(旧) → A-update(新) → B-write 不再可能：
        # B 的任意写只落 B 自己的文件。断言 A 的状态文件在 B 任意写后逐字节不变、
        # 共享 map 不再被创建、A 新 prompt 后旧 store 不再免催、A 新凭证不被 B 抹掉。
        import importlib.util as iu
        import time as _t
        spec = iu.spec_from_file_location('rh_ps', self.env['TEST_HOOK'])
        mod = iu.module_from_spec(spec); spec.loader.exec_module(mod)
        base = Path(tempfile.mkdtemp(prefix='zcode-psstate-'))
        self.addCleanup(shutil.rmtree, base, True)
        old = os.environ.get('RESPITE_TURN_STATE')
        os.environ['RESPITE_TURN_STATE'] = str(base)
        try:
            now = _t.time()
            # A 旧轮：prompt_ts=now-100、store=now-50（同代凭证，仍新鲜）+ gen 标记同步
            self.assertTrue(mod._map_update('A', {'prompt_ts': now - 100, 'store_ts': now - 50,
                                                  'store_req_ts': now - 100}))
            self.assertTrue(mod._write_gen_marker('A', now - 100))
            self.assertTrue(mod.turn_stored('A'))   # 0.1.16：同代凭证可归属 → 免催
            a_path = base / ('st_' + mod._sid_key('A') + '.json')
            self.assertTrue(a_path.is_file())
            raw_before = a_path.read_bytes()
            # B 端任意写（含模拟「B 持旧快照后写回」：B 的写从不触碰 A 的文件）
            mod.mark_prompt('B')
            mod.mark_store('B')
            mod._map_update('B', {'prompt_ts': now - 999, 'store_ts': now - 999})
            self.assertEqual(a_path.read_bytes(), raw_before)   # A 文件逐字节不变
            self.assertFalse((base / 'turn_map.json').exists())  # 共享 map 已不存在
            # A 新真实请求：旧代凭证不免催；B 的写不影响该判定
            genA2 = mod.mark_prompt('A')
            self.assertFalse(mod.turn_stored('A'))
            mod.mark_store('B')
            self.assertFalse(mod.turn_stored('A'))
            # A 当前代写入凭证不被 B 更新抹掉（另一方向的反向覆盖也曾丢凭证致多余催存）
            mod.mark_store('A', genA2)
            self.assertTrue(mod.turn_stored('A'))   # 0.1.16：A 当前代凭证 → 免催
            mod.mark_prompt('B')
            mod.mark_store('B')
            self.assertTrue(mod.turn_stored('A'))   # B 的写不触碰 A：免催判定不变
        finally:
            if old is not None:
                os.environ['RESPITE_TURN_STATE'] = old
            else:
                os.environ.pop('RESPITE_TURN_STATE', None)

    def test_latch_survives_age_and_unwritable_state_fails_open(self):
        # 锁不设 TTL：25 小时前的锁仍然占用（只有新 prompt 重新武装）；状态目录不可写 → fail-open 放行
        import importlib.util as iu
        from pathlib import Path as P
        spec = iu.spec_from_file_location('rh', P(self.env['TEST_HOOK']))
        mod = iu.module_from_spec(spec); spec.loader.exec_module(mod)
        base = P(self.env['RESPITE_TURN_STATE'])
        import os
        old = os.environ.get('RESPITE_TURN_STATE')
        try:
            os.environ['RESPITE_TURN_STATE'] = str(base)
            base.mkdir(parents=True, exist_ok=True)
            self.assertTrue(mod.latch_claim('aged'))
            for f in base.glob('.latch_*'):
                f.write_text(json.dumps({'ts': 1}), encoding='utf-8')  # 1970 年的锁
            self.assertFalse(mod.latch_claim('aged'))
        finally:
            if old is not None:
                os.environ['RESPITE_TURN_STATE'] = old
        # 目录被同名文件挡住 → 无法落锁 → Stop 放行（绝不无锁 block）
        blocker = base.parent / 'blocker-file'
        blocker.write_text('not a dir', encoding='utf-8')
        env_backup = self.env.get('RESPITE_TURN_STATE')
        try:
            import subprocess as sp, sys
            payload = json.dumps({'prompt': '', 'hook_event_name': 'Stop',
                                  'stop_hook_active': False, 'session_id': 'nowhere'})
            cfg = json.loads(P(self.config).read_text(encoding='utf-8'))
            r = sp.run([sys.executable, self.env['TEST_HOOK']],
                       input=payload, text=True, capture_output=True, timeout=30,
                       env={**{k: v for k, v in self.env.items() if k != 'RESPITE_TURN_STATE'},
                            'RESPITE_TURN_STATE': str(blocker / 'sub')})
            self.assertEqual(r.stdout.strip(), '')
        finally:
            pass

    def test_stop_once_per_request_latch(self):
        # ZC-05：宿主未带 stop_hook_active 时，同一请求也至多催一次；新请求重新武装
        self.call('ordinary input')
        self.assertEqual(json.loads(self.call(event='Stop'))['decision'], 'block')
        before = self.recorded()
        self.assertEqual(self.call(event='Stop'), '')
        self.assertEqual(self.recorded(), before)
        self.call('fresh request after wrap-up')
        self.assertEqual(json.loads(self.call(event='Stop'))['decision'], 'block')

def assert_versions(root):
    market=json.loads((root/'.claude-plugin/marketplace.json').read_text(encoding='utf-8'))
    entries=[entry for entry in market['plugins'] if entry['name']=='respire']
    manifest=json.loads((root/'.zcode-plugin/plugin.json').read_text(encoding='utf-8'))
    hook=re.search(r'^VERSION = "([^"]+)"',(root/'hooks/respire.py').read_text(encoding='utf-8'),re.M).group(1)
    ps=re.search(r"^\$VERSION = '([^']+)'",(root/'scripts/respire.ps1').read_text(encoding='utf-8-sig'),re.M).group(1)
    if len(entries)!=1 or ps!=manifest['version'] or hook!=manifest['version'] or ('version' in entries[0] and entries[0]['version']!=manifest['version']):
        raise ValueError('Plugin/hook/marketplace version mismatch')

class VersionConsistency(unittest.TestCase):
    def test_versions_match(self):
        assert_versions(ROOT)

    def test_each_mismatch_is_rejected(self):
        for component in ('marketplace','manifest','hook','ps'):
            with self.subTest(component=component), tempfile.TemporaryDirectory(prefix='version-negative-') as directory:
                fixture=Path(directory)
                for name in ('.claude-plugin', '.zcode-plugin', 'hooks', 'scripts'):
                    shutil.copytree(ROOT/name,fixture/name,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
                if component=='hook':
                    path=fixture/'hooks/respire.py'
                    path.write_text(re.sub(r'^VERSION = "[^"]+"','VERSION = "999.0.0"',path.read_text(encoding='utf-8'),count=1,flags=re.M),encoding='utf-8')
                elif component=='ps':
                    path=fixture/'scripts/respire.ps1'
                    path.write_text(re.sub(r"^\$VERSION = '[^']+'", "$VERSION = '999.0.0'",path.read_text(encoding='utf-8-sig'),count=1,flags=re.M),encoding='utf-8')
                else:
                    path=fixture/('.claude-plugin/marketplace.json' if component=='marketplace' else '.zcode-plugin/plugin.json')
                    doc=json.loads(path.read_text(encoding='utf-8'))
                    if component=='marketplace':
                        next(entry for entry in doc['plugins'] if entry['name']=='respire')['version']='999.0.0'
                    else:doc['version']='999.0.0'
                    path.write_text(json.dumps(doc),encoding='utf-8')
                with self.assertRaises(ValueError):assert_versions(fixture)


if __name__ == '__main__':
    unittest.main(verbosity=2)
