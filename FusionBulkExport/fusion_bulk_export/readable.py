"""Readable design details: parameters, features, components, and joints as plain values, written
as JSON and as one offline HTML page. For the day Fusion is not there to open the .f3d.

Only reads: no setter, no compute, no modeling call. Every read stands alone: a property that
raises, or that this Fusion does not have, becomes null. It is counted in "omissions" by its
name, never by its error text, which can hold names. A time budget is checked between reads; a read
that itself blocks cannot be interrupted.

Units: Fusion's API answers lengths in cm and volumes in cm3 whatever the design shows; both are
written in mm. "internal_value" of a parameter is Fusion's own number (cm, radians), and
"value" is what Fusion shows, with its unit.
"""
import html
import json
import re
import time

from .names import long_path

SCHEMA_VERSION = 1
BUDGET_SECONDS = 15
SUFFIX = {'details_json': '.details.json', 'details_html': '.details.html'}  # file role -> suffix
DETAILS = frozenset(SUFFIX)


class _OutOfTime(Exception):
    pass


def enum_names(name):
    """{value: readable name} of an adsk.fusion enumeration, or {} when this Fusion has none."""
    try:
        import adsk.fusion
        kind = getattr(adsk.fusion, name)
        ending = re.sub(r's$', '', name)
        return {value: words(key[:-len(ending)] if key.endswith(ending) else key)
                for key, value in vars(kind).items() if isinstance(value, int) and not key.startswith('_')}
    except Exception:
        return {}


def words(text):
    """'adsk::fusion::ExtrudeFeature' -> 'Extrude feature'."""
    spaced = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', str(text).split('::')[-1])
    return spaced[:1].upper() + spaced[1:].lower()


def collect(design, cancel=lambda: None, budget=BUDGET_SECONDS, clock=time.monotonic):
    """Plain values only, whatever happens to single properties. What cancel raises is passed on."""
    end = clock() + budget
    missed = {}  # property name -> how often it could not be read
    late = False
    result = dict(schema_version=SCHEMA_VERSION, units=None, design_type=None, user_parameters=[],
                  model_parameters=[], timeline=[], components=[], joints=[], inserted_designs=[],
                  configurations=[], omissions=[])

    def tick():
        cancel()
        if clock() >= end:
            raise _OutOfTime()

    def miss(field):
        missed[field] = missed.get(field, 0) + 1

    def get(obj, field):
        if obj is None:
            return None
        tick()
        try:
            return getattr(obj, field)
        except Exception:
            miss(field)
            return None

    def scalar(obj, field):
        value = get(obj, field)
        if isinstance(value, float) and (value != value or value in (float('inf'), float('-inf'))):
            return None  # not a number JSON can hold
        return value if isinstance(value, (str, int, float, bool)) else None

    def number(obj, field):
        value = scalar(obj, field)
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    def items(collection, field):
        count = number(collection, 'count')
        for index in range(int(count or 0)):
            tick()
            try:
                item = collection.item(index)
            except Exception:
                item = None
            if item is None:
                miss(field)
            else:
                yield item

    def label(names, value):
        return names.get(value, value)

    def parameters():
        units = get(design, 'unitsManager')
        result['units'] = scalar(units, 'defaultLengthUnits')
        own = set()
        for key, field in (('user_parameters', 'userParameters'), ('model_parameters', 'allParameters')):
            for parameter in items(get(design, field), field):
                name = scalar(parameter, 'name')
                if key == 'user_parameters':
                    own.add(name)
                elif name is not None and name in own:
                    continue  # allParameters holds the user's own too
                row = dict(name=name, expression=scalar(parameter, 'expression'), value=None,
                           unit=scalar(parameter, 'unit'), comment=scalar(parameter, 'comment'),
                           internal_value=scalar(parameter, 'value'))
                if key == 'model_parameters':
                    row['feature'] = scalar(get(parameter, 'createdBy'), 'name')
                if row['internal_value'] is not None and row['unit'] is not None and units is not None:
                    tick()
                    try:
                        row['value'] = str(units.formatInternalValue(row['internal_value'], row['unit'], True))
                    except Exception:
                        miss('formatInternalValue')
                result[key].append(row)

    def timeline():
        kind = scalar(design, 'designType')
        types = enum_names('DesignTypes')
        result['design_type'] = label(types, kind)
        if kind == 0:
            return  # a direct design keeps no history: reading its timeline raises
        line = get(design, 'timeline')
        groups = [(scalar(group, 'name'), number(group, 'startIndex'), number(group, 'endIndex'))
                  for group in items(get(line, 'timelineGroups'), 'timelineGroups')]
        health = enum_names('FeatureHealthStates')
        for index, feature in enumerate(items(line, 'timeline')):
            is_group = scalar(feature, 'isGroup') is True  # a collapsed group stands for its features
            row = dict(number=index + 1, name=scalar(feature, 'name'), kind='Group' if is_group else None, group=None,
                       suppressed=scalar(feature, 'isSuppressed'), health=label(health, scalar(feature, 'healthState')))
            if not is_group:
                kind = scalar(get(feature, 'entity'), 'objectType')
                row['kind'] = words(kind) if kind else None
            for name, start, stop in groups:
                if start is not None and stop is not None and start <= index <= stop:
                    row['group'] = name
            result['timeline'].append(row)

    alive = []  # components without an id: kept, so that no later object gets the same id()

    def key_of(component):
        # Fusion hands out a new Python object at each read, so the object says nothing about
        # which component it is; Component.id does.
        identity = scalar(component, 'id')
        if identity is not None:
            return identity
        alive.append(component)
        return id(component)

    rows, inside, order = {}, {}, []
    motions = enum_names('JointTypes')

    def body_row(body):
        physical, box = get(body, 'physicalProperties'), get(body, 'boundingBox')
        volume = number(physical, 'volume')
        low, high = get(box, 'minPoint'), get(box, 'maxPoint')
        size = []
        for axis in ('x', 'y', 'z'):
            a, b = number(low, axis), number(high, axis)
            size.append(None if a is None or b is None else round((b - a) * 10, 6))
        return dict(name=scalar(body, 'name'), mass_kg=number(physical, 'mass'),
                    volume_mm3=None if volume is None else round(volume * 1000, 6), size_mm=size)

    def visit(component):
        """Read one component once, then everything inserted into it. Returns its key."""
        key = key_of(component)
        if key in rows:
            return key
        row = rows[key] = dict(name=scalar(component, 'name'), part_number=scalar(component, 'partNumber'),
                               description=scalar(component, 'description'), uses=0, material=None, bodies=[])
        inside[key] = {}
        result['components'].append(row)
        row['material'] = scalar(get(component, 'material'), 'name')
        for body in items(get(component, 'bRepBodies'), 'bRepBodies'):
            row['bodies'].append(body_row(body))
        for joint in items(get(component, 'joints'), 'joints'):
            ends = [scalar(get(get(joint, side), 'component'), 'name') for side in ('occurrenceOne', 'occurrenceTwo')]
            motion = scalar(get(joint, 'jointMotion'), 'jointType')
            result['joints'].append(dict(name=scalar(joint, 'name'), kind=label(motions, motion),
                                         part_one=ends[0], part_two=ends[1]))
        for occurrence in items(get(component, 'occurrences'), 'occurrences'):
            child = get(occurrence, 'component')
            if child is None:
                continue
            linked = get(occurrence, 'isReferencedComponent') is True
            child_key = visit(child)
            inside[key][child_key] = inside[key].get(child_key, 0) + 1
            if linked and rows[child_key]['name'] not in result['inserted_designs']:
                result['inserted_designs'].append(rows[child_key]['name'])
        order.append(key)  # after everything in it
        return key

    def configurations():
        for row in items(get(get(design, 'configurationTopTable'), 'rows'), 'configurations'):
            result['configurations'].append(scalar(row, 'name'))

    def components():
        root = get(design, 'rootComponent')
        if root is None:
            return
        rows[visit(root)]['uses'] = 1
        # Each component comes after all that hold it: how often it is in the whole design.
        for key in reversed(order):
            for child, times in inside[key].items():
                rows[child]['uses'] += rows[key]['uses'] * times

    try:
        for step in (parameters, timeline, components, configurations):
            step()
    except _OutOfTime:
        late = True
        for row in rows.values():
            if not row['uses']:
                row['uses'] = None  # not counted to the end
    result['omissions'] = ['Could not be read: %s (%d)' % pair for pair in sorted(missed.items())]
    if late:
        result['omissions'].append('Reading took longer than %g seconds: the rest was left out.' % budget)
    return result


TITLES = (('user_parameters', 'Parameters you named'), ('model_parameters', "Features' parameters"),
          ('timeline', 'Timeline'), ('components', 'Components'), ('bodies', 'Bodies'), ('joints', 'Joints'),
          ('inserted_designs', 'Designs inserted from other files'), ('configurations', 'Configurations'),
          ('omissions', 'Left out'))
HEADINGS = {'mass_kg': 'Mass (kg)', 'volume_mm3': 'Volume (mm³)', 'size_mm': 'Size X × Y × Z (mm)',
            'uses': 'Times used', 'internal_value': "Fusion's internal value"}
STYLE = ('<style>:root{color-scheme:light dark}body{font:16px system-ui,sans-serif;margin:2em auto;padding:0 1em;'
         'max-width:75em}section{overflow-x:auto}table{border-collapse:collapse}td,th{border:1px solid #888;'
         'padding:.3em .6em;text-align:left;vertical-align:top;white-space:pre-wrap}'
         '@media print{body{color:#000;background:#fff;font-size:10pt}tr{break-inside:avoid}}</style>')


def cell(value):
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'Yes' if value else 'No'
    if isinstance(value, list):
        return ' × '.join('?' if part is None else cell(part) for part in value)
    if isinstance(value, float):
        return '%.6g' % value
    return html.escape(str(value), quote=True)


def render(data, title='Design details'):
    tables = {key: data.get(key) or [] for key, _title in TITLES if key != 'bodies'}
    tables['bodies'] = [dict(component=row['name'], **body) for row in tables['components'] for body in row['bodies']]
    tables['components'] = [dict((key, value) for key, value in row.items() if key != 'bodies')
                            for row in tables['components']]
    out = ['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
           'content="width=device-width"><title>', cell(title), '</title>', STYLE, '</head><body><h1>', cell(title),
           '</h1><p>Units: ', cell(data.get('units')) or 'unknown', '. Design type: ',
           cell(data.get('design_type')) or 'unknown', '.</p>']
    for key, heading in TITLES:
        rows = tables[key]
        if not rows:
            continue
        out.append('<section><h2>%s (%d)</h2>' % (cell(heading), len(rows)))
        if isinstance(rows[0], dict):
            keys = list(rows[0])
            out.append('<table><tr>%s</tr>' % ''.join(
                '<th>%s</th>' % cell(HEADINGS.get(name, name.replace('_', ' ').capitalize())) for name in keys))
            out.extend('<tr>%s</tr>' % ''.join('<td>%s</td>' % cell(row.get(name)) for name in keys) for row in rows)
            out.append('</table>')
        else:
            out.append('<ul>%s</ul>' % ''.join('<li>%s</li>' % cell(row) for row in rows))
        out.append('</section>')
    return ''.join(out) + '</body></html>\n'


def write(design, path, title='Design details', cancel=lambda: None):
    """Write both files through path(suffix) (Staging.path); {role: file}."""
    data = collect(design, cancel)
    texts = dict(details_json=json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n',
                 details_html=render(data, title))
    written = {}
    for role, suffix in SUFFIX.items():
        written[role] = path(suffix)
        # "replace": a name can hold half a character pair, which UTF-8 has no bytes for.
        with open(long_path(written[role]), 'w', encoding='utf-8', errors='replace', newline='\n') as stream:
            stream.write(texts[role])
    return written
