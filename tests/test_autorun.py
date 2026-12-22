"""Unattended export: configuration, inventory, project selection, limit, stop."""
import importlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import fake_adsk as fake

fake.install()
from fusion_bulk_export import core
from fusion_bulk_export.autorun import run_autorun


class AutorunTests(unittest.TestCase):
    def setUp(self):
        from tests.fusion_time import use_virtual_time
        use_virtual_time(self)
        import adsk
        adsk.doEvents = lambda: None
        adsk.core.CommandEventHandler = object
        adsk.core.CommandCreatedEventHandler = object
        self.temp = tempfile.TemporaryDirectory(prefix='fusion-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.output = self.root / 'out'
        self.config = self.root / 'autorun.json'
        self.files = [fake.File('A', 'a'), fake.File('B', 'b'), fake.File('Sheet.pdf', 'd', extension='pdf')]
        self.data = fake.data(self.files[:2], [fake.folder('Sub', files=self.files[2:])])
        other = fake.File('C', 'c')
        hub = self.data.dataHubs.item(0)
        hub.dataProjects.items.append(NS(id='project-2', name='Two', rootFolder=fake.folder(files=[other])))
        self.files.append(other)
        self.app = NS(version='test-version', documents=fake.Documents(), data=self.data, userInterface=NS())
        adsk.core.Application = NS(get=lambda: self.app)
        sleep = patch('fusion_bulk_export.autorun.time.sleep')
        sleep.start()
        self.addCleanup(sleep.stop)

    def run_with(self, **settings):
        settings.setdefault('output', str(self.output))
        self.config.write_text(json.dumps(settings))
        result = run_autorun(self.app, self.config)
        self.assertEqual(result, json.loads((Path(settings['output']) / 'autorun-result.json').read_text(encoding='utf-8')))
        return result

    def test_export_everything_and_consume_config(self):
        result = self.run_with()
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['counts'], dict(exported=3, up_to_date=0, files=1, files_up_to_date=0, skipped=0, unsupported=0, failed=0, linked_copies=0))
        self.assertEqual(result['found'], 4)
        self.assertGreater(result['bytes'], 0)
        self.assertFalse(self.config.exists())
        self.assertTrue((self.root / 'autorun.json.last').exists())
        self.assertIn('project 2/2 design 4', (self.output / 'autorun.log').read_text(encoding='utf-8'))
        self.assertIn('Other files', (self.output / 'index.html').read_text(encoding='utf-8'))
        self.assertTrue((self.output / 'index.csv').is_file())
        self.assertIsNone(result['stopped_reason'])
        # The designs it opened are closed again: nothing open that would stop --restart-fusion.
        self.assertEqual((result['open_documents'], result['open_documents_with_work']), (0, 0))

    def test_real_results_are_readable_for_every_run_outcome(self):
        import contextlib
        import io
        from tests.test_launcher import launcher
        from fusion_bulk_export import errors, report, results

        original = core.Exporter.run
        outcomes = ['finished', 'up_to_date', 'uploading', 'canceled', 'limited', 'failed',
                    'unreadable', 'error', 'inventory', 'diagnostics', 'invalid', 'busy', *errors.NEXT_STEP]
        for outcome in outcomes:
            with self.subTest(outcome=outcome):
                self.output = self.root / outcome

                def run(exporter, *args, **kwargs):
                    counts = original(exporter, *args, **kwargs)
                    info = exporter.run_info
                    # Exercise the real serializers with every terminal run state.
                    info['discovery_errors'] = [dict(path='', error='unreadable')]
                    info['tool_libraries'] = dict(unreadable=[dict(location='', error='unreadable')])
                    if outcome == 'uploading':
                        info['unfinished_uploads'] = 1
                    if outcome == 'canceled':
                        info.update(canceled=True, cancelled=True)
                    elif outcome in errors.NEXT_STEP:
                        info.update(stopped_code=outcome, stopped_reason='Stopped for testing.')
                    elif outcome == 'failed':
                        counts['failed'] = 1
                    exporter.save()
                    summary = report.summary(counts, info, exporter.manifest, self.output)
                    self.assertTrue(results.render(summary))
                    if outcome == 'error':
                        raise RuntimeError('test failure')
                    return counts

                if outcome == 'up_to_date':
                    self.run_with()
                with patch.object(core.Exporter, 'run', run):
                    options = {'limit': 1} if outcome == 'limited' else {}
                    if outcome in ('inventory', 'diagnostics'):
                        options['mode'] = outcome
                    elif outcome == 'invalid':
                        options['mode'] = 'invalid'
                    if outcome == 'busy':
                        from fusion_bulk_export.autorun import reject_busy
                        result = reject_busy(self.app, self.config)
                        self.output = self.root / 'autorun-output'
                    else:
                        result = self.run_with(**options)
                if outcome not in ('error', 'inventory', 'diagnostics', 'invalid', 'busy'):
                    self.assertIsInstance(result['discovery_errors'], int)
                    self.assertIsInstance(result['tool_libraries']['unreadable'], int)
                    manifest = json.loads((self.output / 'manifest.json').read_text(encoding='utf-8'))
                    self.assertTrue(results.render(report.summary(result['counts'], result, manifest, self.output)))
                for command in (['status'], ['status', '--json'], ['check']):
                    stream = io.StringIO()
                    with contextlib.redirect_stdout(stream):
                        code = launcher.main(command + [str(self.output)])
                    self.assertEqual(code, int(command == ['check'] and outcome in
                                               ('inventory', 'diagnostics', 'invalid', 'busy')))
                    if '--json' in command:
                        self.assertIsInstance(json.loads(stream.getvalue()), dict)

    def test_result_pause_measurements(self):
        original = core.Exporter.run
        for measurements in ({'stall_max_seconds': 8.26, 'stalls_over_5s': 2},
                             {'stall_max_seconds': 0.0, 'stalls_over_5s': 0}, {}):
            def run(exporter, *args, **kwargs):
                counts = original(exporter, *args, **kwargs)
                exporter.run_info.pop('stall_max_seconds', None)
                exporter.run_info.pop('stalls_over_5s', None)
                exporter.run_info.update(measurements)
                return counts

            with self.subTest(measurements=measurements), patch.object(core.Exporter, 'run', run):
                result = self.run_with()
                if measurements:
                    self.assertEqual(result['stall_max_seconds'], round(measurements['stall_max_seconds'], 1))
                    self.assertEqual(result['stalls_over_5s'], measurements['stalls_over_5s'])
                else:
                    self.assertNotIn('stall_max_seconds', result)
                    self.assertNotIn('stalls_over_5s', result)

    def test_result_averages_step_totals(self):
        original = core.Exporter.run

        def run(exporter, *args, **kwargs):
            counts = original(exporter, *args, **kwargs)
            exporter.run_info.update(step_designs=3, step_seconds=dict(open=10.0, f3d=2.0, step=0.0))
            return counts

        with patch.object(core.Exporter, 'run', run):
            result = self.run_with()
        self.assertEqual(result['seconds_per_step'], dict(open=3.3, f3d=0.7, step=0.0))

    def test_result_omits_step_averages_when_all_designs_are_up_to_date(self):
        self.run_with()
        result = self.run_with()
        self.assertEqual(result['counts']['exported'], 0)
        self.assertNotIn('seconds_per_step', result)

    def test_inventory_opens_nothing(self):
        result = self.run_with(mode='inventory')
        self.assertNotIn('seconds_per_step', result)
        self.assertEqual(result['discovery_errors'], 0)
        self.assertEqual(result['counts'], dict(hubs=1, projects=2, files=4, designs=3, links_out_of_date=0,
                                                links_unreadable=0, unfinished_uploads=0, unreadable=0))
        listing = json.loads((self.output / 'inventory.json').read_text(encoding='utf-8'))
        self.assertEqual(list(listing)[0], 'schema_id')  # first, as in manifest.json
        self.assertEqual(listing['schema_id'], 'cad-export-inventory/1')
        files = listing['hubs']['hub-1']['projects']['project-1']['files']
        self.assertEqual(len(files), 3)
        self.assertEqual((files[0]['has_references'], files[0]['references_out_of_date']), (False, False))
        self.assertNotIn('has_references', files[2])  # a drawing: only designs have links listed
        self.assertTrue(all(file.calls == 0 for file in self.files))

    def test_inventory_reports_unreadable_project_and_continues(self):
        class Broken:
            id, name = 'broken', 'Synthetic'
            @property
            def rootFolder(self):
                raise RuntimeError('unavailable')
        self.data.dataHubs.item(0).dataProjects.items.insert(0, Broken())
        result = self.run_with(mode='inventory')
        self.assertEqual(result['discovery_errors'], 1)
        self.assertEqual(result['counts']['files'], 4)

    def test_inventory_lists_out_of_date_links_without_opening(self):
        linked = fake.File('Linked', 'linked', references=1)
        linked.hasOutofDateChildReferences = True
        self.data.dataHubs.item(0).dataProjects.item(1).rootFolder.dataFiles.items.append(linked)
        result = self.run_with(mode='inventory')
        self.assertEqual(result['counts']['links_out_of_date'], 1)
        files = json.loads((self.output / 'inventory.json').read_text(encoding='utf-8'))['hubs']['hub-1']['projects']['project-2']['files']
        self.assertEqual((files[1]['has_references'], files[1]['references_out_of_date']), (True, True))
        self.assertEqual(linked.calls, 0)

    def test_inventory_records_links_fusion_cannot_read(self):
        odd = fake.UnreadableLinks('Odd', 'odd')
        self.data.dataHubs.item(0).dataProjects.item(1).rootFolder.dataFiles.items.append(odd)
        result = self.run_with(mode='inventory')
        self.assertEqual((result['counts']['links_unreadable'], result['counts']['files']), (1, 5))
        files = json.loads((self.output / 'inventory.json').read_text(encoding='utf-8'))['hubs']['hub-1']['projects']['project-2']['files']
        self.assertEqual((files[1]['references_unreadable'], files[1]['references_error'], files[1]['has_references']),
                         (True, fake.RELATIONSHIPS, None))

    def test_inventory_logs_each_project_saves_as_it_goes_and_stops(self):
        result = self.run_with(mode='inventory')
        log = (self.output / 'autorun.log').read_text(encoding='utf-8')
        self.assertIn('inventory hub 1/1 project 1/2: 3 files', log)
        self.assertIn('inventory hub 1/1 project 2/2: 1 file', log)
        self.assertFalse(result.get('stopped'))
        (self.output / 'STOP').write_text('')
        self.run_with(mode='inventory')
        listing = json.loads((self.output / 'inventory.json').read_text(encoding='utf-8'))
        self.assertTrue(listing['stopped'])
        self.assertIn('inventory stopped', (self.output / 'autorun.log').read_text(encoding='utf-8'))

    def test_limit_stops_listing_early(self):
        files = self.data.dataHubs.item(0).dataProjects.item(1).rootFolder
        files.dataFiles = None  # listing the second project would be an unreadable folder
        result = self.run_with(limit=2)
        self.assertEqual(result['counts']['exported'], 2)
        self.assertEqual(result['discovery_errors'], 0)

    def test_selected_project_and_limit(self):
        result = self.run_with(projects=['project-1'], limit=1)
        self.assertEqual(result['projects_matched'], 1)
        self.assertEqual(result['counts']['exported'], 1)
        self.assertEqual(self.files[3].calls, 0)

    def test_diagnostics_lists_api_without_account_data(self):
        import adsk.fusion
        adsk.fusion.ExportManager = type('ExportManager', (), {'createFusionArchiveExportOptions': lambda self: None})
        self.app.executeTextCommand = lambda command: 'Fusion.ExportArchive  Archive things\nOther.Thing  x'
        result = self.run_with(mode='diagnostics')
        self.assertEqual(result['errors'], [])
        report = json.loads((self.output / 'diagnostics.json').read_text(encoding='utf-8'))
        self.assertIn('createFusionArchiveExportOptions', report['classes']['ExportManager'])
        self.assertEqual(report['text_commands'], ['Fusion.ExportArchive  Archive things'])
        self.assertTrue(all(file.calls == 0 for file in self.files))

    def test_diagnostics_keep_a_failing_command_message_out(self):
        # Fusion's error text can name the open design or the output folder.
        def command(_):
            raise RuntimeError('PRIVATE_DESIGN in PRIVATE_FOLDER')
        self.app.executeTextCommand = command
        self.run_with(mode='diagnostics')
        text = (self.output / 'diagnostics.json').read_text(encoding='utf-8')
        self.assertNotIn('PRIVATE', text)
        self.assertEqual(json.loads(text)['text_commands'], ['unavailable: RuntimeError'])

    def test_unknown_selections_fail_before_export_even_with_limit(self):
        cases = [
            dict(projects=['missing']),
            dict(folders={'missing': ['Sub']}),
            dict(folders={'project-1': ['Missing']}),
            dict(folders={'project-1': ['Sub/Missing']}),
            dict(folders={'project-1': [{'id': 'missing'}]}),
            dict(projects=['project-1'], folders={'project-1': ['Missing']}),
            dict(projects=['project-1'], folders={'project-1': [{'id': 'missing'}]}),
        ]
        for settings in cases:
            with self.subTest(settings=settings):
                result = self.run_with(limit=1, **settings)
                self.assertEqual(result['reason'], 'not_found')
                self.assertTrue(result['errors'])
                self.assertEqual(sum(f.calls for f in self.files), 0)

    def test_overlapping_folders_limit_resume_and_rename(self):
        root = self.data.dataHubs.item(0).dataProjects.item(0).rootFolder
        first, second = fake.File('First', 'first'), fake.File('Second', 'second')
        child = fake.folder('Child', [second], identity='child')
        parent = fake.folder('Parent', [first], [child], identity='parent')
        root.dataFolders = fake.Collection(parent)
        folders = {'project-1': ['Parent', 'Parent', 'Parent/Child', {'id': 'parent'}]}
        result = self.run_with(folders=folders, limit=1)
        self.assertEqual(result['counts']['exported'], 1)
        result = self.run_with(folders=folders, limit=1)
        self.assertEqual(result['counts']['exported'], 1)
        self.assertEqual((first.calls, second.calls), (1, 1))
        parent.name = 'Renamed'
        result = self.run_with(folders={'project-1': ['Parent']})
        self.assertEqual(result['reason'], 'not_found')
        result = self.run_with(folders={'project-1': [{'id': 'parent'}]})
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['counts']['up_to_date'], 2)
        self.assertEqual((first.calls, second.calls), (1, 1))

    def test_case_colon_and_slash_folder_selections(self):
        root = self.data.dataHubs.item(0).dataProjects.item(0).rootFolder
        files = [fake.File('Part', 'edge-' + str(i)) for i in range(4)]
        root.dataFolders = fake.Collection(*[
            fake.folder(name, [file], identity='folder-' + str(i))
            for i, (name, file) in enumerate(zip(['Case', 'case', 'A:B', 'A/B'], files))
        ])
        result = self.run_with(folders={'project-1': ['Case', 'A:B', {'id': 'folder-3'}]})
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['counts']['exported'], 3)
        self.assertEqual([f.calls for f in files], [1, 0, 1, 1])
        result = self.run_with(folders={'project-1': ['case']})
        self.assertEqual(result['counts']['exported'], 1)
        self.assertEqual([f.calls for f in files], [1, 1, 1, 1])

    def test_named_selection_validation_lists_each_parent_once(self):
        from fusion_bulk_export.autorun import check_settings, validate_folder_names
        selection = check_settings({'folders': {'project-1': ['Sub', 'Sub', 'Sub/Missing']}})[1]
        with patch('fusion_bulk_export.autorun.collection', wraps=core.collection) as listing:
            with self.assertRaises(ValueError):
                validate_folder_names(self.data, selection)
        # Hubs, projects, the root's children, and Sub's children; no file listings.
        self.assertEqual(listing.call_count, 4)

    def test_folder_selection(self):
        result = self.run_with(folders={'project-1': ['Sub']})
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['selection'], '0 whole projects, 1 folder')
        self.assertEqual(result['counts'], dict(exported=0, up_to_date=0, files=1, files_up_to_date=0, skipped=0, unsupported=0, failed=0, linked_copies=0))  # Sub holds only an uploaded PDF
        self.assertEqual(self.files[0].calls + self.files[1].calls + self.files[3].calls, 0)

    def test_folder_selection_by_id_even_with_a_slash_in_its_name(self):
        project = self.data.dataHubs.item(0).dataProjects.item(0)
        odd = fake.folder('A/B', files=[fake.File('Odd', 'odd')], identity='folder-odd')
        project.rootFolder.dataFolders.item(0).dataFolders = fake.Collection(odd)
        result = self.run_with(folders={'project-1': [{'id': 'folder-odd'}]})
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['selection'], '0 whole projects, 1 folder')
        self.assertEqual(result['counts']['exported'], 1)
        self.assertEqual(sum(f.calls for f in self.files), 0)
        listing = self.run_with(mode='inventory', output=str(self.root / 'inv'))
        files = json.loads((self.root / 'inv' / 'inventory.json').read_text(encoding='utf-8'))['hubs']['hub-1']['projects']['project-1']['files']
        odd_entry = next(f for f in files if f['id'] == 'odd')
        self.assertEqual((odd_entry['path'], odd_entry['folder_ids']), (['Sub', 'A/B'], [None, 'folder-odd']))
        self.assertEqual(listing['errors'], [])

    def test_folder_id_is_found_breadth_first_letting_fusion_work(self):
        from fusion_bulk_export import autorun
        import adsk

        class Unlisted:
            @property
            def count(self):
                raise AssertionError('a folder deeper than the one wanted was listed')
        deep = fake.folder('Deep', identity='deep')
        deep.dataFolders = Unlisted()
        wanted = fake.folder('Wanted', identity='wanted')
        wanted.dataFolders = Unlisted()  # the wanted folder's own subfolders are not listed either
        root = fake.folder('Root', folders=[fake.folder('A', folders=[deep], identity='a'), wanted])
        events, counts = [], []
        with patch.object(adsk, 'doEvents', lambda: events.append(1)):
            path = autorun.find_folder(root, 'wanted', listed=counts.append)
        self.assertEqual(path, [dict(id='wanted', name='Wanted')])
        self.assertEqual((len(events), counts), (1, [1]))  # only the root was listed

    def test_folder_by_id_is_exact_beside_a_same_named_sibling(self):
        project = self.data.dataHubs.item(0).dataProjects.item(0)
        twins = [fake.folder('Twin', files=[fake.File('One', 'one')], identity='twin-1'),
                 fake.folder('Twin', files=[fake.File('Two', 'two')], identity='twin-2')]
        project.rootFolder.dataFolders.item(0).dataFolders = fake.Collection(*twins)
        result = self.run_with(folders={'project-1': [{'id': 'twin-2'}]})
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['counts']['exported'], 1)
        manifest = json.loads((self.output / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual([e['id'] for e in manifest['entries']], ['two'])

    def test_job_can_leave_drawings_out(self):
        drawing = fake.File('Drawing', 'drawing', extension='f2d')
        self.data.dataHubs.item(0).dataProjects.item(1).rootFolder.dataFiles.items.append(drawing)
        result = self.run_with(drawings=False)
        self.assertEqual(result['errors'], [])
        self.assertEqual(drawing.calls, 0)
        manifest = json.loads((self.output / 'manifest.json').read_text(encoding='utf-8'))
        entry = next(e for e in manifest['entries'] if e['id'] == 'drawing')
        self.assertEqual((entry['kind'], entry['status']), ('drawing', 'skipped'))

    def test_drawings_are_off_unless_the_job_turns_them_on(self):
        drawing = fake.File('Drawing', 'drawing', extension='f2d')
        self.data.dataHubs.item(0).dataProjects.item(1).rootFolder.dataFiles.items.append(drawing)
        result = self.run_with()
        self.assertEqual(result['errors'], [])
        self.assertEqual(drawing.calls, 0)
        manifest = json.loads((self.output / 'manifest.json').read_text(encoding='utf-8'))
        entry = next(e for e in manifest['entries'] if e['id'] == 'drawing')
        self.assertEqual((entry['status'], entry['error']), ('skipped', 'Drawing export is switched off'))
        self.assertEqual(result['counts']['failed'], 0)

    def test_job_can_turn_drawings_on(self):
        from fusion_bulk_export import autorun
        self.assertIs(autorun.check_settings({})[1].drawing_options[0], False)
        self.assertIs(autorun.check_settings(dict(drawings=True))[1].drawing_options[0], True)
        with self.assertRaises(ValueError):
            autorun.check_settings(dict(drawings='yes'))
        from fusion_bulk_export import fusion
        drawing = fake.File('Drawing', 'drawing', extension='f2d')
        self.data.dataHubs.item(0).dataProjects.item(1).rootFolder.dataFiles.items.append(drawing)
        with patch.object(fusion, 'DRAWING_SETTLE_SECONDS', 0), patch.object(fusion.time, 'sleep', lambda _: None), \
                patch.object(fusion.adsk, 'doEvents', fake.do_events):
            result = self.run_with(drawings=True)
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['counts']['drawings'], 1)


    def test_linked_copies_are_off_by_default_and_a_job_can_switch_the_experiment_on(self):
        assembly = fake.linked_assembly(fake.File('Assembly', 'assembly', references=1), parts=1)
        self.data.dataHubs.item(0).dataProjects.item(0).rootFolder.dataFiles.items.append(assembly)
        fake.BREAK_LINK_CALLS[0] = 0
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(core.LINKED_COPIES_ENV, None)
            # A job from a test build's launcher may still say "linked_copies": accepted, ignored.
            result = self.run_with(linked_copies=True)
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['counts']['linked_copies'], 0)
        self.assertNotIn('experiment_linked_copies', result)
        self.assertEqual(fake.BREAK_LINK_CALLS[0], 0)
        self.assertFalse(assembly.documents[0].isModified)
        result = self.run_with(experiment_linked_copies='sometimes')
        self.assertIn('experiment_linked_copies must be one of', result['errors'][0]['error'])
        self.output = self.root / 'out2'
        result = self.run_with(experiment_linked_copies='compute')
        self.assertEqual((result['counts']['linked_copies'], result['experiment_linked_copies']), (1, 'compute'))
        self.assertGreater(fake.BREAK_LINK_CALLS[0], 0)

    def test_the_experiment_can_also_be_switched_on_in_fusions_environment(self):
        assembly = fake.linked_assembly(fake.File('Assembly', 'assembly', references=1), parts=1)
        self.data.dataHubs.item(0).dataProjects.item(0).rootFolder.dataFiles.items.append(assembly)
        with patch.dict(os.environ, {core.LINKED_COPIES_ENV: '1'}):
            result = self.run_with()
        self.assertEqual((result['counts']['linked_copies'], result['experiment_linked_copies']), (1, 'both'))

    def test_a_job_without_step(self):
        result = self.run_with(step=False)
        self.assertEqual(result['errors'], [])
        self.assertIs(result['step'], False)
        self.assertGreater(result['counts']['exported'], 0)
        self.assertFalse(list(self.output.rglob('*.step')))
        manifest = json.loads((self.output / 'manifest.json').read_text(encoding='utf-8'))
        self.assertTrue(all(e['step'] == 'off' for e in manifest['entries'] if e.get('kind') != 'file'))
        result = self.run_with(step='no')
        self.assertIn('step must be true or false', result['errors'][0]['error'])
        result = self.run_with()  # the default adds every STEP
        self.assertIs(result['step'], True)
        self.assertTrue(list(self.output.rglob('*.step')))

    def test_a_job_exports_earlier_versions_from_the_account(self):
        fake.earlier(self.files[0])
        fake.earlier(self.files[1])
        self.files[1].versions_error = 'Synthetic listing failure'
        result = self.run_with(cloud_versions=1)
        self.assertEqual((result['errors'], result['cloud_versions'], result['versions_unlisted']), ([], 1, 1))
        self.assertEqual((result['counts']['exported'], result['counts']['versions']), (3, 1))
        self.assertEqual(sorted(p.name for p in (self.output / 'Older versions').rglob('*.*')), ['A v2.f3d', 'A v2.step'])
        self.files[1].versions_error = None
        fake.earlier(self.files[3])
        result = self.run_with(cloud_versions='all')
        self.assertEqual((result['cloud_versions'], result['counts']['versions']), ('all', 5))
        self.assertNotIn('versions_unlisted', result)
        result = self.run_with()
        self.assertNotIn('cloud_versions', result)
        self.assertNotIn('versions', result['counts'])

    def test_a_jobs_choice_for_older_versions(self):
        older = self.output / 'Older versions'
        outside = lambda pattern: sorted(p.name for p in self.output.rglob(pattern) if older not in p.parents)
        result = self.run_with()
        self.files[0].versionNumber = 4
        result = self.run_with()  # the default: A v3 moves to the Older versions folder
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['older_versions'], 'move')
        self.assertEqual(result['moved'], dict(versions=1, files=3, kept=0, errors=0))
        self.assertNotIn('removed', result)
        self.assertEqual(outside('A v*'), ['A v4.f3d', 'A v4.png', 'A v4.step'])
        self.assertEqual(sorted(p.name for p in older.rglob('A v*')), ['A v3.f3d', 'A v3.png', 'A v3.step'])
        self.files[1].versionNumber = 4
        result = self.run_with(older_versions='keep')  # B v3 stays beside B v4
        self.assertNotIn('moved', result)
        self.assertEqual(len(outside('B v*.f3d')), 2)
        self.files[0].versionNumber = 5
        result = self.run_with(older_versions='delete')
        self.assertEqual(result['removed']['versions'], 2)  # A v4, and B v3 kept by the run before
        self.assertEqual(outside('B v*.f3d'), ['B v4.f3d'])
        self.assertEqual(outside('A v*.f3d'), ['A v5.f3d'])
        self.assertFalse(list(older.rglob('B v*')))
        self.assertEqual(len(list(older.rglob('A v3.*'))), 3)  # what was moved is never deleted
        result = self.run_with(older_versions=True)
        self.assertIn('older_versions must be one of: move, keep, or delete', result['errors'][0]['error'])

    def test_designs_only(self):
        result = self.run_with(designs_only=True)
        self.assertEqual(result['counts'], dict(exported=3, up_to_date=0, files=0, files_up_to_date=0, skipped=1, unsupported=0, failed=0, linked_copies=0))
        self.assertFalse(result['other_files'])
        self.assertEqual(self.files[2].downloads, [])
        result = self.run_with(designs_only='yes')
        self.assertIn('designs_only must be true or false', result['errors'][0]['error'])
        result = self.run_with()
        self.assertEqual(result['counts']['files'], 1)
        self.assertTrue(result['other_files'])

    def test_unknown_folder_id_is_an_error(self):
        result = self.run_with(folders={'project-1': [{'id': 'nope'}]})
        self.assertIn('Folder id nope was not found', result['errors'][0]['error'])
        result = self.run_with(folders={'project-1': [{'name': 'x'}]})
        self.assertIn('folders must map', result['errors'][0]['error'])

    def test_bad_folders_setting_is_reported(self):
        result = self.run_with(folders={'project-1': []})
        self.assertIn('folders must map', result['errors'][0]['error'])

    def test_unknown_project_is_an_error(self):
        result = self.run_with(projects=['missing'])
        self.assertIn('requested projects', result['errors'][0]['error'])

    def test_stop_file_pauses_and_rerun_resumes(self):
        self.output.mkdir()
        (self.output / 'STOP').write_text('')
        result = self.run_with()
        self.assertEqual((result['canceled'], result['cancelled']), (True, True))
        self.assertEqual(result['counts']['exported'], 0)
        (self.output / 'STOP').unlink()
        self.assertEqual(self.run_with()['counts']['exported'], 3)
        self.assertEqual(self.run_with()['counts'], dict(exported=0, up_to_date=3, files=0, files_up_to_date=1, skipped=0, unsupported=0, failed=0, linked_copies=0))

    def stop_request(self, output=None, times=1):
        import contextlib
        import io
        from tests.test_launcher import launcher
        for _ in range(times):
            text = io.StringIO()
            with contextlib.redirect_stdout(text):
                self.assertEqual(launcher.main(['stop', str(output or self.output)]), 0)
            self.assertEqual(text.getvalue(),
                             'STOP set; the export pauses between export steps. Run export again to resume.\n')

    def resume_and_check(self):
        import contextlib
        import io
        from tests.test_launcher import launcher
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(launcher.check(self.output, False, False), 0)
        # Use the real launcher job preparation: it clears STOP only for a new run.
        with patch.object(launcher, 'update_addin'), patch.object(launcher, 'exporting', return_value=False):
            launcher.install(self.root, self.output, 'export')
        result = run_autorun(self.app, self.config)
        self.assertFalse(result['canceled'])
        self.assertEqual(result['counts']['failed'], 0)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(launcher.check(self.output, False, False), 0)
        manifest = json.loads((self.output / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(len(manifest['entries']), 4)
        paths = [file['path'] for entry in manifest['entries'] for file in entry.get('files', [])]
        self.assertEqual(len(paths), len(set(paths)))
        again = self.run_with()
        self.assertEqual(again['counts']['exported'], 0)
        self.assertEqual(again['counts']['up_to_date'], 3)
        self.assertEqual(again['counts']['files_up_to_date'], 1)
        return result

    def test_stop_before_job_starts_and_resume(self):
        self.stop_request()
        result = self.run_with()
        self.assertTrue(result['canceled'])
        self.assertEqual(result['counts']['exported'], 0)
        self.resume_and_check()

    def test_stop_twice_while_idle_and_resume(self):
        self.stop_request(times=2)
        self.assertTrue(self.run_with()['canceled'])
        self.resume_and_check()

    def test_stop_during_first_design_and_resume(self):
        execute = fake.Manager.execute
        called = []

        def stop_after_step(manager, path):
            result = execute(manager, path)
            if not called:
                called.append(True)
                self.stop_request()
            return result

        with patch.object(fake.Manager, 'execute', stop_after_step):
            result = self.run_with()
        self.assertTrue(called)
        self.assertTrue(result['canceled'])
        self.assertEqual(result['counts']['failed'], 0)
        self.resume_and_check()

    def test_stop_during_manifest_save_and_resume(self):
        write = core.atomic_write
        called = []

        def stop_while_saving(path, value):
            if Path(path).name == 'manifest.json' and value.get('entries') and not called:
                called.append(True)
                self.stop_request()
            return write(path, value)

        with patch.object(core, 'atomic_write', stop_while_saving), patch.object(core, 'SAVE_EVERY_ITEMS', 1):
            result = self.run_with()
        self.assertTrue(called)
        self.assertTrue(result['canceled'])
        self.resume_and_check()

    def test_stop_when_export_finished_and_resume(self):
        self.assertEqual(self.run_with()['counts']['exported'], 3)
        self.stop_request()
        self.assertEqual(self.resume_and_check()['counts']['exported'], 0)

    def test_stop_other_output_does_not_pause_this_run(self):
        self.stop_request(self.root / 'other')
        result = self.run_with()
        self.assertFalse(result['canceled'])
        self.assertEqual(result['counts']['exported'], 3)
        self.resume_and_check()

    def test_unreadable_project_is_recorded_and_others_continue(self):
        class Failing:
            id, name = 'project-3', 'Broken'

            @property
            def rootFolder(self):
                raise RuntimeError('No access')
        self.data.dataHubs.item(0).dataProjects.items.append(Failing())
        result = self.run_with()
        self.assertEqual(result['counts']['exported'], 3)
        self.assertEqual(result['discovery_errors'], 1)
        self.assertIn('No access', (self.output / 'export.log').read_text(encoding='utf-8'))

    def test_no_hubs_times_out(self):
        self.data.dataHubs.items.clear()
        with patch('fusion_bulk_export.autorun.time.monotonic', side_effect=range(0, 100000, 1000)):
            result = self.run_with()
        self.assertIn('signed in', result['errors'][0]['error'])

    def test_bad_config_reports_beside_add_in(self):
        self.config.write_text('{bad')
        result = run_autorun(self.app, self.config)
        self.assertIn('JSONDecodeError', result['errors'][0]['traceback'])
        self.assertTrue((self.root / 'autorun-output' / 'autorun-result.json').exists())

    def test_an_output_folder_fusion_cannot_reach_is_answered_beside_the_add_in(self):
        # As a drive letter the launcher sees but Fusion does not: the folder cannot be made.
        blocker = self.root / 'not-a-drive'
        blocker.write_text('a file, so nothing can be created below it')
        self.config.write_text(json.dumps(dict(output=str(blocker / 'out'))))
        result = run_autorun(self.app, self.config)
        self.assertFalse(self.config.exists())  # consumed...
        answer = self.root / 'autorun-output' / 'autorun-result.json'
        self.assertEqual(json.loads(answer.read_text(encoding='utf-8')), result)  # ...and answered
        self.assertEqual(len(result['errors']), 1)
        self.assertEqual(result['errors'][0]['stage'], 'autorun')
        self.assertIn('Fusion cannot use the output folder ' + str(blocker / 'out'), result['errors'][0]['error'])
        self.assertNotIn('\n', result['errors'][0]['error'])
        self.assertIsNotNone(result['finished'])

    def test_a_result_that_cannot_be_written_in_the_output_folder_goes_beside_the_add_in(self):
        from fusion_bulk_export import autorun
        write = autorun.atomic_write

        def failing(path, value):
            if Path(path).parent == self.output and Path(path).name == 'autorun-result.json':
                raise OSError(5, 'Input/output error')
            return write(path, value)
        self.config.write_text(json.dumps(dict(output=str(self.output))))
        with patch.object(autorun, 'atomic_write', failing):
            result = run_autorun(self.app, self.config)
        answer = json.loads((self.root / 'autorun-output' / 'autorun-result.json').read_text(encoding='utf-8'))
        self.assertEqual(answer['counts'], result['counts'])
        self.assertIn('could not be written', answer['errors'][-1]['error'])

    def start_add_in(self):
        events = {}
        self.fired = []
        self.app.registerCustomEvent = lambda name: events.setdefault(name, NS(handlers=[], add=lambda h: events[name].handlers.append(h)))
        self.app.unregisterCustomEvent = lambda name: events.pop(name)
        self.app.fireCustomEvent = lambda name, info: self.fired.append(name)
        self.buttons, self.dialogs = [], []
        definition = NS(commandCreated=NS(add=lambda handler: None), deleteMe=lambda: None)

        def add_button(*args):
            self.buttons.append(args[0])
            return definition
        self.app.userInterface = NS(
            commandDefinitions=NS(addButtonDefinition=add_button),
            allToolbarPanels=NS(itemById=lambda name: NS(controls=NS(addCommand=lambda d: NS(deleteMe=lambda: None)))),
            messageBox=lambda *args: self.dialogs.append(args))
        module = importlib.import_module('FusionBulkExport')
        here = patch.object(module, '_HERE', self.root)
        here.start()
        self.addCleanup(here.stop)
        idle = patch.object(module.Watcher, 'start', lambda watcher: None)  # polled by hand below
        idle.start()
        self.addCleanup(idle.stop)
        module.run(None)
        self.addCleanup(module.stop, None)
        return module, events

    def test_startup_runs_pending_job_then_watches_for_more(self):
        self.config.write_text(json.dumps(dict(output=str(self.output))))
        module, events = self.start_add_in()
        self.assertEqual(json.loads((self.output / 'autorun-result.json').read_text(encoding='utf-8'))['counts']['exported'], 3)
        self.assertEqual(len(events['FusionBulkExportAutorun'].handlers), 1)
        # A later job in the same Fusion session: the poll fires the event, the handler runs it.
        module._watcher.poll()
        self.assertEqual(self.fired, [])
        self.assertTrue((self.root / 'autorun.alive').is_file())
        second = self.root / 'second'
        self.config.write_text(json.dumps(dict(output=str(second), mode='inventory')))
        module._watcher.poll()
        self.assertEqual(self.fired, ['FusionBulkExportAutorun'])
        events['FusionBulkExportAutorun'].handlers[0].notify(None)
        self.assertEqual(json.loads((second / 'autorun-result.json').read_text(encoding='utf-8'))['mode'], 'inventory')
        self.assertFalse(self.config.exists())

    def test_a_job_the_package_cannot_run_is_still_consumed_and_answered(self):
        module, events = self.start_add_in()
        self.config.write_text(json.dumps(dict(output=str(self.output))))
        with patch('fusion_bulk_export.autorun.run_autorun', side_effect=RuntimeError('broken install')):
            events['FusionBulkExportAutorun'].handlers[0].notify(None)
        self.assertFalse(self.config.exists())
        answer = json.loads((self.root / 'autorun-output' / 'autorun-result.json').read_text(encoding='utf-8'))
        self.assertEqual(answer['errors'][0]['error'], 'The add-in could not run the job: RuntimeError: broken install')
        self.assertIsNone(module._busy['by'])

    def test_button_and_watching_together(self):
        # A pending job no longer hides the button: one mode, both at once.
        self.config.write_text(json.dumps(dict(output=str(self.output))))
        module, events = self.start_add_in()
        self.assertEqual(self.buttons, ['FusionBulkExport', 'FusionBulkExportResults'])  # results: no toolbar
        self.assertIn('FusionBulkExportAutorun', events)
        self.assertIsNotNone(module._watcher)
        self.assertEqual(self.dialogs, [])
        module.stop(None)
        self.assertNotIn('FusionBulkExportAutorun', events)

    def test_no_job_still_watches_and_shows_button(self):
        (self.root / 'autorun.watch').write_text('')  # left over from an earlier version: ignored
        _module, events = self.start_add_in()
        self.assertEqual(self.buttons, ['FusionBulkExport', 'FusionBulkExportResults'])  # results: no toolbar
        self.assertIn('FusionBulkExportAutorun', events)

    def test_job_during_button_export_is_refused_as_busy(self):
        module, events = self.start_add_in()
        module._busy['by'] = 'button'
        self.addCleanup(module._busy.update, by=None)
        self.config.write_text(json.dumps(dict(output=str(self.output))))
        module._watcher.poll()
        self.assertEqual(self.fired, ['FusionBulkExportAutorun'])
        self.output.mkdir(parents=True, exist_ok=True)
        before = sorted(p.name for p in self.output.iterdir())
        events['FusionBulkExportAutorun'].handlers[0].notify(None)
        # Answered beside the job file, never in its output folder (it may be the running export's).
        result = json.loads((self.root / 'autorun-output' / 'autorun-result.json').read_text(encoding='utf-8'))
        self.assertTrue(result['busy'])
        self.assertIn('toolbar button', result['errors'][0]['error'])
        self.assertEqual(sorted(p.name for p in self.output.iterdir()), before)
        self.assertFalse(self.config.exists())
        self.assertTrue(all(file.calls == 0 for file in self.files))
        self.assertIn('autorun busy', (self.root / 'autorun-output' / 'autorun.log').read_text(encoding='utf-8'))

    def test_package_is_never_reloaded_during_an_export(self):
        import adsk
        import sys
        module, events = self.start_add_in()
        synthetic = patch.object(adsk, '_synthetic', False)  # as in real Fusion: forgetting is on
        synthetic.start()
        self.addCleanup(synthetic.stop)
        modules = patch.dict(sys.modules)  # whatever is forgotten here comes back afterward
        modules.start()
        self.addCleanup(modules.stop)
        errors = sys.modules['fusion_bulk_export.errors']
        self.addCleanup(module._busy.update, by=None)
        for busy in ('button', 'job'):
            module._busy['by'] = busy
            module.forget_package()
            self.assertIs(sys.modules.get('fusion_bulk_export.errors'), errors)
        module._busy['by'] = None
        module.forget_package()
        self.assertNotIn('fusion_bulk_export.errors', sys.modules)

    def test_busy_job_with_unreadable_config_answers_beside_add_in(self):
        module, events = self.start_add_in()
        module._busy['by'] = 'button'
        self.addCleanup(module._busy.update, by=None)
        self.config.write_text('{bad')
        events['FusionBulkExportAutorun'].handlers[0].notify(None)
        result = json.loads((self.root / 'autorun-output' / 'autorun-result.json').read_text(encoding='utf-8'))
        self.assertTrue(result['busy'])

    def test_button_export_during_job_is_refused(self):
        module, events = self.start_add_in()
        module._busy['by'] = 'job'
        self.addCleanup(module._busy.update, by=None)
        picker = patch.object(module, '_picker', NS(selection=lambda: 'everything', output=str(self.output),
                                                    remember=lambda: None))
        picker.start()
        self.addCleanup(picker.stop)
        code = patch.dict(module._code, export=lambda *args: self.fail('must not start'))
        code.start()
        self.addCleanup(code.stop)
        module.Execute().notify(None)
        self.assertIn('command line is running', self.dialogs[0][0])
        self.assertEqual(module._busy['by'], 'job')

    def test_startup_failure_with_pending_job_goes_to_file_not_dialog(self):
        self.config.write_text(json.dumps(dict(output=str(self.output))))
        module = importlib.import_module('FusionBulkExport')
        here = patch.object(module, '_HERE', self.root)
        here.start()
        self.addCleanup(here.stop)
        self.dialogs = []
        self.app.userInterface = NS(messageBox=lambda *args: self.dialogs.append(args))  # no toolbar: fails
        self.app.registerCustomEvent = lambda name: (_ for _ in ()).throw(RuntimeError('no events'))
        with self.assertRaises(RuntimeError):
            module.run(None)
        self.addCleanup(module.stop, None)
        self.assertIn('no events', (self.root / 'startup-error.txt').read_text(encoding='utf-8'))
        self.assertEqual(self.dialogs, [])


if __name__ == '__main__':
    unittest.main()


class TerminalResultTests(unittest.TestCase):
    def setUp(self):
        from tests.test_launcher import launcher
        self.launcher = launcher
        self.temp = tempfile.TemporaryDirectory(prefix='fusion-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_wait_retries_incomplete_and_unreadable_results(self):
        import contextlib
        import io
        for initial in (b'{', b'[]', b'\xff'):
            with self.subTest(initial=initial):
                result = self.root / 'autorun-result.json'
                result.write_bytes(initial)
                def complete(_):
                    result.write_text(json.dumps(dict(mode='export', counts={})), encoding='utf-8')
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(self.launcher.wait(self.root, self.root, 60, sleep=complete, clock=lambda: 0), 0)

    def test_stop_message_says_between_export_steps(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(self.launcher.main(['stop', str(self.root)]), 0)
        self.assertTrue((self.root / 'STOP').is_file())
        self.assertEqual(out.getvalue(),
                         'STOP set; the export pauses between export steps. Run export again to resume.\n')

    def test_non_memory_stops_return_failure(self):
        import contextlib
        import io
        for code in ('failing', 'disk_full', 'output_missing', 'output_unwritable'):
            with self.subTest(code=code):
                (self.root / 'autorun-result.json').write_text(json.dumps(
                    dict(mode='export', counts={}, stopped_code=code)))
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(self.launcher.wait(self.root, self.root, 60), 1)


class StatusDrawingCountsTests(unittest.TestCase):
    def test_status_counts_drawings_and_format_problems_without_names(self):
        from tests.test_launcher import launcher
        with tempfile.TemporaryDirectory(prefix='fusion-') as name:
            root = Path(name)
            def item(title, kind, status, **more):
                return dict(hub='SecretHub', project='SecretProj', path=[], name=title, kind=kind, status=status,
                            files=[], **more)
            manifest = dict(entries=[
                item('SecretDrawingA', 'drawing', 'done'),
                item('SecretDrawingB', 'drawing', 'crashed', error='Fusion closed while exporting this drawing'),
                item('SecretDrawingC', 'drawing', 'skipped', error='Drawing export is switched off'),
                item('SecretDesignA', 'design', 'done', format_errors={'iges': 'refused'}),
                item('SecretDesignB', 'design', 'done', unavailable_formats=['usd']),
                item('SecretDesignC', 'design', 'done'),
            ], runs=[dict(counts=dict(exported=3, up_to_date=0, files=0, skipped=1, failed=0,
                                      drawings=1, drawings_up_to_date=2))])
            (root / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            lines = launcher.summary(root)
            self.assertIn('Drawings this run: 1 exported, 2 up to date', lines)
            self.assertIn('Format problems: 2 designs with a format that was not saved (see the report)', lines)
            self.assertFalse([line for line in lines if 'Secret' in line])


class StatusJsonTests(unittest.TestCase):
    def test_run_flags_are_numeric(self):
        import contextlib
        import io
        from tests.test_launcher import launcher
        with tempfile.TemporaryDirectory(prefix='fusion-') as name:
            root = Path(name)
            (root / 'autorun-result.json').write_text(json.dumps(
                dict(counts={}, step=False, archive=True)), encoding='utf-8')
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(launcher.main(['status', str(root), '--json']), 0)
            facts = json.loads(out.getvalue())
            self.assertIs(type(facts['step']), int)
            self.assertIs(type(facts['archive']), int)
            self.assertEqual((facts['step'], facts['archive']), (0, 1))

    def test_json_matches_text_without_names(self):
        import contextlib
        import io
        from tests.test_launcher import launcher
        with tempfile.TemporaryDirectory(prefix='fusion-') as name:
            root = Path(name)
            run = dict(counts=dict(exported=2), stopped_code='memory',
                       step_designs=2, step_seconds=dict(open=4, step=6),
                       stall_max_seconds=8.5, stalls_over_5s=2)
            entries = [dict(name='Secret', kind='design', status='done', files=[],
                            slow_seconds=70, references_out_of_date=True)]
            (root / 'manifest.json').write_text(json.dumps(dict(entries=entries, runs=[run])), encoding='utf-8')
            text = '\n'.join(launcher.summary(root))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(launcher.main(['status', str(root), '--json']), 0)
            facts = json.loads(out.getvalue())
            self.assertNotIn('Secret', out.getvalue())
            self.assertNotIn(str(root), out.getvalue())
            self.assertEqual(facts['counts'], run['counts'])
            self.assertIn('2 designs exported now', text)
            self.assertEqual(facts['stop_reason']['memory'], 1)
            self.assertIn('Stopped by itself (memory)', text)
            self.assertEqual(facts['slow'], 1)
            self.assertIn('Slow: 1 item', text)
            self.assertEqual(facts['links_out_of_date'], 1)
            self.assertIn('1 design with out-of-date links', text)
            self.assertEqual(facts['pauses']['stall_max_seconds'], 8.5)
            self.assertIn('Fusion paused at most 8.5 s; 2 times', text)
            self.assertEqual(facts['timing']['total_seconds'], 5)
            self.assertIn('): 5.0 s:', text)

    def test_empty_folder(self):
        from tests.test_launcher import launcher
        with tempfile.TemporaryDirectory(prefix='fusion-') as name:
            facts = {}
            launcher.summary(Path(name), facts)
            self.assertEqual(facts, dict(stop_requested=0, report_available=0))
