"""Keep the agent's terminal instructions consistent with the executable interface."""
import contextlib
import io
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from tests.test_launcher import launcher

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / 'AGENTS.md').read_text(encoding='utf-8')


class AgentsDocTests(unittest.TestCase):
    def test_windows_path_guidance_is_consistent(self):
        self.assertNotIn('Its length does not matter.', DOC)
        self.assertEqual(DOC.count('200 characters'), 2)
        self.assertIn('260 characters or more', DOC)
        from fusion_bulk_export.names import OUTPUT_ROOT_LIMIT, windows_length
        self.assertEqual(OUTPUT_ROOT_LIMIT, 200)
        self.assertEqual(windows_length('\U0001f600'), 2)

    def test_check_scope_and_failure_are_documented(self):
        self.assertIn('Moved or deleted older versions are not checked.', DOC)
        self.assertIn('failed exports make this command exit 1', DOC)
        self.assertIn('`check OUT --json` gives the same counts as one JSON object', DOC)
        # check_folder counts failed exports as failed checks, even with no missing files.
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            (output / 'manifest.json').write_text(json.dumps(dict(entries=[
                dict(key='example', name='Example', status='failed', kind='design', files=[])
            ])), encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(launcher.check(output), 1)

    def test_moves_and_missing_files_are_documented(self):
        for text in ('Moved this run: N; renamed: N',
                     'without exporting again',
                     'could not be moved or renamed (a file in the way or in use)',
                     'the next run tries again',
                     'Stale .f3z after a linked design moved or was renamed',
                     '`python3 scripts/autorun.py bundle OUT` again (no Fusion)',
                     'Check reports a missing-files count',
                     'Run the export again to restore missing files.'):
            self.assertIn(text, DOC)

    def test_account_change_requires_investigation(self):
        self.assertIn('`account_changed`: do not rerun', DOC)
        self.assertIn('`output_unwritable`, `account_changed`); 75', DOC)
        self.assertIn('Do not run again', launcher.ACCOUNT_CHANGED_LINE)

    def test_quoted_status_messages_match_output(self):
        # N in documentation stands for a plural count; compare the entire quotation.
        quotes = re.findall(r'"([^"\n]*(?:\n[^"\n]*)?)"', DOC)
        prefixes = ('Links: N', 'Note: N designs', 'Warning: N designs', 'Slow: N')
        messages = [' '.join(q.split()).replace('N ', '2 ') for q in quotes
                    if q.startswith(prefixes)]
        self.assertEqual(len(messages), 4)
        manifest = dict(entries=[dict(kind='design', status='failed', fusion_error='missing'),
                                 dict(kind='design', status='failed', fusion_error='missing')]
                        + [dict(kind='design', status='done', files=[], references_unreadable=True,
                                references_out_of_date=True, slow_seconds=61) for _ in range(2)])
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            (output / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            lines = launcher.summary(output)
        for message in messages:
            self.assertTrue(any(message in line for line in lines), message)

    def test_documented_export_options_parse(self):
        with patch.object(launcher, 'start', return_value=0) as start:
            self.assertEqual(launcher.main(['export', str(Path(tempfile.gettempdir()) / 'agents-doc-out'),
                '--project', 'one', '--project', 'two', '--folder', 'one:Folder/Sub',
                '--folder', 'two:id=folder', '--limit', '3', '--designs-only', '--no-step',
                '--older-versions', 'keep', '--restart-fusion', '--no-tool-libraries', '--f3z']), 0)
            args = start.call_args[0][0]
        self.assertEqual(args.project, ['one', 'two'])
        self.assertEqual(launcher.folder_map(args.folder),
                         {'one': ['Folder/Sub'], 'two': [dict(id='folder')]})
        self.assertEqual(args.limit, 3)
        self.assertEqual(args.restart_fusion, 'polite')
        self.assertTrue(args.no_step and args.designs_only and args.f3z and args.no_tool_libraries)
