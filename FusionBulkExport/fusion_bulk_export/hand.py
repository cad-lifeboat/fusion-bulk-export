"""Drawings and electronics the export has not saved: a to-do page for saving them by hand.

Works only from the manifest and the export folder; Fusion is never asked for anything here and
no drawing is opened. The person saves each file under "Saved by hand" with the name the page
gives; the next run sees it there. Those files are only listed: never opened, changed, moved, or
deleted. The page holds project and design names, like index.html.
"""
import html
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from .names import HAND_FOLDER, HAND_PAGE, clean, compact, fold, long_path, tag
from .words import plural

# What a saved file of each type may end in (Fusion's File > Export, or an EAGLE export).
ENDINGS = {
    'f2d': ('pdf', 'dwg', 'dxf', 'csv', 'f2d'),
    'fbrd': ('fbrd', 'brd', 'pdf'),
    'fsch': ('fsch', 'sch', 'pdf'),
    'flbr': ('flbr', 'lbr', 'pdf'),
}
# Put after the name, so a board and its schematic (which share a name) stay apart.
WORD = {'f2d': '', 'fbrd': ' board', 'fsch': ' schematic', 'flbr': ' library'}
SAVE_AS = {'f2d': 'PDF, DWG, or DXF', 'fbrd': 'an EAGLE board, PDF, or .fbrd',
           'fsch': 'an EAGLE schematic, PDF, or .fsch', 'flbr': 'an EAGLE library or .flbr'}
# The longest of what can follow the name: " v9999" and an ending.
ENDING_ROOM = len(' v9999.fsch')
TODO, DONE, CHANGED = 'todo', 'done', 'changed'
ELECTRONICS_ERROR = re.compile(r'\(\.(fbrd|fsch|flbr)\)')
WAS_KEPT = 20


def type_of(entry):
    """'f2d', 'fbrd', 'fsch', or 'flbr' for an entry that can be saved by hand, else None."""
    kind = entry.get('kind')
    if kind == 'drawing':
        return 'f2d'
    extension = str((entry.get('hand') or {}).get('type') or entry.get('extension') or '').lower()
    if kind == 'electronics':
        return extension if extension in ENDINGS else None
    if kind == 'file' and entry.get('status') == 'unsupported':
        # Electronics while the Electronics option is off; older manifests say the type only here.
        found = ELECTRONICS_ERROR.search(str(entry.get('error') or ''))
        return extension if extension in ENDINGS else found.group(1) if found else None
    return None


def web_url(value):
    """The link Fusion handed out, when it is a web address; else None."""
    return value if isinstance(value, str) and value.lower().startswith(('https://', 'http://')) else None


def note(entry, extension, url, previous=None, now=''):
    """Record on a new entry what the page needs: the type, Fusion's link, and the places and names
    the item had before (a file saved under one of them still counts), each with the start of the run
    that saw it there first (now): of two items with the same name, the earlier one keeps it."""
    hand = {'type': extension}
    before = (previous or {}).get('hand') or {}
    url = web_url(url) or web_url(before.get('url'))
    if url:
        hand['url'] = url
    was = list(before.get('was') or [])
    hand['since'] = before.get('since') or now
    if previous is not None:
        old = [previous.get('hub'), previous.get('project'), list(previous.get('path') or []), previous.get('name')]
        if old != [entry.get('hub'), entry.get('project'), list(entry.get('path') or []), entry.get('name')]:
            earlier = [place for place in was if place[:4] == old]
            was = [place for place in was if place[:4] != old] + (earlier or [old + [before.get('since') or '']])
            hand['since'] = now
    if was:
        hand['was'] = was[-WAS_KEPT:]
    entry['hand'] = hand


def _place(hub, project, path, name, extension, root):
    """(folder parts, name without version) for one item under the "Saved by hand" folder."""
    names = [hub, project] + list(path or [])
    segments = [(clean(part), '/'.join(str(p) for p in names[:index + 1])) for index, part in enumerate(names)]
    word = WORD[extension]
    base = clean(name, 100 - len(word)) + word
    if os.name == 'nt':
        segments, base = compact(segments, base, ENDING_ROOM, root / HAND_FOLDER, 2)
    return [part for part, _ in segments], base


def _places(entry):
    """[((hub, project, path, name), since)] of one entry: where it is, then where it was, newest first."""
    hand = entry.get('hand') or {}
    here = (entry.get('hub'), entry.get('project'), entry.get('path'), entry.get('name'))
    return [(here, str(hand.get('since') or ''))] + [
        (tuple(place[:4]), str(place[4] if len(place) > 4 else '')) for place in reversed(hand.get('was') or [])]


def _listing(folder, cache):
    """{name: (stem, ending)} of the non-empty plain files in folder; nothing is opened."""
    if folder not in cache:
        found = []
        try:
            with os.scandir(long_path(folder)) as scan:
                for item in scan:
                    if item.is_file() and item.stat().st_size:
                        stem, ending = os.path.splitext(item.name)
                        found.append((fold(stem), ending[1:].lower(), item.name))
        except OSError:
            pass
        cache[folder] = found
    return cache[folder]


def items(manifest, root):
    """One dict per drawing or electronics file the export has not saved itself, with where to
    save it by hand and whether that was done."""
    root = Path(root)
    chosen = {}  # id -> (type, [entries]), in the order the manifest first saw them
    for entry in manifest.get('entries', []):
        extension = type_of(entry)
        if extension:
            chosen.setdefault(str(entry.get('id')), (extension, []))[1].append(entry)
    taken, listings, result = {}, {}, []
    # Who has a name: the item that had it first (a drawing renamed to another one's name gets a tag).
    claims = []
    for order, (identity, (extension, entries)) in enumerate(chosen.items()):
        for entry in entries:
            claims += [(since, order, identity, extension, place) for place, since in _places(entry)]
    for since, order, identity, extension, place in sorted(claims, key=lambda claim: claim[:2]):
        parts, base = _place(*place, extension, root)
        taken.setdefault((fold('/'.join(parts)), fold(base)), identity)
    for identity, (extension, entries) in chosen.items():
        places = []  # current first
        newest = max(reversed(entries), key=lambda e: (e.get('version') or 0, str((e.get('hand') or {}).get('since') or '')))
        for entry in [newest] + [e for e in entries if e is not newest]:
            for place, _ in _places(entry):
                parts, base = _place(*place, extension, root)
                if taken[(fold('/'.join(parts)), fold(base))] != identity:
                    base += ' ~' + tag(identity)
                if (parts, base) not in places:
                    places.append((parts, base))
        if newest.get('status') == 'done':
            continue  # the export saved this version itself
        version = int(newest.get('version') or 0)
        saved = []  # (version, "folder/file")
        for parts, base in places:
            pattern = re.compile(re.escape(fold(base)) + r' v(\d+)$')
            for stem, ending, filename in _listing(root.joinpath(HAND_FOLDER, *parts), listings):
                match = pattern.match(stem)
                if match and ending in ENDINGS[extension]:
                    saved.append((int(match.group(1)), '/'.join([HAND_FOLDER] + parts + [filename])))
        best = max(saved) if saved else None
        parts, base = places[0]
        result.append(dict(
            type=extension, group='drawing' if extension == 'f2d' else 'electronics',
            status=TODO if best is None else DONE if best[0] >= version else CHANGED,
            saved_version=best[0] if best else None, saved_file=best[1] if best else None,
            hub=newest.get('hub') or '', project=newest.get('project') or '',
            path=list(newest.get('path') or []), name=newest.get('name') or '', version=version,
            date=newest.get('date'), url=web_url((newest.get('hand') or {}).get('url')),
            folder='/'.join([HAND_FOLDER] + parts), file='%s v%d' % (base, version)))
    order = {CHANGED: 0, TODO: 1, DONE: 2}
    result.sort(key=lambda row: (row['group'], order[row['status']], fold(row['hub']), fold(row['project']),
                                 [fold(part) for part in row['path']], fold(row['name'])))
    return result


def counts(rows):
    """{'drawing' / 'electronics': {total, saved, changed}} for the groups that have items; saved
    counts the current version only."""
    result = {}
    for row in rows:
        group = result.setdefault(row['group'], dict(total=0, saved=0, changed=0))
        group['total'] += 1
        group['saved'] += row['status'] == DONE
        group['changed'] += row['status'] == CHANGED
    return result


def count_lines(tally):
    """'31 of 200 drawings saved by hand.' and the like."""
    lines = []
    for key, one, many in (('drawing', 'drawing', 'drawings'), ('electronics', 'electronics file', 'electronics files')):
        group = tally.get(key)
        if group:
            line = '%d of %s saved by hand' % (group['saved'], plural(group['total'], one, many))
            if group['changed']:
                line += '; %d changed since' % group['changed']
            lines.append(line + '.')
    return lines


def _date(value):
    try:
        seconds = float(value)
        if seconds > 1e11:
            seconds /= 1000.0
        return datetime.fromtimestamp(seconds, timezone.utc).strftime('%Y-%m-%d') if seconds > 0 else ''
    except (TypeError, ValueError, OverflowError, OSError):
        return ''


STYLE = '''
:root { color-scheme: light dark; }
body { margin: 24px; font: 14px/1.45 -apple-system, "Segoe UI", "Helvetica Neue", Arial, sans-serif; }
h1 { font-size: 20px; } h2 { font-size: 16px; margin-top: 24px; }
table { border-collapse: collapse; width: 100%; } th, td { text-align: left; vertical-align: top;
  padding: 6px 8px; border-bottom: 1px solid #8886; overflow-wrap: anywhere; }
code { user-select: all; }
'''


def render(rows):
    esc = html.escape
    out = ['<!doctype html>', '<html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           '<title>Drawings to save by hand</title><style>' + STYLE + '</style></head><body>',
           '<h1>Drawings to save by hand</h1>']
    out += ['<p><b>%s</b></p>' % esc(line) for line in count_lines(counts(rows))]
    out.append('<p>The export has not saved these. For each one:</p><ol>'
               '<li>Open it in Fusion (the Open link shows it in your browser, or find it in the Data Panel).</li>'
               '<li>Choose File &gt; Export.</li>'
               '<li>Save it in the folder and under the file name given in its row. Keep the version number.</li></ol>'
               '<p>The next export marks what it finds there. It only looks at the names: your files are '
               'never opened, changed, or deleted.</p>')
    for group, heading in (('drawing', 'Drawings'), ('electronics', 'Electronics')):
        chosen = [row for row in rows if row['group'] == group]
        if not chosen:
            continue
        out.append('<h2>%s</h2><table><tr><th>State</th><th>Name</th><th>Hub</th><th>Project</th><th>Folder</th>'
                   '<th>Version</th><th>Date</th><th>Save in</th><th>File name</th></tr>' % heading)
        for row in chosen:
            if row['status'] == DONE:
                state = 'Saved (v%d)' % row['saved_version']
            elif row['status'] == CHANGED:
                state = 'Changed since v%d' % row['saved_version']
            else:
                state = 'To do'
            name = esc(row['name'])
            if row['url']:
                name += '<br><a href="%s" target="_blank" rel="noopener noreferrer">Open</a>' % esc(row['url'])
            folder = '<a href="%s/">%s</a>' % (esc('/'.join(quote(part) for part in row['folder'].split('/'))),
                                              esc(row['folder']))
            cells = [state, name, esc(row['hub']), esc(row['project']), esc('/'.join(row['path'])),
                     'v%d' % row['version'], _date(row['date']), folder,
                     '<code>%s</code><br>(%s)' % (esc(row['file']), SAVE_AS[row['type']])]
            out.append('<tr>%s</tr>' % ''.join('<td>%s</td>' % cell for cell in cells))
        out.append('</table>')
    out.append('</body></html>')
    return '\n'.join(out) + '\n'


def write(manifest, root):
    """Write the page when there is something to save by hand, or bring an earlier one up to date,
    and make the folders for what is still to do. Returns the rows."""
    root = Path(root)
    rows = items(manifest, root)
    page = root / HAND_PAGE
    if not rows and not os.path.isfile(long_path(page)):
        return rows
    for folder in sorted({row['folder'] for row in rows if row['status'] != DONE}):
        try:
            os.makedirs(long_path(root.joinpath(*folder.split('/'))), exist_ok=True)
        except OSError:
            pass  # the person can make it; the rest of the page stands
    with open(long_path(page), 'w', encoding='utf-8', errors='replace') as handle:
        handle.write(render(rows))
    return rows
