"""Pending relocation metadata is private and is not another exported item."""
import contextlib
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from tests import fake_adsk as fake
from tests.test_launcher import launcher, _original_summary
from tests.status_schema import validate

fake.install()
from fusion_bulk_export import autorun, jobs, report


class MoveReaderTests(unittest.TestCase):
    def test_handmade_pending_moves(self):
        marker = 'PRIVATE_RELOCATION_MARKER'
        # A crash can leave sources present, targets present, both, or neither.
        for placement in ('source', 'target', 'both', 'neither'):
            for error in (None, 'PermissionError'):
                with self.subTest(placement=placement, error=error), tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    entry = dict(key='design', id='design', kind='design', version=1,
                                 name='Synthetic', hub='Hub', project='Project', path=[],
                                 status='done', files=[dict(path='source.pdf', role='pdf', bytes=4)])
                    manifest = dict(entries=[entry], runs=[])
                    for name in ('source', 'target'):
                        if placement in (name, 'both'):
                            (root / (name + '.pdf')).write_bytes(b'test')

                    def snapshot(value):
                        (root / 'manifest.json').write_text(json.dumps(value))
                        outputs = []
                        for command in (['status'], ['status', '--json'], ['check'], ['bundle']):
                            stream = io.StringIO()
                            with patch.object(launcher, 'summary', _original_summary), contextlib.redirect_stdout(stream):
                                code = launcher.main([command[0], str(root)] + command[1:])
                            text = stream.getvalue()
                            self.assertNotIn(marker, text)
                            if command == ['status', '--json']:
                                facts = json.loads(text)
                                validate(facts)
                                self.assertEqual(facts['groups']['designs']['entries'], 1)
                                self.assertEqual(facts['bytes'], 4)
                            outputs.append((code, text))
                        outputs.extend((report.render_html(value, {}, {}), report.render_csv(value, {})))
                        inventory = autorun.inventory(fake.data([fake.File(identity='design')]),
                                                      NS(write=lambda line: None), output=root)
                        outputs.append(inventory['counts'])
                        return outputs

                    baseline = snapshot(copy.deepcopy(manifest))
                    entry['move_plan'] = dict(facts=dict(name=marker), key=marker, hub=marker,
                                              project=marker, path=[marker], files=[
                                                  dict(source='source.pdf', target='target.pdf')])
                    if error:
                        entry['relocate_error'] = error
                    outputs = snapshot(manifest)
                    if error:
                        # A recorded move error is reported by status (count only) and as a note in index.html and index.csv.
                        self.assertIn('1 designs could not be moved or renamed', outputs[0][1])
                        self.assertEqual(json.loads(outputs[1][1])['move_errors'], 1)
                        self.assertIn('Could not move', outputs[4])
                        self.assertIn('Could not move', outputs[5])
                        # check, bundle and the inventory counts are unchanged.
                        keep = (2, 3, 6)
                        outputs = [outputs[i] for i in keep]
                        baseline = [baseline[i] for i in keep]
                    self.assertEqual(outputs, baseline)

    def test_job_counts_do_not_double_count_moves(self):
        # Job protocol uses a fixed projection of run counts, not manifest metadata.
        counts = jobs.status_counts(dict(up_to_date=1, moved=1, failed=0))
        self.assertEqual(counts['up_to_date'], 1)
        self.assertEqual(sum(counts.values()), 1)
        self.assertNotIn('moved', counts)
