"""The agent file's progress (jobs.RunHooks, docs/job-protocol.md) while an export without a status
file runs: the button's, or an autorun.json job. Start, progress, a stop, a crash, a job from
another program, a file that cannot be written, and no name or path in it. Synthetic API."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests import fake_adsk as fake

fake.install()
from fusion_bulk_export import core, jobs  # noqa: E402
from tests.test_jobs import JobTestCase  # noqa: E402
from tests.test_manifest_schema import validate  # noqa: E402
from tests.test_ui import UIBase  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIELDS = {'done', 'total', 'current_number', 'failed', 'step', 'step_started', 'minutes_left', 'started', 'updated'}
SCHEMA = json.loads((ROOT / 'docs' / 'agent.schema.json').read_text(encoding='utf-8'))


def design(number, **fields):
    state = dict(phase='design', design=number, id='urn:secret', name='Secret Design', project_name='Secret Project',
                 path=['Secret Folder'], counts=dict(failed=0), minutes_left=None)
    return dict(state, **fields)


class ServiceTests(JobTestCase):
    """The service alone, with a clock the test moves."""
    def setUp(self):
        super().setUp()
        self.time = [100.0]
        self.service.clock = lambda: self.time[0]
        stamp = patch.object(jobs, 'now', lambda: 'time %g' % self.time[0])
        stamp.start()
        self.addCleanup(stamp.stop)
        self.busy['by'] = 'button'

    def agent(self):
        return json.loads(self.service.agent_path.read_bytes())

    def test_start_progress_and_end(self):
        hooks = self.service.begin_run(self.busy)
        self.assertEqual(self.agent()['progress'], dict(
            done=0, total=None, current_number=None, failed=0, step=None, step_started=None, minutes_left=None,
            started='time 100', updated='time 100'))
        self.time[0] = 103
        hooks.progress(design(3, items_listed=40, counts=dict(failed=2)))
        self.time[0] = 106
        hooks.progress(design(3, phase='step', step='open', step_started=5.0, counts=dict(failed=2), minutes_left=7))
        self.assertEqual(self.agent()['progress'], dict(
            done=2, total=40, current_number=3, failed=2, step='open', step_started='time 106', minutes_left=7,
            started='time 100', updated='time 106'))
        self.busy['by'] = None
        self.service.end_run(self.busy)
        self.assertNotIn('progress', self.agent())
        self.assertIsNone(self.agent()['busy'])
        self.time[0] = 120
        hooks.progress(design(4))  # late: nothing comes back
        self.assertNotIn('progress', self.agent())

    def test_written_at_most_every_two_seconds(self):
        hooks = self.service.begin_run(self.busy)
        writes = []
        original = jobs.write_json
        with patch.object(jobs, 'write_json', lambda path, value: (writes.append(self.time[0]), original(path, value))):
            for number in range(1, 101):
                self.time[0] += 0.25
                hooks.progress(design(number))
                self.service.beat(self.busy, 3)
        self.assertGreater(len(writes), 5)
        self.assertTrue(all(b - a >= jobs.PROGRESS_SECONDS for a, b in zip([100.0] + writes, writes)), writes)

    def test_a_long_step_shows_its_age(self):
        hooks = self.service.begin_run(self.busy)
        self.time[0] = 101  # too soon to be written by the report itself
        hooks.progress(design(1, phase='step', step='step', step_started=1.0))
        self.assertIsNone(self.agent()['progress']['step'])
        self.time[0] = 103  # Fusion is held up: only the watcher comes by
        self.service.beat(self.busy, 3)
        self.assertEqual((self.agent()['progress']['step'], self.agent()['progress']['step_started']), ('step', 'time 101'))
        self.time[0] = 400
        self.service.beat(self.busy, 3)
        self.assertEqual((self.agent()['updated'], self.agent()['progress']['updated']), ('time 400', 'time 101'))

    def test_the_same_step_keeps_its_start_and_a_new_one_gets_its_own(self):
        hooks = self.service.begin_run(self.busy)
        starts = []
        for state in (dict(phase='listing'), dict(phase='listing'),
                      design(1, phase='step', step='open', step_started=1.0),
                      design(2, phase='step', step='open', step_started=2.0), dict(phase='f3z')):
            self.time[0] += 1
            hooks.progress(state)
            starts.append((hooks.facts['step'], hooks.facts['step_started']))
        self.assertEqual(starts, [('listing', 'time 101'), ('listing', 'time 101'), ('open', 'time 103'),
                                  ('open', 'time 104'), ('f3z', 'time 105')])

    def test_building_bundles_keeps_the_failed_count(self):
        hooks = self.service.begin_run(self.busy)
        hooks.progress(design(5, counts=dict(failed=3)))
        hooks.progress(dict(phase='f3z', design=1, counts=core.new_counts()))
        self.assertEqual((hooks.facts['done'], hooks.facts['failed']), (4, 3))

    def test_a_crash_leaves_a_stale_file_that_the_next_start_replaces(self):
        self.service.pid = 2147483647
        self.service.begin_run(self.busy).progress(design(2))
        left = self.agent()  # nothing ended the run
        self.assertEqual((left['busy'], left['pid'], left['updated']), ('button', 2147483647, 'time 100'))
        self.assertIn('progress', left)
        after = jobs.Service('9.9.9', 'x', home=self.home)
        after.setup()
        after.recover({'by': None, 'job': None})
        after.write_agent({'by': None, 'job': None})
        self.assertNotIn('progress', self.agent())

    def test_a_file_that_cannot_be_written_never_reaches_the_export(self):
        tries = []

        def refused(path, value):
            tries.append(self.time[0])
            raise PermissionError('in use')
        with patch.object(jobs, 'write_json', refused):
            hooks = self.service.begin_run(self.busy)
            for number in range(1, 41):
                self.time[0] += 0.1
                hooks.progress(design(number))
            self.assertLessEqual(len(tries), 3)  # not once per item
            hooks.progress({'counts': 5})  # nor does a report it cannot read
            self.busy['by'] = None
            self.service.end_run(self.busy)
        self.service.beat(self.busy, 3)  # the watcher's next poll puts it right
        self.assertNotIn('progress', self.agent())

    def test_stopping_the_add_in_during_an_export_leaves_no_file(self):
        hooks = self.service.begin_run(self.busy)
        self.service.remove_agent()
        self.time[0] += 60
        hooks.progress(design(2))
        self.assertFalse(self.service.agent_path.exists())

    def test_only_known_steps_are_named(self):
        hooks = self.service.begin_run(self.busy)
        hooks.progress(design(1, phase='step', step='Secret Design', step_started=1.0))
        self.assertIsNone(hooks.facts['step'])
        self.assertNotIn('ecret', json.dumps(hooks.facts))

    def test_a_job_from_another_program_has_only_its_status_file(self):
        self.busy['by'] = None
        written = []
        original = jobs.write_json

        def recording(path, value):
            written.append((Path(path).name, json.loads(json.dumps(value))))
            return original(path, value)
        self.submit()
        with patch.object(jobs, 'write_json', recording):
            self.time[0] += 1
            self.handle()
        agents = [value for name, value in written if name == 'fusion-bulk-export.json']
        self.assertIn('job-1', [value['job'] for value in agents])
        self.assertTrue(all('progress' not in value for value in agents))
        statuses = [value for name, value in written if name == 'job-1.status.json']
        self.assertTrue(all(set(value['progress']) == {'done', 'total', 'current', 'current_number'}
                            for value in statuses))
        self.assertEqual(self.status()['state'], 'done')


class AddInTests(UIBase):
    """Through the add-in: the button, and an autorun.json job."""
    def setUp(self):
        super().setUp()
        home = tempfile.TemporaryDirectory(prefix='home-')
        self.addCleanup(home.cleanup)
        self.home = Path(home.name).resolve()
        self.app.version = 'test-version'
        patcher = patch.dict(self.module._jobs, home=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)
        every = patch.object(jobs, 'PROGRESS_SECONDS', 0)  # each report is written
        every.start()
        self.addCleanup(every.stop)
        self.written = []
        original = jobs.write_json

        def recording(path, value):
            self.written.append(json.loads(json.dumps(value)))
            return original(path, value)
        writer = patch.object(jobs, 'write_json', recording)
        writer.start()
        self.addCleanup(writer.stop)
        project = self.app.data.dataHubs.item(0).dataProjects.item(0)
        project.name = 'Secret Project'
        self.app.data.dataHubs.item(0).name = 'Secret Hub'
        files = [fake.File('Secret Design %d' % number, 'secret-id-%d' % number) for number in range(3)]
        project.rootFolder = fake.folder(folders=[fake.folder('Secret Folder', files=files)])

    def agent(self):
        return json.loads((self.home / '.cad-export' / 'agents' / 'fusion-bulk-export.json').read_bytes())

    def check(self, by):
        running = [value for value in self.written if 'progress' in value]
        self.assertTrue(running)
        for value in running:
            self.assertEqual((value['busy'], value['job'], value['protocol']), (by, None, 1))
            self.assertEqual(set(value['progress']), FIELDS)
            validate(value, SCHEMA, SCHEMA)
            text = json.dumps(value['progress'])
            for private in ('ecret', '/', '\\', self.temp.name, str(self.home)):
                self.assertNotIn(private, text)
        self.assertIn('button_progress', self.agent()['features'])
        self.assertNotIn('progress', self.agent())
        self.assertIsNone(self.agent()['busy'])
        self.assertIsNone(self.module._busy['by'])
        return [value['progress'] for value in running]

    def test_button_export(self):
        self.export()
        seen = self.check('button')
        self.assertEqual((seen[0]['done'], seen[0]['step']), (0, None))
        self.assertEqual(max(value['done'] for value in seen), 2)
        self.assertEqual(max(value['current_number'] or 0 for value in seen), 3)
        self.assertLessEqual({'listing', 'open', 'f3d', 'step'}, {value['step'] for value in seen})

    def test_button_export_that_is_stopped(self):
        original = core.Exporter.export_one

        def then_cancel(exporter, *args, **kwargs):
            self.progress.wasCancelled = True
            return original(exporter, *args, **kwargs)
        with patch.object(core.Exporter, 'export_one', then_cancel):
            self.export()
        self.assertLess(max(value['done'] for value in self.check('button')), 2)

    def test_button_export_that_fails(self):
        with patch.object(core.Exporter, 'run', side_effect=RuntimeError('broken')):
            self.open_dialog().execute.handlers[0].notify(None)
        self.check('button')

    def test_command_line_job(self):
        self.open_dialog()
        output = Path(self.temp.name) / 'job'
        (self.addin / 'autorun.json').write_text(json.dumps(dict(output=str(output), tool_libraries=False)),
                                                 encoding='utf-8')
        self.module.AutorunEvent().notify(None)
        self.assertTrue((output / 'autorun-result.json').is_file())
        self.assertEqual(max(value['done'] for value in self.check('job')), 2)

    def test_without_the_job_service_the_button_exports_as_before(self):
        with patch.dict(self.module._jobs, home=False):
            self.export()
        self.assertEqual(self.written, [])
        self.assertTrue((Path(self.temp.name) / 'manifest.json').is_file())


if __name__ == '__main__':
    unittest.main()
