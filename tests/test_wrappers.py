#!/usr/bin/env python3
"""Run the same isolated Runtime contracts against native Windows PowerShell."""
import os
import shutil
import subprocess
import unittest

from test_ci import ROOT, RuntimeHookCases


class TestRespirePs1(RuntimeHookCases, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runner = shutil.which('powershell.exe' if os.name == 'nt' else 'pwsh')
        if not cls.runner:
            raise unittest.SkipTest('PowerShell is unavailable')

    def setUp(self):
        super().setUp()
        if os.name == 'nt':
            # Keep Windows' profile/module caches; Runtime and plugin paths stay fixture-owned.
            self.env.update({k: v for k, v in os.environ.items() if k.upper() in {
                'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMDATA',
                'PROGRAMFILES', 'PROGRAMFILES(X86)', 'PROGRAMW6432', 'PSMODULEPATH'}})

    def test_default_port_without_accessing_a_real_runtime(self):
        self.endpoint.unlink()
        command = ("$tokens=$null; $parseErrors=$null; $ast=[System.Management.Automation.Language.Parser]::ParseFile('"
                   + str(ROOT / 'scripts/respire.ps1').replace("'", "''")
                   + "', [ref]$tokens, [ref]$parseErrors); "
                   "$ast.FindAll({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] "
                   "-and $n.Name -in @('Connect-Runtime','Assert-RuntimeHealth','Test-RuntimeUnreachable')},$true) "
                   "| ForEach-Object { . ([scriptblock]::Create($_.Extent.Text)) }; "
                   "function Invoke-RuntimeHttp($runtime,$url) { $script:seenUrl=$url; "
                   "return [pscustomobject]@{status='ready';instance_id='unit';capabilities=@()} }; "
                   "$env:RSRS_RPC_PORT=$null; $T_PROBE=3; $runtime=@{}; Connect-Runtime $runtime; $script:seenUrl")
        result = subprocess.run([self.runner, '-NoProfile', '-NonInteractive', '-Command', command],
                                capture_output=True, env=self.env, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.decode().strip(), 'http://127.0.0.1:15169')
        self.assertEqual(self.requests, [])

    def test_powershell_syntax_and_windows_encoding(self):
        script = ROOT / 'scripts/respire.ps1'
        if os.name == 'nt':
            self.assertTrue(script.read_bytes().startswith(b'\xef\xbb\xbf'), 'PS 5.1 needs the UTF-8 BOM')
        command = ('$tokens=$null; $parseErrors=$null; '
                   '[void][System.Management.Automation.Language.Parser]::ParseFile('
                   "'" + str(script).replace("'", "''") + "', [ref]$tokens, [ref]$parseErrors); "
                   '$parseErrors | Out-String | Write-Output; if ($parseErrors.Count) { exit 1 }')
        result = subprocess.run([self.runner, '-NoProfile', '-NonInteractive', '-Command', command],
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=2)
