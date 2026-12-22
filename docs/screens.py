"""Draw the README's dialog and report illustrations from made-up data (no Fusion, no real account).

    python docs/screens.py          # writes docs/dialog.svg, docs/progress.svg and docs/report.svg;
                                    # with cairosvg installed also the matching .png files

They follow the real dialogs: the inputs picker.py adds, in its order (version line, Save to
with Browse…, the folder and its note, the Export choice, the tree across the whole dialog, what
is chosen, the checkboxes with the notes of the tool libraries and .f3z boxes), the tree page (ui/tree.html and
ui/tree.js: hint, filter box, hubs, projects, and folders with tri-state boxes, file counts, and
"N exported" marks), the progress text of command.describe() and the results dialog at the end
(results.py with ui/summary.html: the data of report.summary(), Open report and Open folder on the
page, Close below). tests/test_screens.py checks that the words drawn here are the ones the
add-in uses. Every hub, project, folder, and design name is invented.

The report is the top of index.html in its light colors, as report.py lays it out: the rows come
from report.items() of a made-up manifest, in its order, and the thumbnails are flat drawn shapes.

Fonts: Noto Sans (falls back to the system sans-serif).
"""
from html import escape
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parent / 'FusionBulkExport'
FONT = "'Noto Sans', 'Segoe UI', 'Helvetica Neue', Arial, sans-serif"

# Backdrop (as the README cards) and a light Fusion dialog.
BACK, BACK2 = '#0f1720', '#16212d'
DIALOG, HEADER, LINE, INK, MUTED = '#f4f5f7', '#e4e7eb', '#c4ccd5', '#1f2328', '#5d6670'
FIELD, TICK, GOOD, ACCENT, BOX = '#ffffff', '#0a6fc2', '#1a7f37', '#f08a24', '#6b7480'
BAD = '#b42318'

# The words the add-in shows (checked against the code by tests/test_screens.py).
VERSION = 'Fusion Bulk Export 0.3.0'
SAVE_TO = 'Save to'
BROWSE = 'Browse…'
STEP = 'Also save a STEP file for each design'
OTHER_FILES = 'Also save other files (PDFs, uploads)'
DRAWINGS = 'Drawings (DXF, DWG, and PDF)'
DESIGN_FORMATS = 'Also save designs as'
DESIGN_FORMATS_NONE = 'None (IGES, STL, 3MF, and more)'
TOOL_LIBRARIES = 'Tool libraries'
TOOL_LIBRARIES_NOTE = 'Your CAM tool libraries, one .json file each.'
F3Z = 'Also build .f3z for assemblies'  # off by default
F3Z_NOTE = 'A single file with its inserted designs, beside the .f3d.'
OLDER = 'Older versions of a design'
OLDER_CHOICE = 'Move to the Older versions folder'  # the default
RECENT_FIRST = 'Newest designs first'  # off by default
VERSIONS = 'Earlier versions in your account'
VERSIONS_CHOICE = 'Leave out'  # the default
EXPORT_LABEL = 'Export'
CHOOSE = 'Choose projects or folders'
TREE_HINT = ('Check what to export. Checking a folder includes everything inside it. '
             'Keys: arrows move and open, Space checks, Enter opens.')
FILTER = 'Filter projects by name'
OUTPUT = '/Users/you/Documents/FusionExport'
DONE_BEFORE = 42
CHOSEN = {'p-jigs': None, 'p-arm': [['Brackets']]}  # what the tree below has checked
OK_BUTTON = 'Export'

# The tree: (depth, kind, state, open, name, files shown, exported mark). state: 0 off, 1 on, 2 some.
TREE = [
    (0, 'hub', 2, True, 'My Hub', None, 0),
    (1, 'project', 2, True, 'Robot Arm', 14, 9),
    (2, 'folder', 1, False, 'Brackets', None, 0),
    (2, 'folder', 0, False, 'Gripper', None, 0),
    (2, 'folder', 0, False, 'Wiring', None, 0),
    (1, 'project', 0, False, 'Desk Lamp', None, 0),
    (1, 'project', 1, False, 'Shop Jigs', None, 33),
    (0, 'hub', 0, True, 'Makerspace', None, 0),
    (1, 'project', 0, False, 'Go-kart', None, 0),
]
FOCUSED = 2  # the row with keyboard focus

# The progress dialog during a one-project export.
PROGRESS_STATE = dict(phase='design', project=1, projects=1, project_name='Robot Arm', path=['Brackets'],
                      design=14, name='Base plate', folder_files=20, folder_item=8,
                      counts=dict(exported=12, up_to_date=0, files=1, skipped=0, failed=1),
                      elapsed=250, seconds_per_design=3.4)
PROGRESS_TEXT = 'Project 1 of 1, design 14: Base plate\nRobot Arm / Brackets\n4 min · 3.4 s/design · 1 failed'

# The end of a run, as report.summary() gives it for this made-up manifest.
SUMMARY_COUNTS = dict(exported=17, up_to_date=9, files=3, skipped=1, failed=1)
SUMMARY_MANIFEST = dict(entries=[
    dict(status='failed', name='Gearbox housing', hub='My Hub', project='Robot Arm', path=['Gripper'],
         error='This design is open in Fusion with unsaved changes; save or close it, then run again.'),
    dict(status='unsupported', kind='file', name='Motor board', hub='My Hub', project='Robot Arm', path=['Wiring'],
         error='Electronics file (.fbrd) not exported: Fusion offers no export for it to add-ins.'),
])
RESULTS_TITLE = 'Fusion Bulk Export results'
PAGE_BUTTONS = ('Open report', 'Open folder')
CLOSE = 'Close'
SAVED_IN = 'Saved in'


# The report (index.html) of a made-up export folder.
REPORT_FILE = 'index.html'
REPORT_TITLE = 'Fusion Bulk Export report'
REPORT_FINISHED = '2026-01-15T14:32:05+00:00'
REPORT_LAST_RUN = "Last run finished %s. This page lists everything in this folder's manifest.json."
REPORT_COUNTS = dict(exported=6, failed=1)
REPORT_COUNT_LABELS = (('Exported now', 'exported'), ('Already up to date', 'up_to_date'),
                       ('Other files saved', 'files'), ('Other files up to date', 'files_up_to_date'),
                       ('Skipped', 'skipped'), ("Can't be exported by an add-in", 'unsupported'),
                       ('Failed', 'failed'))
REPORT_TOTALS = 'In this folder: 6 designs exported, 1 failed, 0 skipped.'
REPORT_HEADING = 'Designs'
REPORT_COLUMNS = ('Status', 'Project', 'Folder', 'Design', 'Files', 'Reason and next step')
# (hub, project, folder, design, version, thumbnail shape; None: the design failed)
REPORT_DESIGNS = (
    ('My Hub', 'Desk Lamp', '', 'Lamp arm', 5, 'arm'),
    ('My Hub', 'Robot Arm', 'Brackets', 'Base plate', 3, 'plate'),
    ('My Hub', 'Robot Arm', 'Brackets', 'Motor mount', 2, 'mount'),
    ('My Hub', 'Robot Arm', 'Gripper', 'Gearbox housing', 4, None),
    ('My Hub', 'Robot Arm', 'Wiring', 'Cable clip', 1, 'clip'),
    ('Makerspace', 'Go-kart', 'Frame', 'Axle spacer', 2, 'spacer'),
    ('Makerspace', 'Go-kart', 'Frame', 'Wheel hub', 6, 'wheel'),
)

# Flat made-up parts for the thumbnails, in a 64 by 64 box.
PART, SIDE, HOLE = '#9fb3c8', '#6f87a0', '#eef1f5'
SHAPES = {
    'arm': (f'<path d="M14,50 L28,22 L50,14" fill="none" stroke="{SIDE}" stroke-width="7" stroke-linecap="round"/>'
            f'<circle cx="28" cy="22" r="6" fill="{PART}"/><rect x="6" y="48" width="22" height="8" rx="2" fill="{PART}"/>'),
    'plate': (f'<path d="M8,28 L36,14 L58,28 L30,44 Z" fill="{PART}"/><path d="M8,28 L30,44 v7 L8,35 Z" fill="{SIDE}"/>'
              f'<path d="M30,44 L58,28 v7 L30,51 Z" fill="#829ab3"/><ellipse cx="33" cy="28" rx="7" ry="4" fill="{HOLE}"/>'),
    'mount': (f'<path d="M12,10 h14 v32 h26 v12 H12 Z" fill="{PART}"/><path d="M26,24 L44,42 H26 Z" fill="{SIDE}"/>'
              f'<circle cx="19" cy="21" r="4" fill="{HOLE}"/><circle cx="41" cy="48" r="3" fill="{HOLE}"/>'),
    'clip': (f'<path d="M20,50 V30 a14,14 0 1 1 28,0 V38" fill="none" stroke="{PART}" stroke-width="8"/>'
             f'<rect x="8" y="48" width="30" height="8" rx="2" fill="{SIDE}"/>'),
    'spacer': (f'<path d="M16,20 v24 a16,7 0 0 0 32,0 V20 Z" fill="{SIDE}"/>'
               f'<ellipse cx="32" cy="20" rx="16" ry="7" fill="{PART}"/><ellipse cx="32" cy="20" rx="7" ry="3" fill="{HOLE}"/>'),
    'wheel': (f'<circle cx="32" cy="32" r="25" fill="{PART}"/><circle cx="32" cy="32" r="9" fill="{SIDE}"/>'
              f'<circle cx="32" cy="32" r="3" fill="{HOLE}"/>'
              + ''.join(f'<circle cx="{x}" cy="{y}" r="4" fill="{HOLE}"/>'
                        for x, y in ((32, 15), (49, 32), (32, 49), (15, 32)))),
}


def report_manifest():
    entries = []
    for hub, project, folder, name, version, shape in REPORT_DESIGNS:
        entry = dict(status='done' if shape else 'failed', hub=hub, project=project,
                     path=folder.split('/') if folder else [], name=name, version=version)
        if shape:
            stem = '/'.join(part for part in (hub, project, folder, '%s v%d' % (name, version)) if part)
            entry['files'] = [dict(path=stem + '.f3d', role='archive'), dict(path=stem + '.step', role='step')]
            entry['thumbnail'] = dict(path=stem + '.png')
        else:
            entry['error'] = SUMMARY_MANIFEST['entries'][0]['error']
        entries.append(entry)
    return dict(entries=entries)


def package():
    """The add-in's package (report.py and settings.py need no Fusion)."""
    if str(PACKAGE) not in sys.path:
        sys.path.insert(0, str(PACKAGE))


def summary_data():
    """What the results page shows, from the add-in's own code."""
    package()
    from fusion_bulk_export import report
    return report.summary(SUMMARY_COUNTS, {}, SUMMARY_MANIFEST, OUTPUT, OUTPUT + '/index.html')


def folder_note():
    package()
    from fusion_bulk_export import settings
    return settings.folder_note(dict(state='continues', done=DONE_BEFORE))


def text(x, y, value, size=12, fill=INK, weight=400, anchor='start', italic=False):
    style = ' font-style="italic"' if italic else ''
    return (f'<text x="{x}" y="{y}" font-family="{FONT}" font-size="{size}" font-weight="{weight}" '
            f'fill="{fill}" text-anchor="{anchor}"{style}>{escape(value)}</text>')


def wrap(value, width, size):
    """Lines of value that fit width pixels (a generous estimate of Noto Sans widths)."""
    limit = max(int(width / (size * 0.52)), 8)
    lines, line = [], ''
    for word in value.split(' '):
        if line and len(line) + 1 + len(word) > limit:
            lines.append(line)
            line = word
        else:
            line = (line + ' ' + word) if line else word
    lines.append(line)
    return lines


def button(x, y, w, label, primary=False):
    fill, ink, stroke = (TICK, '#ffffff', TICK) if primary else ('#ffffff', INK, LINE)
    return (f'<rect x="{x}" y="{y}" width="{w}" height="26" rx="4" fill="{fill}" stroke="{stroke}"/>'
            + text(x + w / 2, y + 17.5, label, 12, ink, 600 if primary else 400, 'middle'))


def frame(x, y, w, h, title):
    """A Fusion-style dialog: title bar with the add-in's cube, body."""
    return (f'<rect x="{x + 3}" y="{y + 6}" width="{w}" height="{h}" rx="8" fill="#000" opacity="0.35"/>'
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{DIALOG}" stroke="{LINE}"/>'
            f'<path d="M{x},{y + 8} a8,8 0 0 1 8,-8 h{w - 16} a8,8 0 0 1 8,8 v26 h-{w} z" fill="{HEADER}"/>'
            f'<path d="M{x},{y + 34} h{w}" stroke="{LINE}"/>'
            f'<path d="M{x + 16},{y + 11} l7,3.5 l-7,3.5 l-7,-3.5 z" fill="#f6b26b"/>'
            f'<path d="M{x + 9},{y + 14.5} l7,3.5 v7 l-7,-3.5 z" fill="#d9731a"/>'
            f'<path d="M{x + 23},{y + 14.5} l-7,3.5 v7 l7,-3.5 z" fill="#b85f12"/>'
            + text(x + 32, y + 22, title, 12, INK, 700)
            + text(x + w - 16, y + 22, '×', 16, MUTED, 400, 'middle'))


def caret(x, y, opened, fill=MUTED):
    """The tree's open (pointing down) or closed (pointing right) marker, centered on (x, y)."""
    if opened:
        return f'<path d="M{x - 4},{y - 2} h8 l-4,5 z" fill="{fill}"/>'
    return f'<path d="M{x - 2},{y - 4} v8 l5,-4 z" fill="{fill}"/>'


def checkbox(x, y, state):
    out = [f'<rect x="{x}" y="{y}" width="12" height="12" rx="3" fill="{TICK if state == 1 else "none"}" '
           f'stroke="{TICK if state else BOX}" stroke-width="1.5"/>']
    if state == 1:
        out.append(f'<path d="M{x + 3},{y + 6.2} l2.4,2.4 l4.2,-5" fill="none" stroke="#fff" stroke-width="2" '
                   'stroke-linecap="round" stroke-linejoin="round"/>')
    elif state == 2:
        out.append(f'<rect x="{x + 2.5}" y="{y + 5}" width="7" height="2" fill="{TICK}"/>')
    return ''.join(out)


def icon(x, y, kind):
    if kind == 'hub':
        return f'<circle cx="{x + 6}" cy="{y + 6}" r="6" fill="#6b7480"/>'
    if kind == 'project':
        return f'<rect x="{x}" y="{y}" width="14" height="12" rx="2" fill="{ACCENT}"/>'
    return (f'<path d="M{x},{y + 1.8} h5.6 l1.4,1.8 h7 v8.4 h-14 z" fill="#c9a23f"/>')


def tree_rows(x, y, w):
    out, row_h = [], 24
    for index, (depth, kind, state, opened, name, files, exported) in enumerate(TREE):
        top = y + index * row_h
        left = x + 4 + depth * 16
        if index == FOCUSED:
            out.append(f'<rect x="{x + 1}" y="{top + 1}" width="{w - 2}" height="{row_h - 2}" rx="4" fill="none" '
                       f'stroke="{TICK}" stroke-width="2"/>')
        out.append(caret(left + 7, top + 12, opened))
        out.append(checkbox(left + 20, top + 6, state))
        out.append(icon(left + 38, top + 6, kind))
        out.append(text(left + 58, top + 16, name, 12))
        after = left + 58 + len(name) * 7.0 + 8
        if files is not None:
            label = '%d files' % files
            out.append(text(after, top + 16, label, 12, MUTED))
            after += len(label) * 6.6 + 8
        if exported:
            out.append(text(after, top + 16, '%d exported' % exported, 11, GOOD))
    return ''.join(out), len(TREE) * row_h


def dialog_svg():
    width, height = 820, 640
    x, y, w = 150, 28, 520
    label_w = 236                  # Fusion sizes the label column to its longest label
    cx = x + 16 + label_w          # where controls start
    cw = w - 16 - label_w - 16     # control width
    parts = []
    body = y + 34 + 14
    parts.append(text(x + 16, body + 10, VERSION, 11, MUTED))
    row = body + 24
    parts.append(text(x + 16, row + 17, SAVE_TO, 12, MUTED))
    parts.append(button(cx, row, 86, BROWSE))
    row += 34
    parts.append(text(x + 16, row + 12, OUTPUT, 12))
    row += 22
    parts.append(text(x + 16, row + 12, folder_note(), 12, MUTED))
    row += 26
    parts.append(text(x + 16, row + 12, STEP, 12, MUTED))
    parts.append(checkbox(cx, row + 2, 1))
    row += 26
    # The drop-down of checkboxes for the optional formats, none chosen (the default).
    parts.append(text(x + 16, row + 17, DESIGN_FORMATS, 12, MUTED))
    parts.append(f'<rect x="{cx}" y="{row}" width="{cw}" height="26" rx="3" fill="{FIELD}" stroke="{LINE}"/>')
    parts.append(text(cx + 8, row + 17, DESIGN_FORMATS_NONE, 12, MUTED))
    parts.append(caret(cx + cw - 14, row + 13, True))
    row += 32
    for label, ticked in ((OTHER_FILES, 1), (DRAWINGS, 1), (TOOL_LIBRARIES, 1)):
        parts.append(text(x + 16, row + 12, label, 12, MUTED))
        parts.append(checkbox(cx, row + 2, ticked))
        row += 26
    parts.append(text(x + 16, row + 12, TOOL_LIBRARIES_NOTE, 12, MUTED))
    row += 26
    parts.append(text(x + 16, row + 12, F3Z, 12, MUTED))
    parts.append(checkbox(cx, row + 2, 0))
    row += 26
    parts.append(text(x + 16, row + 12, F3Z_NOTE, 12, MUTED))
    row += 26
    row += 4
    parts.append(text(x + 16, row + 17, OLDER, 12, MUTED))
    parts.append(f'<rect x="{cx}" y="{row}" width="{cw}" height="26" rx="3" fill="{FIELD}" stroke="{LINE}"/>')
    parts.append(text(cx + 8, row + 17, OLDER_CHOICE, 12))
    parts.append(caret(cx + cw - 14, row + 13, True))
    row += 32
    parts.append(text(x + 16, row + 12, RECENT_FIRST, 12, MUTED))
    parts.append(checkbox(cx, row + 2, 0))
    row += 26
    parts.append(text(x + 16, row + 17, VERSIONS, 12, MUTED))
    parts.append(f'<rect x="{cx}" y="{row}" width="{cw}" height="26" rx="3" fill="{FIELD}" stroke="{LINE}"/>')
    parts.append(text(cx + 8, row + 17, VERSIONS_CHOICE, 12))
    parts.append(caret(cx + cw - 14, row + 13, True))
    row += 32
    parts.append(text(x + 16, row + 17, EXPORT_LABEL, 12, MUTED))
    parts.append(f'<rect x="{cx}" y="{row}" width="{cw}" height="26" rx="3" fill="{FIELD}" stroke="{LINE}"/>')
    parts.append(text(cx + 8, row + 17, CHOOSE, 12))
    parts.append(caret(cx + cw - 14, row + 13, True))
    row += 36
    whole = sum(1 for value in CHOSEN.values() if value is None)
    folders = sum(len(value) for value in CHOSEN.values() if value is not None)
    package()
    from fusion_bulk_export.words import plural
    chosen = '%s and %s chosen.' % (plural(whole, 'whole project'), plural(folders, 'folder'))
    parts.append(text(x + 16, row + 12, chosen, 12, MUTED))
    row += 26
    # The tree page (an HTML input across the whole dialog), last.
    tx, tw = x + 12, w - 24
    hint = wrap(TREE_HINT, tw - 8, 12)
    for index, line in enumerate(hint):
        parts.append(text(tx + 4, row + 12 + index * 16, line, 12, MUTED))
    row += len(hint) * 16 + 6
    parts.append(f'<rect x="{tx + 4}" y="{row}" width="{tw - 8}" height="24" rx="4" fill="{FIELD}" stroke="{LINE}"/>')
    parts.append(text(tx + 12, row + 16, FILTER, 12, '#8d97a4'))
    row += 32
    rows, rows_h = tree_rows(tx, row, tw)
    parts.append(rows)
    row += rows_h + 8
    parts.append(f'<path d="M{x},{row} h{w}" stroke="{LINE}"/>')
    parts.append(button(x + w - 16 - 80 - 8 - 80, row + 12, 80, OK_BUTTON, primary=True))
    parts.append(button(x + w - 16 - 80, row + 12, 80, 'Cancel'))
    h = row + 50 - y
    height = y + h + 34
    return svg(width, height, frame(x, y, w, h, 'Fusion Bulk Export') + ''.join(parts))


def progress_svg():
    width = 1140
    parts = []
    # Progress dialog.
    x, y, w = 40, 40, 420
    lines = PROGRESS_TEXT.split('\n')
    body = y + 34 + 18
    inner = []
    for index, line in enumerate(lines):
        inner.append(text(x + 18, body + 12 + index * 18, line, 12, INK if index == 0 else MUTED))
    bar_y = body + len(lines) * 18 + 14
    done = (PROGRESS_STATE['folder_item'] - 1) / float(PROGRESS_STATE['folder_files'])
    inner.append(f'<rect x="{x + 18}" y="{bar_y}" width="{w - 36}" height="10" rx="5" fill="{HEADER}" stroke="{LINE}"/>')
    inner.append(f'<rect x="{x + 18}" y="{bar_y}" width="{(w - 36) * done:.0f}" height="10" rx="5" fill="{TICK}"/>')
    inner.append(button(x + w - 18 - 80, bar_y + 26, 80, 'Cancel'))
    h = bar_y + 26 + 26 + 18 - y
    parts.append(frame(x, y, w, h, 'Fusion Bulk Export') + ''.join(inner))
    # The results dialog: the page (ui/summary.html) across the dialog, Close below it.
    sx, sy, sw = 500, 40, 600
    data = summary_data()
    inner = []
    px, pw = sx + 18, sw - 36
    line_y = sy + 34 + 30
    inner.append(text(px, line_y, data['headline'], 15, GOOD, 600))
    line_y += 14
    # Counts: label and number pairs in columns at least 170 wide, as the page's grid.
    columns = max(int((pw + 18) // (170 + 18)), 1)
    cell = (pw - 18 * (columns - 1)) / columns
    for index, (label, value) in enumerate(data['rows']):
        cx = px + (index % columns) * (cell + 18)
        cy = line_y + (index // columns) * 22
        inner.append(text(cx, cy + 14, label, 12, MUTED))
        inner.append(text(cx + cell, cy + 14, str(value), 12, BAD if label == 'Failed' else INK, 600, 'end'))
        inner.append(f'<path d="M{cx:.0f},{cy + 20} h{cell:.0f}" stroke="{LINE}"/>')
    line_y += ((len(data['rows']) + columns - 1) // columns) * 22 + 14
    for failure in data['failures']:
        name = failure['name'] + ':'
        inner.append(text(px, line_y + 12, name, 12, INK, 600))
        offset = len(name) * 7.0 + 6
        for number, part in enumerate(wrap(failure['reason'], pw - offset, 12)):
            inner.append(text(px + offset, line_y + 12 + number * 17, part, 12, MUTED))
            line_y += 17 if number else 0
        line_y += 19
    if data['more']:
        inner.append(text(px, line_y + 12, 'and %d more in the report' % data['more'], 12, MUTED))
        line_y += 19
    if data['retry']:
        inner.append(text(px, line_y + 12, data['retry'], 12, INK, 600))
        line_y += 19
    for note in data['notes']:
        inner.append(text(px, line_y + 12, note, 12, MUTED))
        line_y += 19
    line_y += 6
    inner.append(text(px, line_y + 12, SAVED_IN, 12, MUTED))
    line_y += 18
    inner.append(f'<rect x="{px}" y="{line_y}" width="{pw}" height="24" rx="4" fill="{FIELD}" stroke="{LINE}"/>')
    inner.append(f'<text x="{px + 8}" y="{line_y + 16}" font-family="Menlo, Consolas, monospace" font-size="11" '
                 f'fill="{INK}">{escape(OUTPUT)}</text>')
    line_y += 36
    left = px
    for label in PAGE_BUTTONS:
        inner.append(button(left, line_y, 100, label))
        left += 108
    line_y += 26 + 18
    inner.append(f'<path d="M{sx},{line_y} h{sw}" stroke="{LINE}"/>')
    inner.append(button(sx + sw - 16 - 80, line_y + 12, 80, CLOSE, primary=True))
    sh = line_y + 50 - sy
    parts.append(frame(sx, sy, sw, sh, RESULTS_TITLE) + ''.join(inner))
    height = max(y + h, sy + sh) + 40
    return svg(width, height, ''.join(parts))


def report_svg():
    package()
    from fusion_bulk_export import report
    manifest = report_manifest()
    run_info = dict(finished=REPORT_FINISHED)
    shapes = {design[3]: design[5] for design in REPORT_DESIGNS}
    # The page's light colors (report.STYLE).
    paper, rule, link = '#ffffff', '#d8dee4', '#0a5fb4'
    width, x, y, w = 1140, 30, 30, 1080
    px, table_w = x + 24, w - 48
    edges = (0, 90, 206, 298, 528, 628, table_w)  # the columns' left edges, then the right edge
    top = y + 34
    parts = [text(px, top + 34, REPORT_TITLE, 20, INK, 700),
             text(px, top + 55, REPORT_LAST_RUN % REPORT_FINISHED, 12, MUTED),
             text(px, top + 88, report.summary(REPORT_COUNTS, run_info, manifest, '')['headline'], 16, INK, 700)]
    # The seven counts, wrapped as the page's spans are.
    left, line_y = px, top + 112
    for label, key in REPORT_COUNT_LABELS:
        value = '%s: %d' % (label, REPORT_COUNTS.get(key, 0))
        needed = int(len(value) * 6.5)
        if left + needed > px + table_w:
            left, line_y = px, line_y + 20
        parts.append(text(left, line_y, value, 12, INK))
        left += needed + 22
    parts.append(text(px, line_y + 24, REPORT_TOTALS, 12, MUTED))
    parts.append(text(px, line_y + 58, REPORT_HEADING, 16, INK, 700))
    row_y = line_y + 70
    for index, label in enumerate(REPORT_COLUMNS):
        parts.append(text(px + edges[index] + 8, row_y + 18, label, 12, MUTED, 600))
    row_y += 28
    parts.append(f'<path d="M{px},{row_y} h{table_w}" stroke="{rule}"/>')
    for row in report.items(manifest, run_info):
        at = [px + edge + 8 for edge in edges[:-1]]
        reason = []
        for value, fill in ((row['reason'], INK), (row['next_step'], MUTED)):
            if value:
                reason += [(line, fill) for line in wrap(value, edges[6] - edges[5] - 12, 12)]
        height = max(78 if row['thumbnail'] else 34, 16 + 17 * len(reason))
        done = row['status'] == 'done'
        parts.append(text(at[0], row_y + 20, report.LABEL[row['status']], 12, GOOD if done else BAD,
                          400 if done else 600))
        parts.append(text(at[1], row_y + 20, row['project'], 12, INK))
        parts.append(text(at[1], row_y + 37, row['hub'], 12, MUTED))
        if row['folder']:
            parts.append(text(at[2], row_y + 20, row['folder'], 12, INK))
        name_x = at[3]
        if row['thumbnail']:
            parts.append(f'<g transform="translate({name_x},{row_y + 7})"><rect width="64" height="64" rx="3" '
                         f'fill="{HOLE}"/>{SHAPES[shapes[row["name"]]]}</g>')
            name_x += 72
        parts.append(text(name_x, row_y + 20, '%s v%s' % (row['name'], row['version']), 12, INK))
        file_x = at[4]
        for role in row['roles']:
            label = report.ROLE_LABEL[role]
            parts.append(text(file_x, row_y + 20, label, 12, link))
            parts.append(f'<path d="M{file_x},{row_y + 23} h{len(label) * 7.4:.0f}" stroke="{link}"/>')
            file_x += int(len(label) * 7.4) + 10
        for number, (line, fill) in enumerate(reason):
            parts.append(text(at[5], row_y + 20 + number * 17, line, 12, fill))
        row_y += height
        parts.append(f'<path d="M{px},{row_y} h{table_w}" stroke="{rule}"/>')
    h = row_y + 24 - y
    # A plain browser window around the page.
    window = (f'<rect x="{x + 3}" y="{y + 6}" width="{w}" height="{h}" rx="8" fill="#000" opacity="0.35"/>'
              f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{paper}" stroke="{LINE}"/>'
              f'<path d="M{x},{y + 8} a8,8 0 0 1 8,-8 h{w - 16} a8,8 0 0 1 8,8 v26 h-{w} z" fill="{HEADER}"/>'
              + ''.join(f'<circle cx="{x + 18 + n * 16}" cy="{y + 17}" r="5" fill="{LINE}"/>' for n in range(3))
              + text(x + 72, y + 22, REPORT_FILE, 12, INK, 700))
    return svg(width, y + h + 30, window + ''.join(parts))


def svg(width, height, content):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}">\n'
            f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{BACK}"/>'
            f'<stop offset="1" stop-color="{BACK2}"/></linearGradient></defs>\n'
            f'<rect width="{width}" height="{height}" rx="12" fill="url(#g)"/>\n{content}\n</svg>\n')


SCREENS = {'dialog': dialog_svg, 'progress': progress_svg, 'report': report_svg}


def main():
    try:
        import cairosvg
    except ImportError:
        cairosvg = None
    for name, draw in SCREENS.items():
        drawing = draw()
        (HERE / (name + '.svg')).write_text(drawing, encoding='utf-8')
        if cairosvg:
            # Twice the size, so the text stays sharp on high-density screens.
            cairosvg.svg2png(bytestring=drawing.encode('utf-8'), write_to=str(HERE / (name + '.png')), scale=2)
        print(name, 'png' if cairosvg else 'svg only')


if __name__ == '__main__':
    main()
