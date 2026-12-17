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
             extra_env=None, guard_command=None, guard_tool='Bash', tool_input=None, config=None, hook_path=None):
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
                    '-File', str(hook_path or ROOT / 'scripts/respire.ps1'), event]
        else:
            launcher = ("import sys,runpy; sys.path.insert(0,sys.argv[1]); "
                        "sys.addaudithook(lambda event,args: (_ for _ in ()).throw(SystemExit(91)) "
                        "if event in ('subprocess.Popen','os.system','os.posix_spawn','os.exec','os.spawn') else None); "
                        "sys.argv=[sys.argv[2],sys.argv[3]]; runpy.run_path(sys.argv[0],run_name='__main__')")
            argv = [sys.executable, '-B', '-c', launcher, str(ROOT / 'hooks'), str(hook_path or ROOT / 'hooks/respire.py'), event]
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

    def test_endpoint_health_timeout_uses_port(self):
        class SlowHealth(BaseHTTPRequestHandler):
            def do_GET(self):
                threading.Event().wait(3)

        slow = ThreadingHTTPServer(('127.0.0.1', 0), SlowHealth)
        threading.Thread(target=slow.serve_forever, kwargs={'poll_interval':0.01}, daemon=True).start()
        self.addCleanup(slow.server_close)
        self.addCleanup(slow.shutdown)
        self.endpoint.write_text(json.dumps({'url':f'http://127.0.0.1:{slow.server_port}'}), encoding='utf-8')
        self.assertIn('Memory: 1 found', self.call('timeout discovery fixture'))
        self.assertEqual([r[1] for r in self.requests], ['/v1/health', '/v1/memories/recall'])

    def test_invalid_endpoint_identity_health_and_http_never_fall_back(self):
        self.endpoint.write_text(json.dumps({'url':'http://example.invalid'}), encoding='utf-8')
        before = len(self.requests)
        self.assertIn('Memory: unavailable', self.call('invalid URL discovery fixture'))
        self.assertEqual(len(self.requests)-before, 0)
        self.endpoint.write_text(json.dumps({'url':f'http://127.0.0.1:{self.port}',
                                             'instance_id':'wrong'}), encoding='utf-8')
        before = len(self.requests)
        self.assertIn('Memory: unavailable', self.call('wrong instance discovery fixture'))
        self.assertEqual(len(self.requests)-before, 1)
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
                'sh -c \'curl -XPOST http://localhost/v1/memories\'',
                'bash -lc \'curl -XPOST http://localhost/v1/memories\'',
                'pwsh -Command \'curl -XPOST http://localhost/v1/memories\'',
                'python -c \'curl -XPOST http://localhost/v1/memories\'',
                'node --eval \'curl -XPOST http://localhost/v1/memories\'',
            ]
            for command in commands:
                out = json.loads(self.call(event='PreToolUse', guard_command=command, guard_tool=tool))
                self.assertEqual(out['hookSpecificOutput']['permissionDecision'], 'deny', command)
        self.assertEqual(self.requests, [])

    def test_shell_launchers_and_webrequest_clients(self):
        wrappers = (
            '{}', 'cmd /c {}', 'cmd /d /s /c "{}"',
            'env {}', 'env -u OLD MODE=fixture {}', 'command -p {}',
            'exec -a fixture {}', 'sudo -n -u tester {}', 'npx --yes {}',
            'npx --package fixture {}', 'timeout 5s {}', 'timeout -s TERM -k 1s 5s {}',
            'Start-Process {}', 'Start-Process -FilePath {}',
            'MODE=fixture {}', '{{ {}; }}',
            'env MODE=fixture command timeout 5s {}', 'command {} -v',
            "env sh -c '{}'", 'sudo env MODE=fixture {}',
            'Start-Process curl -ArgumentList "{}"',
        )
        for wrapper in wrappers:
            for method, denied in (('POST', True), ('GET', False)):
                payload = f'curl -X{method} http://localhost/v1/memories'
                if '-ArgumentList' in wrapper:
                    payload = payload.removeprefix('curl ')
                command = wrapper.format(payload)
                with self.subTest(command=command):
                    out = self.call(event='PreToolUse', guard_command=command)
                    if denied:
                        self.assertEqual(json.loads(out)['hookSpecificOutput']['permissionDecision'], 'deny')
                    else:
                        self.assertEqual(out, '')
        for client in ('iwr', 'Invoke-WebRequest'):
            for method, denied in (('Post', True), ('Get', False)):
                command = f'env {client} -Method {method} -Uri http://localhost/v1/memories'
                with self.subTest(command=command):
                    out = self.call(event='PreToolUse', guard_command=command, guard_tool='PowerShell')
                    if denied:
                        self.assertEqual(json.loads(out)['hookSpecificOutput']['permissionDecision'], 'deny')
                    else:
                        self.assertEqual(out, '')
        for command in ('command -v curl', 'sudo echo "curl -XPOST http://localhost/v1/memories"',
                        'env MODE=fixture echo "rsrs remember fact"'):
            self.assertEqual(self.call(event='PreToolUse', guard_command=command), '', command)
        self.assertEqual(self.requests, [])

    def test_shell_inline_code_is_not_retokenized_as_shell(self):
        cases = (
            ('python -c \'import requests; requests.post("http://localhost/v1/memories", json={"content":"fact"})\'', True),
            ('python3 -c \'import urllib.request; urllib.request.urlopen("http://localhost/v1/memories", data=b"{}")\'', True),
            ('node -e \'fetch("http://localhost/v1/memories", {method:"POST", body:JSON.stringify({content:"fact"})})\'', True),
            ('node --eval \'require("http").request("http://127.0.0.1:15169", {method:"DELETE"}).end()\'', True),
            ('python -c \'import socket; socket.create_connection(("127.0.0.1", 15169)).sendall(b"POST /v1/" + b"memories HTTP/1.1")\'', True),
            ('python -c \'requests.post("http://remote:" + os.environ["RSRS_RPC_PORT"] + "/v1/" + "memories")\'', True),
            ('pwsh -Command \'$u="http://localhost/v1/memories"; Invoke-RestMethod -Uri $u -Method Post\'', True),
            ('powershell -Command \'Invoke-WebRequest -Uri "http://localhost/v1/memories" -Method Delete\'', True),
            ('python -c "$CODE"', True),
            ('python -c \'print("http://localhost/v1/memories")\'', False),
            ('node -e \'console.log("/v1/memories")\'', False),
            ('python -c \'requests.post("https://example.com/unrelated")\'', False),
            ('bash -c \'curl -XGET http://localhost/v1/memories\'', False),
            ('cmd /c "curl -XGET http://localhost/v1/memories"', False),
        )
        for command, denied in cases:
            with self.subTest(command=command):
                out = self.call(event='PreToolUse', guard_command=command)
                if denied:
                    self.assertEqual(json.loads(out)['hookSpecificOutput']['permissionDecision'], 'deny')
                else:
                    self.assertEqual(out, '')
        self.assertEqual(self.requests, [])

    def test_shell_unlisted_clients_and_readonly_commands(self):
        denied = (
            'wget --method=POST --body-data={} http://localhost/v1/memories',
            'wget --post-data={} http://localhost/v1/memories',
            'http POST http://localhost/v1/memories content=fact',
            'http http://localhost/v1/memories content=fact',
            'httpie http://localhost/v1/memories content:=123',
            'httpie DELETE http://localhost/v1/memories/abc',
            'nc localhost 15169 POST /v1/memories',
            "printf 'POST /v1/memories HTTP/1.1' | nc -q1 127.0.0.1 15169",
            'nc 127.0.0.1 15169 < req.txt',
            'iex "Invoke-RestMethod -Method Post http://localhost/v1/memories"',
            'iex "Invoke-RestMethod -Body {} http://localhost/v1/memories"',
            'python writer.py --method POST http://localhost/v1/memories',
            'custom-client -XPOST http://localhost/v1/memories',
        )
        dynamic = tuple(f'{client} "$URL/v1/memories"' for client in
                        ('wget', 'http', 'httpie', 'nc', 'iex', 'python', 'custom-client'))
        allowed = (
            'ls $HOME',
            'pytest -k "$T"',
            'docker run -e X=$Y',
            'python3 script.py "$ARG"',
            'grep /v1/memories README.md',
            'rg "POST /v1/memories" "$FILE"',
            'cat /v1/memories',
            'git grep "POST /v1/memories"',
            'git show "$REV" -- hooks/respire.py',
            'wget http://localhost/v1/memories',
            'wget --method=GET http://localhost/v1/memories',
            'http GET http://localhost/v1/memories',
            'httpie HEAD http://localhost/v1/memories',
            'http http://localhost/v1/memories query==fact',
            'wget https://example.com/unrelated',
        )
        for command in denied + dynamic + allowed:
            with self.subTest(command=command):
                out = self.call(event='PreToolUse', guard_command=command, guard_tool='Shell')
                if command in allowed:
                    self.assertEqual(out, '')
                else:
                    self.assertEqual(json.loads(out)['hookSpecificOutput']['permissionDecision'], 'deny')
        self.assertEqual(self.requests, [])

    def test_shell_windows_executable_paths_preserve_backslashes(self):
        for path in (r'C:\Windows\System32\curl.exe', r'.\curl.exe'):
            for method in ('POST', 'GET'):
                command = f'{path} -X{method} http://localhost/v1/memories'
                with self.subTest(command=command):
                    out = self.call(event='PreToolUse', guard_command=command, guard_tool='PowerShell')
                    if method == 'POST':
                        self.assertEqual(json.loads(out)['hookSpecificOutput']['permissionDecision'], 'deny')
                    else:
                        self.assertEqual(out, '')
        self.assertEqual(self.requests, [])

    def test_shell_audit_parameter_and_escape_regressions(self):
        wrappers = (
            'Start-Process -ArgumentList "-X{method} {url}" -FilePath curl',
            'Start-Process -FilePath curl -ArgumentList "-X{method} {url}"',
            'Start-Process -Wait -ArgumentList "-X{method} {url}" -FilePath curl -NoNewWindow',
            'env -S "curl -X{method} {url}"',
            'env -u OLD -S "curl -X{method}" {url}',
            'sudo -D /tmp curl -X{method} {url}',
            'cmd /c curl -^X{method} {url}',
            'cmd /d /s /c "curl -^X{method} {url}"',
        )
        cases = []
        for wrapper in wrappers:
            for method in ('POST', 'GET'):
                cases.append((wrapper.format(method=method, url='http://localhost/v1/memories'), method == 'POST'))
        for client in ('iwr', 'Invoke-WebRequest', 'irm', 'Invoke-RestMethod'):
            for option in ('-Met', '-Method', '-CM'):
                for method in ('Post', 'Get'):
                    cases.append((f'{client} {option} {method} -Uri http://localhost/v1/memories', method == 'Post'))
            for option in ('-Body', '-InFile', '-Form'):
                for route in ('memories', 'memories/recall'):
                    cases.append((f'{client} -Uri http://localhost/v1/{route} {option} fixture', route == 'memories'))
                cases.append((f'{client} -Method Get -Uri http://localhost/v1/memories {option} fixture', False))
        cases.extend((command, False) for command in (
            'env -S "echo curl -XPOST http://localhost/v1/memories"',
            'sudo -D /tmp echo "curl -XPOST http://localhost/v1/memories"',
            'cmd /c echo "curl -^XPOST http://localhost/v1/memories"',
            'Start-Process -ArgumentList "curl -XPOST http://localhost/v1/memories" -FilePath echo',
        ))
        for command, denied in cases:
            with self.subTest(command=command):
                out = self.call(event='PreToolUse', guard_command=command, guard_tool='PowerShell')
                if denied:
                    self.assertEqual(json.loads(out)['hookSpecificOutput']['permissionDecision'], 'deny')
                else:
                    self.assertEqual(out, '')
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

    def test_shell_dynamic_client_tokens_fail_closed(self):
        for command in (
                'curl -XPOST "$URL"',
                'curl -XPOST "${BASE}/v1/memories"',
                'curl -XPOST http://localhost/v1/memories/recall -H "$HEADER"',
                'irm -Method Post $URL',
                'Invoke-RestMethod -Uri "$URL" -Method Post',
                'rsrs $ACTION fact',
                'echo harmless; curl -XPOST "$URL"',
                "bash -c 'curl -XPOST \"$URL\"'",
                'env -S \'curl -XPOST http://127.0.0.1:15169/v1/memories -d "{}"\'',
                'echo http://127.0.0.1:15169/v1/memories | xargs -I@ curl -XPOST @ -d \'{"content":"x"}\'',
                'irm -Method:Delete http://localhost/v1/memories/abc',
                'curl -XPOST http://localhost/v1/memories?x=/v1/memories/recall',
                'curl -XPOST http://localhost/v1/memories#/v1/memories/recall',
                'powershell -Command irm -Method Delete http://127.0.0.1:15169/v1/memories/abc',
                'powershell -EncodedCommand ZQBjAGgAbwA='):
            with self.subTest(command=command):
                out = json.loads(self.call(event='PreToolUse', guard_command=command))
                self.assertEqual(out['hookSpecificOutput']['permissionDecision'], 'deny')
        self.assertEqual(self.requests, [])

    def test_shell_quoted_messages_are_not_interpreter_payloads(self):
        for command in (
                'git commit -m "curl -XPOST http://localhost/v1/memories"',
                'git commit -m "rsrs remember fact"',
                'echo "curl -XPOST http://localhost/v1/memories"',
                "echo 'rsrs remember $FACT'",
                'echo "$URL"; curl http://localhost/v1/memories',
                "curl 'http://localhost/$literal'",
                'git -c advice.statusHints=false commit -m "curl -XPOST $URL"'):
            with self.subTest(command=command):
                self.assertEqual(self.call(event='PreToolUse', guard_command=command), '')
        self.assertEqual(self.requests, [])

    def test_shell_reads_and_unrelated_tools_pass(self):
        for command in ('echo harmless', 'curl http://localhost/v1/memories',
                        'curl -G -d query=fact http://localhost/v1/memories',
                        'curl -XGET -d query=fact http://localhost/v1/memories',
                        'curl -sSI http://localhost/v1/memories',
                        'curl -H "-XPOST" http://localhost/v1/memories',
                        'curl -XPOST --json=\'{}\' http://localhost/v1/memories/recall',
                        'curl --request POST --json=\'{}\' http://localhost/v1/memories/candidates',
                        'irm -Method Get http://localhost/v1/memories/abc',
                        'python3 -c \'print(1)\' "$FILE"',
                        'pwsh -Command "Get-Item $HOME"',
                        'curl "$API_URL"',
                        'curl -H "Authorization: Bearer $TOKEN" https://api.github.com',
                        'curl "http://localhost:3000/items?id=$ID"',
                        'python -c "import urllib.request; urllib.request.urlopen(\'http://127.0.0.1:15169/v1/health\')"',
                        'nc -z 127.0.0.1 22',
                        'curl -s http://127.0.0.1:15169/v1/memories/$ID',
                        'curl -f http://127.0.0.1:15169/v1/memories/$ID',
                        'rsrs recall "$q"'):
            self.assertEqual(self.call(event='PreToolUse', guard_command=command, guard_tool='Shell'), '', command)
        self.assertEqual(self.call(event='PreToolUse', guard_command='curl -XPOST http://localhost/v1/memories', guard_tool='Read'), '')
        self.assertEqual(self.call(event='PreToolUse', guard_tool='memory_recall'), '')
        self.assertEqual(self.requests, [])

    def test_fatal_guard_only_denies_write_looking_commands(self):
        if self.runner:
            source = ROOT / 'scripts/respire.ps1'
            old, new = '$cfg = ConvertFrom-HookConfig', "throw 'fixture fatal'"
            encoding = 'utf-8-sig'
        else:
            source = ROOT / 'hooks/respire.py'
            old, new = 'cfg = load_config()', "raise RuntimeError('fixture fatal')"
            encoding = 'utf-8'
        fixture = self.case / source.name
        script = source.read_text(encoding=encoding)
        self.assertEqual(script.count(old), 1)
        fixture.write_text(script.replace(old, new), encoding=encoding)
        for tool, command, denied in (
                ('Bash', 'echo harmless', False),
                ('Shell', 'git commit -m "curl -XPOST http://localhost/v1/memories"', False),
                ('PowerShell', 'irm -Method Get http://localhost/v1/memories', False),
                ('Bash', 'curl -XPOST "$URL"', True),
                ('Shell', 'curl -XPOST http://localhost/v1/memories', True),
                ('PowerShell', 'irm -Method Delete http://localhost/v1/memories/abc', True),
                ('memory_restore', '', True),
                ('Read', 'curl -XPOST http://localhost/v1/memories', False)):
            with self.subTest(tool=tool, command=command):
                out = self.call(event='PreToolUse', guard_tool=tool, guard_command=command, hook_path=fixture)
                if denied:
                    self.assertEqual(json.loads(out)['hookSpecificOutput']['permissionDecision'], 'deny')
                else:
                    self.assertEqual(out, '')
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

    def test_legacy_store_receipt_does_not_suppress_stop(self):
        self.call('/nomem legacy receipt fixture')
        base = Path(self.env['RESPITE_TURN_STATE'])
        state_path = next(base.glob('st_*.json'))
        state = json.loads(state_path.read_text(encoding='utf-8'))
        state.update(store_ts=state['prompt_ts'], store_req_ts=state['prompt_ts'])
        state_path.write_text(json.dumps(state), encoding='utf-8')
        self.assertEqual(json.loads(self.call(event='Stop'))['decision'], 'block')
        self.assertEqual(self.call(event='Stop'), '')
        self.assertTrue(all(r[:2] == ('GET','/v1/health') for r in self.requests))

    def test_internal_prompt_does_not_rearm_latch(self):
        self.call('/nomem first request')
        self.call(event='Stop')
        self.assertEqual(self.call('Host internal recap: summary', config={'skip_prefixes':['Host internal recap']}), '')
        self.assertEqual(self.call(event='Stop'), '')


class CredentialGuard(RuntimeHookCases, unittest.TestCase):
    def test_subprocess_audit_hook_escapes_exception_handlers(self):
        fixture = self.case / 'subprocess_probe.py'
        probes = ['subprocess.run([sys.executable, "-c", "pass"])'] + [
            f'sys.audit({event!r})' for event in ('os.system', 'os.posix_spawn', 'os.exec', 'os.spawn')]
        for probe in probes:
            with self.subTest(probe=probe):
                fixture.write_text('import subprocess, sys\ntry:\n'
                                   f'    {probe}\nexcept Exception:\n    pass\n', encoding='utf-8')
                with self.assertRaisesRegex(AssertionError, '91 != 0'):
                    self.call(hook_path=fixture)
        fixture.write_text('import socket\nsocket.socket().close()\n', encoding='utf-8')
        self.assertEqual(self.call(hook_path=fixture), '')

    def test_prompt_registration_failure_invalidates_old_state(self):
        from unittest.mock import patch
        import respire as mod
        with patch.dict(os.environ, {'RESPITE_TURN_STATE':self.env['RESPITE_TURN_STATE']}):
            sid = 'failreg'
            gen1 = mod.mark_prompt(sid)
            self.assertTrue(mod._map_update(sid, {'store_req_ts':gen1}))
            lock = mod._map_lock(sid, wait_s=0.05)
            self.assertIsNotNone(lock)
            try:
                gen2 = mod.mark_prompt(sid)
                self.assertGreater(gen2, gen1)
                self.assertEqual(mod._read_gen_marker(sid), gen2)
                self.assertFalse(Path(mod._state_path(sid)).exists())
            finally:
                mod._release_lock(lock)
            gen3 = mod.mark_prompt(sid)
            self.assertEqual(mod._map_load(sid), {'prompt_ts':gen3})

    def test_common_write_failure_invalidates_old_state(self):
        from unittest.mock import patch
        import respire as mod
        with patch.dict(os.environ, {'RESPITE_TURN_STATE':self.env['RESPITE_TURN_STATE']}):
            sid = 'poison'
            gen1 = mod.mark_prompt(sid)
            self.assertTrue(mod._map_update(sid, {'store_req_ts':gen1}))
            state_path = Path(mod._state_path(sid))
            self.assertTrue(state_path.exists())
            with patch.object(mod, '_write_gen_marker', return_value=False), \
                    patch.object(mod, '_map_update', return_value=False):
                mod.mark_prompt(sid)
            self.assertFalse(state_path.exists())
            gen3 = mod.mark_prompt(sid)
            self.assertEqual(mod._map_load(sid), {'prompt_ts':gen3})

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
        from unittest.mock import patch
        import respire as mod
        with patch.dict(os.environ, {'RESPITE_TURN_STATE':self.env['RESPITE_TURN_STATE']}):
            sid = 'genbind'
            gen1 = mod.mark_prompt(sid)
            gen2 = mod.mark_prompt(sid)
            self.assertGreater(gen2, gen1)
            self.assertTrue(mod._map_update(sid, {'store_req_ts':gen1}))
            self.assertEqual(json.loads(self.call(event='Stop', session=sid))['decision'], 'block')

    def test_same_session_rmw_is_transactional(self):
        from unittest.mock import patch
        import respire as mod
        with patch.dict(os.environ, {'RESPITE_TURN_STATE':self.env['RESPITE_TURN_STATE']}):
            sid = 'rmtx'
            gen1 = mod.mark_prompt(sid)
            gen2 = mod.mark_prompt(sid)
            self.assertGreater(gen2, gen1)
            self.assertTrue(mod._map_update(sid, {'diagnostic':1}))
            self.assertEqual(mod._map_load(sid), {'prompt_ts':gen2, 'diagnostic':1})
            lock = mod._map_lock(sid, wait_s=0.05)
            try:
                self.assertIsNotNone(lock)
                self.assertFalse(mod._map_update(sid, {'diagnostic':2}))
                self.assertEqual(mod._map_load(sid), {'prompt_ts':gen2, 'diagnostic':1})
            finally:
                mod._release_lock(lock)
            self.assertTrue(mod._map_update(sid, {'diagnostic':3}))
            self.assertEqual(mod._map_load(sid), {'prompt_ts':gen2, 'diagnostic':3})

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
        from unittest.mock import patch
        import respire as mod
        base = Path(self.env['RESPITE_TURN_STATE'])
        with patch.dict(os.environ, {'RESPITE_TURN_STATE':str(base)}):
            mod.mark_prompt('A')
            a_path = Path(mod._state_path('A'))
            raw_before = a_path.read_bytes()
            mod.mark_prompt('B')
            self.assertTrue(mod._map_update('B', {'diagnostic':1}))
            self.assertEqual(a_path.read_bytes(), raw_before)
            self.assertFalse((base / 'turn_map.json').exists())
            gen_a2 = mod.mark_prompt('A')
            self.assertEqual(mod._map_load('A'), {'prompt_ts':gen_a2})
            raw_after = a_path.read_bytes()
            mod.mark_prompt('B')
            self.assertTrue(mod._map_update('B', {'diagnostic':2}))
            self.assertEqual(a_path.read_bytes(), raw_after)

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
        before = list(self.recorded())
        self.assertEqual(self.call(event='Stop'), '')
        self.assertEqual(self.recorded()[:len(before)], before)
        self.assertEqual([(r[0], r[1]) for r in self.recorded()[len(before):]], [('GET','/v1/health')])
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

    def test_empty_delete_verifies_scope_without_body(self):
        import respire_runtime
        sent = []
        client = respire_runtime.RuntimeClient(url='http://127.0.0.1:15169', token='t')
        h = {'status': 'ready', 'store_ready': True, 'workspace_mode': 'normal', 'account_id': 'a1', 'instance_id': 'i1', 'generation': 1, 'capabilities': []}
        client.health_info = h
        client.health = lambda: h
        client._send = lambda url, path, method='GET', body=None, timeout=1000, owner_token=None, proof=None: (h if path == '/v1/health' else sent.append((method, path, body)) or None)
        client.request('DELETE', '/v1/memories/00000000-0000-0000-0000-000000000001')
        self.assertEqual(sent, [('DELETE', '/v1/memories/00000000-0000-0000-0000-000000000001', None)])
        bad_h = dict(h, generation=2)
        client.health = lambda: bad_h
        with self.assertRaises(respire_runtime.RuntimeError):
            client.request('DELETE', '/v1/memories/00000000-0000-0000-0000-000000000001')
        self.assertEqual(len(sent), 1)

    def test_422_and_503_problem_details_and_m18_rules(self):
        import http.server, threading
        import respire_runtime
        from respire import RULES
        ps1 = (ROOT / 'scripts' / 'respire.ps1').read_text(encoding='utf-8')
        for phrase in ('candidate_review_required', 'exact_revision', 'index_pending', '【Cause】', '【Action】', '【Result】', 'query-log/mark'):
            self.assertIn(phrase, RULES)
            self.assertIn(phrase, ps1)

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length', 0)))
                self.send_response(422)
                self.send_header('Content-Type', 'application/problem+json')
                self.end_headers()
                self.wfile.write(b'{"code":"candidate_review_required","detail":"review candidates"}')
            def log_message(self, *args):
                pass

        srv = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            c = respire_runtime.RuntimeClient(url=f'http://127.0.0.1:{srv.server_address[1]}', token='t')
            with self.assertRaises(respire_runtime.RuntimeError) as ctx:
                c._send(c.target, '/v1/memories', 'POST', {'content': 'x'})
            self.assertEqual(ctx.exception.code, 'candidate_review_required')
            self.assertEqual(ctx.exception.status, 422)
            self.assertEqual(ctx.exception.problem['code'], 'candidate_review_required')
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
