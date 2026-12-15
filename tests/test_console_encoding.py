"""Legacy console encodings must not interrupt command output."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
NAME = '模型😀 café'


class ConsoleEncodingTests(unittest.TestCase):
    def test_commands_with_legacy_output(self):
        with tempfile.TemporaryDirectory(dir=ROOT / '.lane') as temporary:
            folder = Path(temporary) / NAME
            folder.mkdir()
            (folder / 'manifest.json').write_text(json.dumps(dict(entries=[dict(
                id='one', name=NAME, status='done', files=[dict(path=NAME + '.step')])])), encoding='utf-8')
            (folder / 'index.html').write_text('', encoding='utf-8')
            (folder / 'autorun-result.json').write_text(json.dumps(dict(mode='inventory', counts={})), encoding='utf-8')
            # Fusion is unavailable. Replace only job submission with the real result
            # reader, using the synthetic result a completed inventory would leave.
            inventory = (
                'import os, sys; sys.path.insert(0, sys.argv.pop(1)); import autorun; '
                'os.utime(os.path.join(sys.argv[-1], "autorun-result.json"), None); '
                'autorun.start = lambda args: autorun.wait(autorun.REPO, '
                'autorun.check_output(args.output), args.timeout); '
                'sys.exit(autorun.main())')
            commands = [
                ([str(SCRIPTS / 'autorun.py'), 'status', str(folder)], 0, 'Report: ' + str(folder / 'index.html')),
                ([str(SCRIPTS / 'autorun.py'), 'check', str(folder), '--names'], 1, NAME),
                ([str(SCRIPTS / 'verify-export.py'), str(folder), '--names'], 1, NAME),
                (['-c', inventory, str(SCRIPTS), 'inventory', str(folder)], 0, 'Report: ' + str(folder / 'index.html')),
                ([str(SCRIPTS / 'install.py'), '--uninstall', '--target', str(folder)], 0, str(folder)),
            ]
            for encoding in ('cp1252', 'cp437', 'utf-8'):
                for redirect in (False, True):
                    for args, expected, output in commands:
                        with self.subTest(encoding=encoding, redirect=redirect, command=args[0]):
                            env = dict(os.environ, PYTHONIOENCODING=encoding, PYTHONUTF8='0',
                                       PYTHONDONTWRITEBYTECODE='1')
                            if redirect:
                                with (Path(temporary) / 'stdout').open('wb') as stream:
                                    done = subprocess.run([sys.executable, *args], env=env,
                                                          stdout=stream, stderr=subprocess.PIPE, timeout=30)
                                data = (Path(temporary) / 'stdout').read_bytes()
                            else:
                                done = subprocess.run([sys.executable, *args], env=env,
                                                      capture_output=True, timeout=30)
                                data = done.stdout
                            self.assertEqual(done.returncode, expected, done.stderr)
                            self.assertNotIn(b'UnicodeEncodeError', done.stderr)
                            self.assertIn(output.encode(encoding, errors='backslashreplace'), data)
