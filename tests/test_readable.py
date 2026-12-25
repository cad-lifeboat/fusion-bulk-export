"""readable.py: a design's parameters, timeline, components, and joints as plain values and a page."""
import json
from pathlib import Path
import tempfile
import unittest

from tests import fake_adsk
from tests.fake_adsk.readable import Collection, Facts, body, component, design

fake_adsk.install()
from fusion_bulk_export import readable


def facts_in(value, seen):
    """Every Facts object a design holds (its real one, not a fresh copy)."""
    if id(value) in seen:
        return
    seen.add(id(value))
    if isinstance(value, Facts):
        yield value
        inner = list(value.__dict__.values())
    elif isinstance(value, Collection):
        inner = list(value._values) + [part for key, part in value.__dict__.items() if key != '_values']
    else:
        return
    for part in inner:
        yield from facts_in(part, seen)


class CollectTests(unittest.TestCase):
    def test_a_whole_design(self):
        source = design()
        data = readable.collect(source)
        self.assertEqual(data['omissions'], [])
        self.assertEqual(data['units'], 'mm')
        self.assertEqual([(row['name'], row['expression'], row['value'], row['internal_value'])
                          for row in data['user_parameters']], [('width', '5 mm', '5 mm', 0.5)])
        # The user's own parameters are in allParameters too: listed once.
        self.assertEqual([(row['name'], row['feature']) for row in data['model_parameters']], [('d1', 'Extrude1')])
        self.assertEqual([(row['number'], row['name'], row['kind'], row['group'], row['suppressed'])
                          for row in data['timeline']],
                         [(1, 'Sketch1', 'Sketch', None, False), (2, 'Extrude1', 'Extrude feature', 'Base', True)])
        self.assertEqual(data['joints'][0]['part_one'], 'Bracket')
        self.assertEqual(data['inserted_designs'], ['Bracket'])
        self.assertEqual(data['configurations'], ['Long'])
        self.assertFalse(source.isModified)

    def test_components_are_told_apart_and_counted_through_the_whole_assembly(self):
        # Each read gives a new Python object, as in Fusion: only Component.id tells them apart.
        rows = {row['part_number']: row for row in readable.collect(design())['components']}
        self.assertEqual({number: row['uses'] for number, row in rows.items()},
                         {'PN-c1': 1, 'PN-c2': 2, 'PN-c3': 2 * 4 + 3})

    def test_two_components_with_one_name_stay_two(self):
        source = design()
        source.rootComponent = component('r', 'Root', (component('a', 'Same'), 1, False), (component('b', 'Same'), 1, False))
        self.assertEqual([row['part_number'] for row in readable.collect(source)['components']], ['PN-r', 'PN-a', 'PN-b'])

    def test_a_deep_assembly_reads_each_component_once(self):
        part = component('p0', 'Part 0', bodies=[body('Body')])
        for level in range(1, 40):
            part = component('p%d' % level, 'Part %d' % level, (part, 2, False))
        source = design()
        source.rootComponent = part
        reads = [0]

        def count():
            reads[0] += 1
        data = readable.collect(source, count)
        self.assertEqual(data['components'][-1]['uses'], 2 ** 39)
        self.assertLess(reads[0], 5000)

    def test_sizes_are_in_millimeters(self):
        plate = next(row for row in readable.collect(design())['components'] if row['name'] == 'Bracket')['bodies'][0]
        self.assertEqual(plate, dict(name='Plate', mass_kg=1.5, volume_mm3=8000, size_mm=[20, 40, 60]))

    def test_a_direct_design_has_no_timeline_and_nothing_missing(self):
        source = design()
        source.designType = 0
        source.fail = 'timeline'  # what Fusion does for a design without history
        source.userParameters = source.allParameters = Collection()
        source.configurationTopTable = None
        data = readable.collect(source)
        self.assertEqual((data['timeline'], data['configurations'], data['omissions']), ([], [], []))

    def test_each_property_can_fail_alone(self):
        count = len(list(facts_in(design(), set())))
        tried = 0
        for index in range(count):
            for field in list(list(facts_in(design(), set()))[index].__dict__):
                if field.startswith('_'):
                    continue
                source = design()
                target = list(facts_in(source, set()))[index]
                target.__dict__['fail'] = field
                data = readable.collect(source)
                if field not in target.__dict__.get('_read', ()):
                    continue  # not needed: the user's own parameters in allParameters, isModified
                text = json.dumps(data, allow_nan=False)
                self.assertNotIn('private', text)
                self.assertTrue(data['omissions'], field)
                self.assertIn('Left out', readable.render(data))
                tried += 1
        self.assertGreater(tried, 50)

    def test_out_of_time_keeps_what_was_read(self):
        steps = iter(range(10000))
        data = readable.collect(design(), budget=60, clock=lambda: next(steps))
        self.assertEqual(data['user_parameters'][0]['name'], 'width')
        self.assertIn('took longer than 60 seconds', data['omissions'][-1])
        self.assertIsNone(data['components'][0]['uses'] if data['components'] else None)
        self.assertEqual(set(data), set(readable.collect(design())))

    def test_cancel_ends_it(self):
        class Canceled(Exception):
            pass
        for at in (1, 10, 60):
            reads = [0]

            def cancel():
                reads[0] += 1
                if reads[0] == at:
                    raise Canceled()
            with self.assertRaises(Canceled):
                readable.collect(design(), cancel)


class PageTests(unittest.TestCase):
    def test_names_are_shown_as_text_and_the_page_loads_nothing(self):
        page = readable.render(readable.collect(design()), 'A & <b>')
        self.assertIn('&lt;bolt&gt;', page)
        self.assertNotIn('<bolt>', page)
        self.assertIn('A &amp; &lt;b&gt;', page)
        self.assertIn('日本語', page)
        for word in ('<script', 'http:', 'https:', 'src='):
            self.assertNotIn(word, page)

    def test_odd_values_can_be_written(self):
        source = design()
        source.rootComponent.__dict__['name'] = 'half a pair \ud83d'
        source.userParameters.item(0).__dict__['value'] = float('nan')
        with tempfile.TemporaryDirectory() as folder:
            files = readable.write(source, lambda suffix: str(Path(folder) / ('x' + suffix)))
            data = json.loads(Path(files['details_json']).read_text(encoding='utf-8'))
            self.assertEqual(data['components'][0]['name'], 'half a pair ?')
            self.assertIsNone(data['user_parameters'][0]['internal_value'])
            self.assertEqual(set(files), readable.DETAILS)


if __name__ == '__main__':
    unittest.main()
