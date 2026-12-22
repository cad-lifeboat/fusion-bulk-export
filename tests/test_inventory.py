"""Inventory traversal regressions, using synthetic account data only."""
import json
import os
import time
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from tests import fake_adsk as fake

fake.install()
from fusion_bulk_export.autorun import inventory


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.log = NS(write=lambda line: self.lines.append(line))
        self.lines = []

    def test_progress_within_one_project(self):
        ticks = iter(range(10000))
        with patch('fusion_bulk_export.autorun.time.monotonic', side_effect=lambda: next(ticks)):
            result = inventory(fake.data([fake.File(identity=str(n)) for n in range(20)]), self.log)
        self.assertGreater(len(self.lines), 4)
        self.assertEqual(result['counts']['files'], 20)
        self.assertTrue(all(line.startswith('inventory') for line in self.lines))
        from fusion_bulk_export.autorun import Log
        with tempfile.TemporaryDirectory() as directory:
            disk_log = Log(Path(directory))
            for line in self.lines:
                disk_log.write(line)
            lines = (Path(directory) / 'autorun.log').read_text().splitlines()
            self.assertEqual(len(lines), len(self.lines))

    @unittest.skipUnless(os.environ.get('INVENTORY_BENCHMARK'), 'explicit million-file benchmark')
    def test_million_file_inventory(self):
        # Reuse synthetic folder contents; the inventory must still produce one million entries.
        folders = [fake.folder(identity=str(n), files=[
            fake.File(identity=str(i), extension='pdf' if i % 2 else 'f3d')
            for i in range(100)]) for n in range(50)]
        projects = [NS(id=str(n), name='Synthetic', rootFolder=fake.folder(folders=folders))
                    for n in range(200)]
        class Broken:
            id, name = 'broken', 'Synthetic'
            @property
            def rootFolder(self):
                raise RuntimeError('unavailable')
        projects.insert(0, Broken())
        data = NS(dataHubs=fake.Collection(NS(id='hub', name='Synthetic',
                                            dataProjects=fake.Collection(*projects))))
        started = time.monotonic()
        with tempfile.TemporaryDirectory() as directory:
            result = inventory(data, self.log, output=Path(directory))
            saved = json.loads((Path(directory) / 'inventory.json').read_text(encoding='utf-8'))
        elapsed = time.monotonic() - started
        self.assertEqual(saved, result)
        self.assertEqual(result['counts']['files'], 1000000)
        self.assertEqual(result['counts']['designs'], 500000)
        self.assertEqual(result['counts']['unreadable'], 1)
        self.assertIn('1000000 files', self.lines[-1])
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        print('Inventory benchmark: %.2f seconds, %.1f MiB peak RSS' % (elapsed, peak))
        self.assertLess(elapsed, 1200)
        self.assertLess(peak, 2048)

    def test_documented_fields_match_representative_inventory(self):
        assembly = fake.File(identity='assembly', references=True)
        assembly.hasOutofDateChildReferences = True
        broken = fake.folder('Unavailable')
        broken.dataFiles = None
        data = fake.data(
            [assembly, fake.UnreadableLinks(identity='unknown')],
            [fake.folder('Outer', identity='outer', folders=[
                fake.folder('Inner', files=[
                    fake.File(identity='drawing', extension='f2d'),
                    fake.File(identity='upload', extension='pdf'),
                    fake.File(identity='C:/Users/someone/_Part.f3d')])]), broken])
        data.dataHubs.items.extend([
            NS(id='empty', name='Empty', dataProjects=fake.Collection()),
            NS(id='lost', name='Unavailable', dataProjects=None)])
        # Stop inside the final project's files, after the other hubs were visited.
        last = fake.data([fake.File(identity='last-%d' % n) for n in range(20)])
        last_hub = last.dataHubs.item(0)
        last_hub.id = 'last'
        data.dataHubs.items.append(last_hub)
        events = []

        def cancel():
            if any('inventory hub 1/' in line for line in self.lines):
                events.append(True)
            return len(events) >= 4

        result = inventory(data, self.log, stop=cancel)
        # Validate the JSON representation, not helper list subclasses.
        result = json.loads(json.dumps(result))
        self.assertTrue(result['stopped'])
        self.assertEqual(result['counts']['hubs'], 4)
        self.assertEqual(result['counts']['unreadable'], 2)
        files = [f for h in result['hubs'].values()
                 for p in h['projects'].values() for f in p['files']]
        self.assertEqual({f['extension'] for f in files}, {'f3d', 'f2d', 'pdf'})
        nested = next(f for f in files if f['id'] == 'upload')
        self.assertEqual(nested['path'], ['Outer', 'Inner'])
        self.assertEqual(nested['folder_ids'], ['outer', None])
        self.assertLess(len(result['hubs']['last']['projects']['project-1']['files']), 20)

        document = (Path(__file__).resolve().parents[1] /
                    'docs' / 'inventory-schema.md').read_text(encoding='utf-8')
        tables = {}
        section = None
        for line in document.splitlines():
            if line.startswith('## '):
                section = line[3:]
            if line.startswith('| `'):
                cells = [cell.strip() for cell in line.split('|')[1:-1]]
                tables.setdefault(section, {})[cells[0].strip('`')] = cells[1]

        groups = {
            'Top level': [result],
            'hubs': list(result['hubs'].values()),
            'projects': [p for h in result['hubs'].values() for p in h['projects'].values()],
            'files': files,
            'unreadable': result['unreadable'],
            'counts': [result['counts']],
        }
        types = {'string': lambda v: isinstance(v, str),
                 'string or null': lambda v: v is None or isinstance(v, str),
                 'object': lambda v: isinstance(v, dict),
                 'array': lambda v: isinstance(v, list),
                 'boolean': lambda v: type(v) is bool,
                 'integer': lambda v: type(v) is int,
                 'boolean or null': lambda v: v is None or type(v) is bool,
                 'array of strings': lambda v: isinstance(v, list) and
                     all(isinstance(x, str) for x in v),
                 'array of strings or null': lambda v: isinstance(v, list) and
                     all(x is None or isinstance(x, str) for x in v)}
        for section, objects in groups.items():
            with self.subTest(section=section):
                self.assertIn(section, tables)
                fields = tables[section]
                self.assertEqual(set(fields), {key for obj in objects for key in obj})
                for obj in objects:
                    for key, value in obj.items():
                        self.assertIn(fields[key], types, (section, key))
                        self.assertTrue(types[fields[key]](value), (section, key))

    def assert_saved_counts(self, data, **kwargs):
        with tempfile.TemporaryDirectory() as directory:
            result = inventory(data, self.log, output=Path(directory), **kwargs)
            saved = json.loads((Path(directory) / 'inventory.json').read_text(encoding='utf-8'))
        self.assertEqual(saved, result)
        from tests.test_manifest_schema import validate
        schema = json.loads((Path(__file__).resolve().parents[1] /
                             'docs/inventory-schema.json').read_text(encoding='utf-8'))
        validate(saved, schema, schema)
        counts = saved['counts']
        projects = [p for h in saved['hubs'].values() for p in h['projects'].values()]
        files = [f for p in projects for f in p['files']]
        self.assertEqual(counts['hubs'], len(saved['hubs']))
        self.assertEqual(counts['projects'], len(projects))
        self.assertEqual(counts['files'], len(files))
        self.assertEqual(counts['designs'], sum(f['extension'] == 'f3d' for f in files))
        self.assertEqual(counts['unreadable'], len(saved['unreadable']))
        for key in ('links_out_of_date', 'links_unreadable'):
            field = {'links_out_of_date': 'references_out_of_date',
                     'links_unreadable': 'references_unreadable'}[key]
            self.assertEqual(counts[key], sum(bool(f.get(field)) for f in files))
        from fusion_bulk_export.autorun import plural
        self.assertEqual(self.lines[-1], 'inventory: %s, %s, %s, %s, %d unreadable' % (
            plural(counts['hubs'], 'hub'), plural(counts['projects'], 'project'),
            plural(counts['files'], 'file'), plural(counts['designs'], 'design'), counts['unreadable']))
        return saved

    def test_no_hubs(self):
        result = self.assert_saved_counts(NS(dataHubs=fake.Collection()))
        self.assertEqual(result['counts']['hubs'], 0)
        self.assertEqual(result['counts']['projects'], 0)

    def test_hub_without_projects(self):
        data = fake.data()
        data.dataHubs.item(0).dataProjects = fake.Collection()
        result = self.assert_saved_counts(data)
        self.assertEqual(result['counts']['hubs'], 1)
        self.assertEqual(result['counts']['projects'], 0)

    def test_5000_projects_with_duplicate_names(self):
        data = fake.data()
        projects = [NS(id=str(n), name='Duplicate', rootFolder=fake.folder(
            files=[fake.File(identity='file-%d' % n)])) for n in range(5000)]
        data.dataHubs.item(0).dataProjects = fake.Collection(*projects)
        # Keep every real checkpoint and check the final JSON without asking the test
        # filesystem to flush its storage device 5,001 times. Atomic publication
        # and interrupted writers have their own tests below.
        with patch('fusion_bulk_export.core.os.fsync'):
            result = self.assert_saved_counts(data)
        self.assertEqual(result['counts']['projects'], 5000)
        self.assertEqual(result['counts']['designs'], 5000)
        self.assertEqual(set(result['hubs']['hub-1']['projects']), {str(n) for n in range(5000)})
        self.assertNotIn('Duplicate', '\n'.join(self.lines))

    def test_special_names_thirty_folders_deep(self):
        # Filesystem punctuation, JSON escapes, controls, and Unicode stay verbatim.
        name = ''.join(chr(n) for n in range(128)) + 'é雪😀'
        folder = fake.folder(files=[fake.File(name, 'special')])
        for n in range(29):
            folder = fake.folder(name, folders=[folder], identity=str(n))
        data = fake.data(folders=[folder])
        hub = data.dataHubs.item(0)
        hub.name = hub.dataProjects.item(0).name = name
        result = self.assert_saved_counts(data)
        entry = result['hubs']['hub-1']['projects']['project-1']['files'][0]
        self.assertEqual(entry['name'], name)
        self.assertEqual(entry['path'], [name] * 29 + ['Root'])
        self.assertEqual(len(entry['folder_ids']), 30)
        self.assertNotIn(name, '\n'.join(self.lines))

    def test_project_disappears_after_listing(self):
        class DisappearingProject:
            id, name = 'gone', 'Synthetic disappearing project'

            @property
            def rootFolder(self):
                raise RuntimeError('Synthetic private error')

        data = fake.data([fake.File()])
        data.dataHubs.item(0).dataProjects.items.insert(0, DisappearingProject())
        result = self.assert_saved_counts(data)
        self.assertEqual(result['counts']['projects'], 2)
        self.assertEqual(result['counts']['files'], 1)
        self.assertEqual(result['counts']['unreadable'], 1)
        self.assertNotIn('Synthetic', '\n'.join(self.lines))

    def test_empty_hub_and_unreadable_project_are_saved(self):
        class UnreadableProject:
            id, name = 'unreadable', 'Synthetic'

            @property
            def rootFolder(self):
                raise RuntimeError('unavailable')

        data = fake.data()
        data.dataHubs.item(0).dataProjects = fake.Collection(UnreadableProject())
        data.dataHubs.items.append(NS(id='empty', name='Empty', dataProjects=fake.Collection()))
        result = self.assert_saved_counts(data)
        self.assertEqual(result['counts']['unreadable'], 1)
        self.assertEqual(result['counts']['hubs'], 2)

    def test_folder_collection_failure_partway_is_counted(self):
        class FailingCollection(fake.Collection):
            def item(self, index):
                if index == 1:
                    raise RuntimeError('unavailable')
                return super().item(index)

        broken = fake.folder()
        broken.dataFiles = FailingCollection(fake.File(), fake.File())
        result = self.assert_saved_counts(fake.data([fake.File()], [broken]))
        self.assertEqual(result['counts']['unreadable'], 1)
        # Only the file Fusion cannot hand out is left out, not the other one of its folder.
        self.assertEqual(result['counts']['files'], 2)

    def test_large_inventory_control_characters_and_stop(self):
        name = 'Synthetic\n\r\t\x00\x1b'
        data = fake.data([fake.File(name, str(n), extension='pdf' if n % 2 else 'f3d')
                          for n in range(20000)])
        result = self.assert_saved_counts(data)
        self.assertEqual(result['counts']['files'], 20000)
        self.assertEqual(result['counts']['designs'], 10000)
        self.assertEqual(result['hubs']['hub-1']['projects']['project-1']['files'][0]['name'], name)
        self.assertNotIn(name, '\n'.join(self.lines))
        events = []
        with patch('adsk.doEvents', side_effect=lambda: events.append(True)):
            result = self.assert_saved_counts(data, stop=lambda: len(events) >= 100)
        self.assertTrue(result['stopped'])
        self.assertGreater(result['counts']['files'], 0)
        self.assertLess(result['counts']['files'], 20000)

    def test_deep_folders_keep_paths_and_ids(self):
        folder = fake.folder(files=[fake.File()])
        depth = sys.getrecursionlimit() + 20
        for n in range(depth):
            folder = fake.folder('Folder', folders=[folder], identity=str(n))
        data = fake.data()
        data.dataHubs.item(0).dataProjects.item(0).rootFolder = folder
        result = inventory(data, self.log)
        entry = result['hubs']['hub-1']['projects']['project-1']['files'][0]
        self.assertEqual(len(entry['path']), depth)
        self.assertEqual(len(entry['folder_ids']), depth)
        self.assertEqual(result['counts']['unreadable'], 0)

    def test_cancel_within_large_project(self):
        data = fake.data([fake.File(identity=str(n)) for n in range(3000)])
        events = []
        with patch('adsk.doEvents', side_effect=lambda: events.append(True)):
            result = inventory(data, self.log, stop=lambda: len(events) >= 3)
        self.assertTrue(result['stopped'])
        self.assertLess(result['counts']['files'], 3000)
        self.assertIn('inventory stopped', self.lines)

    def test_cancel_in_empty_folder_tree(self):
        data = fake.data(folders=[fake.folder('Folder') for _ in range(30)])
        events = []
        with patch('adsk.doEvents', side_effect=lambda: events.append(True)):
            result = inventory(data, self.log, stop=lambda: len(events) >= 3)
        self.assertTrue(result['stopped'])
        self.assertEqual(result['counts']['files'], 0)

    def test_unreadable_and_empty_hubs_have_counts_only_logs(self):
        data = fake.data()
        hub = data.dataHubs.item(0)
        hub.dataProjects.item(0).rootFolder.dataFiles = None
        data.dataHubs.items.extend([NS(id='empty', name='Private empty', dataProjects=fake.Collection()),
                                    NS(id='lost', name='Private lost', dataProjects=None)])
        result = inventory(data, self.log)
        self.assertEqual(result['counts']['hubs'], 3)
        self.assertEqual(result['counts']['unreadable'], 2)
        self.assertNotIn('Private', '\n'.join(self.lines))

    def test_checkpoints_are_readable_and_do_not_touch_exports(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            manifest = output / 'manifest.json'
            manifest.write_bytes(b'preserved export')
            result = inventory(fake.data([fake.File()]), self.log, output=output)
            self.assertEqual(json.loads((output / 'inventory.json').read_text(encoding='utf-8'))['counts'], result['counts'])
            self.assertEqual(manifest.read_bytes(), b'preserved export')

    def test_interrupted_checkpoint_keeps_previous_json_readable(self):
        from fusion_bulk_export import core
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            target = output / 'inventory.json'
            previous = {'counts': {'files': 7}}
            core.atomic_write(target, previous)

            def interrupt(temporary, destination):
                self.assertEqual(json.loads(target.read_text(encoding='utf-8')), previous)
                # The replacement is already complete JSON before publication.
                self.assertEqual(json.loads(Path(temporary).read_text(encoding='utf-8'))['counts']['files'], 1)
                raise KeyboardInterrupt()

            with patch.object(core, 'replace_manifest', side_effect=interrupt):
                with self.assertRaises(KeyboardInterrupt):
                    inventory(fake.data([fake.File()]), self.log, output=output)
            self.assertEqual(json.loads(target.read_text(encoding='utf-8')), previous)

    def test_killed_writer_keeps_old_inventory(self):
        import subprocess
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'inventory.json'
            target.write_text('{"old": true}')
            script = """
import os, sys
from tests import fake_adsk
fake_adsk.install()
from fusion_bulk_export import core
real_open = open
class Interrupted:
    def __enter__(self):
        self.stream = real_open(sys.argv[1] + '.tmp', 'w')
        return self
    def __exit__(self, *args):
        self.stream.close()
    def write(self, value):
        self.stream.write(value[:len(value)//2])
        self.stream.flush()
        os._exit(19)
core.open = lambda *args, **kwargs: Interrupted()
core.atomic_write(sys.argv[1], {'files': list(range(10000))})
"""
            process = subprocess.run([sys.executable, '-c', script, str(target)],
                                     capture_output=True, timeout=30)
            self.assertEqual(process.returncode, 19)
            self.assertEqual(json.loads(target.read_text(encoding='utf-8')), {'old': True})
            with self.assertRaises(json.JSONDecodeError):
                json.loads(Path(str(target) + '.tmp').read_text(encoding='utf-8'))

    def test_inventory_and_export_reuse_the_same_output(self):
        from tests import test_autorun
        fixture = test_autorun.AutorunTests('test_inventory_opens_nothing')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.run_with(mode='inventory')
        first = fixture.run_with()
        self.assertEqual(first['counts']['exported'], 3)
        manifest = (fixture.output / 'manifest.json').read_bytes()
        listing = fixture.run_with(mode='inventory')
        self.assertEqual(listing['counts']['files'], 4)
        self.assertEqual((fixture.output / 'manifest.json').read_bytes(), manifest)
        second = fixture.run_with()
        self.assertEqual(second['counts']['exported'], 0)
        self.assertEqual(second['counts']['up_to_date'], 3)
        self.assertEqual(second['counts']['files_up_to_date'], 1)
