"""The human side of an export folder: index.html and index.csv, the end-of-run summary, and
opening the folder or report in the system's file browser.

index.html is self-contained (inline style and script, no network), readable in light and dark
mode and works when opened straight from disk: every item with its status, links to its files
(relative to the folder) and, for failures (listed first), the reason plus what to do next. The
designs can also be seen as a grid of pictures; without JavaScript the page shows the list only.
"""
import csv
import html
import io
import os
import subprocess
import sys
from urllib.parse import quote

from . import hand, toollibs
from .checks import bundle_info, entry_step, file_role, inserted_designs, inserted_note
from .core import (disk_full, ARCHIVE_NOT_REQUESTED, ARCHIVE_OFF, ARCHIVE_OFF_NOTE, LEGACY_NATIVE_REASON,
                   LINKS_UNREADABLE, LOW_MEMORY_NOTE, MOVED, OLDER_FOLDER, REMOVED, STEP_FAILED,
                   STEP_OFF, STEP_NOT_REQUESTED, STEP_OFF_NOTE, VERSION, was_canceled)
from .gaps import FOLDER, ITEMS, UPLOADS, earlier_gaps, gap_counts
from .names import HAND_PAGE, long_path
from .words import earlier_line, form, plural, join_list, step_line, stall_line, slow_steps, uploads_left_out, \
    versions_unlisted_line

ORDER = {'crashed': 0, 'failed': 0, 'unreadable': 1, 'skipped': 2, 'unsupported': 3, 'warning': 4, 'done': 5}
LABEL = {'crashed': 'Fusion closed', 'failed': 'Failed', 'unreadable': 'Not read', 'skipped': 'Skipped', 'unsupported': 'Not supported',
         'done': 'Exported'}
# Files Fusion's API cannot export (electronics): neither failures nor left out by the
# user, so they are counted and named apart from both.
UNSUPPORTED_NEXT = 'To keep a copy, open it in Fusion and use File > Export.'
DRAWING_NEXT = 'To keep a copy, open the drawing in Fusion and use File > Export (PDF).'
ELECTRONICS_NEXT = 'To export it, turn on Electronics (--electronics), then export again.'
ELECTRONICS_OLD_NEXT = 'Update Fusion to the May 2026 release or later, then export again.'


def unsupported_text(count):
    """'7 files can't be exported by an add-in (electronics)'."""
    return "%s can't be exported by an add-in (electronics)" % plural(count, 'file')


def unsupported_note(count):
    """The summary's line for them: not failures, and where they are listed."""
    return '%s. %s not %s; the report lists %s.' % (
        unsupported_text(count), 'It is' if count == 1 else 'They are', form(count, 'a failure', 'failures'),
        form(count, 'it', 'them'))
LINKS_OUT_OF_DATE = ('Some of its links are out of date: a linked design has a newer version than this design '
                     'uses. The export holds the versions it uses; open it in Fusion and update its links '
                     'if you want the newer ones.')
# The file roles of a design (checks.file_role). The experimental copy with linked parts exists only
# in folders exported with the testing switch core.LINKED_COPIES_ENV on.
ROLE_LABEL = {'details_json': 'Details JSON', 'details_html': 'Details HTML', **{f: f.upper() for f in ('iges', 'sat', 'smt', 'stl', '3mf', 'obj', 'usd')}, 'obj_material': 'MTL', 'dxf': 'DXF', 'dwg': 'DWG', 'pdf': 'PDF', 'brd': 'BRD', 'sch': 'SCH', 'lbr': 'LBR', 'thumbnail': 'Picture', 'archive': 'F3D', 'step': 'STEP', 'archive_with_linked_parts': 'F3D with linked parts (experimental)',
              'f3z_bundle': 'F3Z'}
def formats_note(entry):
    """Which optional formats were not saved for a design, and why, or None."""
    parts = ['%s: %s' % (fmt.upper(), reason) for fmt, reason in sorted((entry.get('format_errors') or {}).items())]
    parts += ['%s: this Fusion has no %s export' % (fmt.upper(), fmt.upper()) for fmt in entry.get('unavailable_formats') or []]
    if not parts:
        return None
    return 'Not saved as ' + '; '.join(parts)


ACCOUNT_CHANGED_NOTE = ("This design's version or date in the Fusion account changed while it was exported "
                        "with its linked parts; the export stopped. Check its version history in Fusion.")


Y_UP = 'Y up'  # shown beside a design made Y-up (index.html); Z up, the usual, is not shown
STEP_RETRIED = 'Its STEP file is tried again on the next export into this folder.'
WARNING_STEP = ('The .f3d archive is the complete copy; open the design in Fusion if you need the STEP '
                'to hold every body.')


def next_step(status, error):
    """What the user can do about an item, in a few words."""
    text = (error or '').lower()
    if status == 'done':
        return ''
    if status == 'crashed':
        if 'electronics' in text:
            return 'To try this file again, use "Retry electronics that closed Fusion" (--retry-electronics).'
        return 'To try this drawing again, use "Retry drawings that closed Fusion" (--retry-drawings).'
    if status == 'unsupported':
        if 'may 2026' in text:
            return ELECTRONICS_OLD_NEXT
        if 'electronics option' in text:
            return ELECTRONICS_NEXT
        return DRAWING_NEXT if 'drawing' in text else UNSUPPORTED_NEXT
    if status == 'skipped':
        if 'not a fusion design' in text:
            return 'Not saved: only designs were exported. Check "Also save other files" to save it.'
        if 'no fusion design' in text or 'not a fusion document' in text:
            return 'Nothing to do: not a 3D design.'
        if 'unsaved changes' in text or 'close it' in text:
            return 'Save or close it in Fusion, then export again.'
        if 'cannot export this file type' in text or 'offers no export' in text:
            return 'If you need it, open it in Fusion and export or download it by hand.'
        if 'download' in text or 'not saved' in text:
            return 'Export again to retry; if it is skipped again, download it from Fusion by hand.'
        return 'Nothing to do unless you need this file; open it in Fusion to check it.'
    if status == 'unreadable':
        return 'Check you can open this folder in Fusion, then export again.'
    if 'unsaved changes' in text or 'close it' in text or 'close this' in text:
        return 'Save or close this design in Fusion, then export again.'
    if 'disk is full' in text or 'no space' in text:
        return 'Free some disk space, then export again.'
    if text.startswith('fusion closed'):
        if 'left out' in text:
            return ('Export it in Fusion with File > Export, or try it again with "Retry designs and drawings that '
                    'closed Fusion" (--retry-drawings).')
        return 'Export again: it is tried again after everything else.'
    if 'linked design is missing' in text:
        return ('Open the design in Fusion and fix its links (a linked design was deleted, moved, or cannot be '
                'read), then export again. The linked designs themselves are exported in their own right.')
    return 'Export again to retry; if it keeps failing, open the design in Fusion to check it.'


ITEMS_STEP = 'Export again to try them; if they stay unreadable, check you can open them in Fusion.'
NOT_COMPLETE = 'Finished, but some items could not be read'


def left_out_items(run_info):
    """For each folder with single items left out in the last run, how many."""
    problems = (run_info or {}).get('discovery_errors')
    return [problem['items'] for problem in problems if isinstance(problem, dict) and problem.get('items')] \
        if isinstance(problems, list) else []


def unreadable_notes(run_info):
    """What the last run could not read, a line each: whole folders, and single items left out of
    folders that could be read. The result file of a run has only the number of places."""
    problems = (run_info or {}).get('discovery_errors') or 0
    left_out = left_out_items(run_info)
    whole, notes = toollibs.count_of(problems) - len(left_out), []
    if whole:
        notes.append('%s could not be read.' % plural(whole, 'folder'))
    if left_out:
        notes.append('%s could not be read and %s left out.' % (
            plural(sum(left_out), 'item'), form(sum(left_out), 'was')))
    return notes


EARLIER_NOTE = 'From an earlier export; no later one has looked at this place again.'


def earlier_problem(record):
    """A record of the manifest's earlier_gaps as items() shows it: its name, reason, and next step."""
    counted = [plural(record[part], word) for part, word in ((ITEMS, 'item'), (UPLOADS, 'design')) if record.get(part)]
    reasons = [record['error']] if record.get('error') else []
    if record.get(UPLOADS):
        reasons.append('%s still being uploaded by Fusion.' % ' '.join(
            (plural(record[UPLOADS], 'design'), form(record[UPLOADS], 'was'))))
    path = record.get('path') or []
    return dict(record, name='(%s)' % join_list((['folder'] if record.get(FOLDER) else []) + counted),
                error=' '.join(reasons), next_step='Export this %s again.' % (
                    'folder or its project' if len(path) > 2 else 'project' if len(path) == 2
                    else 'account, with no project chosen,'))


def items(manifest, run_info=None, assemblies=None):
    """One dict per manifest entry plus one per unreadable folder, failures first. A folder an
    earlier run missed has earlier=True: it is in none of the last run's counts. Older versions
    moved or deleted on purpose (status "moved" or "removed") are not items: older_versions()
    lists them."""
    result = []
    if assemblies is None:
        assemblies = inserted_designs(manifest)
    assemblies = {id(item['entry']): item['inserted'] for item in assemblies}
    for position, entry in enumerate(manifest.get('entries', [])):
        status = shown_status(entry)
        if status in (REMOVED, MOVED):
            continue
        files = [f.get('path') for f in entry.get('files', []) if f.get('path')]
        roles = [file_role(f) for f in entry.get('files', []) if f.get('path')]
        step = entry_step(entry) if status == 'done' else dict(warnings=[], note=None)
        warnings = step['warnings']
        picture = (entry.get('thumbnail') or next((f for f in entry.get('files', []) if f.get('role') == 'thumbnail'), {})).get('path') if status == 'done' else None
        links = entry.get('references')
        bundle = bundle_info(entry)
        result.append(dict(status=status, kind=entry.get('kind') if entry.get('kind') in ('file', 'drawing', 'electronics', VERSION) else 'design',
                           position=position, path=[str(part) for part in entry.get('path') or []],
                           bundle=bundle['path'] if bundle else '',
                           hub=entry.get('hub') or '', project=entry.get('project') or '',
                           folder='/'.join(entry.get('path') or []), name=entry.get('name') or '',
                           version=entry.get('version'), files=files, reason=entry.get('error') or '',
                           next_step=(STEP_RETRIED if status == 'done' and entry.get('step') == STEP_FAILED
                                      else WARNING_STEP if warnings else next_step(status, entry.get('error'))),
                           step_off=status == 'done' and entry.get('step') == STEP_OFF,
                           archive_off=status == 'done' and entry.get('archive') == ARCHIVE_OFF,
                           warnings=warnings, step_note=step['note'] or '',
                           format_problems=(formats_note(entry) or '') if status == 'done' else '',
                           note='; '.join(filter(None, (move_note(entry),
                                                     step['note'], formats_note(entry) if status == 'done' else None,
                                                     entry.get('covered') if status == 'done' else None))),
                           thumbnail=picture or '',
                           has_links=entry.get('has_references'), links=len(links) if links else 0,
                           links_out_of_date=bool(entry.get('references_out_of_date')),
                           links_unreadable=bool(entry.get('references_unreadable')),
                           fusion_error=entry.get('fusion_error') or '', slow_seconds=entry.get('slow_seconds'),
                           step_seconds=entry.get('step_seconds'),
                           roles=roles, account_changed=bool(entry.get('account_changed')),
                           kept=older_kept_text(entry), inserted=assemblies.get(id(entry)) or [],
                           f3z=bundle_text(entry) if status == 'done' else '',
                           up_axis=up_axis_of(entry) if status == 'done' else None))
    problems = (run_info or {}).get('discovery_errors') or []
    # The result file of a run has only their number: no rows then.
    problems = [(problem, False) for problem in (problems if isinstance(problems, list) else [])]
    problems += [(earlier_problem(record), True) for record in earlier_gaps(manifest)]
    for problem, earlier in problems:
        where = list(problem.get('path') or [])
        left_out = problem.get('items') or 0  # single items of this folder, not the folder itself
        result.append(dict(status='unreadable', kind='folder', earlier=earlier, left_out=left_out, hub=where[0] if where else '',
                           project=where[1] if len(where) > 1 else '', folder='/'.join(where[2:]),
                           name=(problem['name'] if earlier else
                                 '(%s)' % plural(left_out, 'item') if left_out else '(folder)'),
                           version=None, files=[], reason=problem.get('error') or '',
                           next_step=(problem['next_step'] if earlier else ITEMS_STEP if left_out
                                      else next_step('unreadable', problem.get('error'))),
                           warnings=[], note=EARLIER_NOTE if earlier else '',
                           thumbnail='', has_links=None, links=0, links_out_of_date=False, links_unreadable=False,
                           fusion_error='', slow_seconds=None, roles=[], account_changed=False, kept='',
                           inserted=[], f3z='', up_axis=None))
    result.sort(key=lambda i: (ORDER.get('warning' if i['warnings'] else i['status'], 9), i['hub'].casefold(),
                               i['project'].casefold(), i['folder'].casefold(), i['name'].casefold()))
    return result


def up_axis_of(entry):
    """An entry's recorded up axis ("y" or "z"); None when unknown (unreadable, or recorded
    before the field existed)."""
    axis = entry.get('up_axis')
    return axis if axis in ('y', 'z') else None


# The report's words for older versions moved or deleted once each design's newest version was
# saved ("Older versions of a design"), by status.
OLDER_WORDS = {
    MOVED: dict(heading='Older versions moved to the %s folder' % OLDER_FOLDER, verb='moved', field='moved',
                files='moved_files', error='move_error',
                note=("Older versions of these designs were moved into the \u201c%s\u201d folder at the top of "
                      "this folder after each design's newest version was saved, under the same folder path. "
                      "Their manifest entries stay, so this list says what went where and when." % OLDER_FOLDER)),
    REMOVED: dict(heading='Deleted older versions', verb='deleted', field='removed', files='removed_files',
                  error='remove_error',
                  note=("Older versions of these designs were deleted from this folder after each design's "
                        "newest version was saved (\u201cOlder versions of a design: Delete\u201d). Their "
                        "manifest entries stay, so this list says what was deleted and when.")),
}


def removed_text(versions, files):
    """'Deleted 2 older versions (5 files).'"""
    return 'Deleted %s (%s).' % (plural(versions, 'older version'), plural(files, 'file'))


def moved_text(versions, files):
    """'Moved 2 older versions (5 files) to Older versions.'"""
    return 'Moved %s (%s) to %s.' % (plural(versions, 'older version'), plural(files, 'file'), OLDER_FOLDER)


def move_error_type(value):
    """Older records include private paths and OS messages; show only known types."""
    return value if value in ('OSError', 'PermissionError', 'FileNotFoundError',
                               'FileExistsError', 'RuntimeError') else 'OSError'


def move_note(entry):
    return '; '.join('Could not %s files (%s); the next run will try again.' %
                     (verb, move_error_type(entry[key]))
                     for key, verb in (('relocate_error', 'move'), ('rename_error', 'rename'))
                     if entry.get(key))


def older_kept_text(entry):
    """Why an older version's files were left in place when they would have been moved or
    deleted, or ''."""
    if entry.get('status') != 'done':
        return ''
    reason = entry.get('kept') or ''
    if entry.get('remove_error'):
        reason = 'kept: could not be deleted (%s)' % entry['remove_error']
    if entry.get('move_error'):
        reason = 'kept: could not be moved (%s)' % entry['move_error']
    if not reason:
        return ''
    return 'Older version %s; a newer version of this design is in the folder.' % reason


def older_versions(manifest, status):
    """The older versions moved (status "moved") or deleted (status "removed"), by name."""
    found = [entry for entry in manifest.get('entries', []) if entry.get('status') == status]
    found.sort(key=lambda e: (str(e.get('project') or '').casefold(), '/'.join(e.get('path') or []).casefold(),
                              str(e.get('name') or '').casefold(), e.get('version') or 0))
    return found


def removed_versions(manifest):
    """The older versions deleted from the folder (entries with status "removed"), by name."""
    return older_versions(manifest, REMOVED)


def older_files(entry, status):
    """An older version's moved or deleted files as text: "a.f3d" or "a.f3d \u2192 Older versions/a.f3d"."""
    out = []
    for info in entry.get(OLDER_WORDS[status]['files']) or []:
        if not info.get('path'):
            continue
        out.append(info['path'] + (' \u2192 ' + info['moved_to'] if info.get('moved_to') else ''))
    return out


def older_html(manifest, status):
    """The collapsed section listing the older versions moved or deleted, or nothing."""
    found = older_versions(manifest, status)
    if not found:
        return []
    words = OLDER_WORDS[status]
    esc = html.escape
    count = sum(len(entry.get(words['files']) or []) for entry in found)
    out = ['<details><summary><h2 style="display:inline">%s (%s, %s)</h2></summary>'
           % (esc(words['heading']), plural(len(found), 'version'), plural(count, 'file')),
           '<p class="muted">%s</p><ul>' % esc(words['note'])]
    for entry in found:
        where = ' / '.join(part for part in (entry.get('project') or '', '/'.join(entry.get('path') or [])) if part)
        paths = older_files(entry, status)
        line = '%s v%s <span class="muted">(%s), %s %s</span>' % (
            esc(str(entry.get('name') or '')), esc(str(entry.get('version'))), esc(where), words['verb'],
            esc(str(entry.get(words['field']) or '')[:10]))
        if paths:
            line += '<br><span class="muted">%s</span>' % esc('; '.join(paths))
        if entry.get(words['error']):
            line += '<br><span class="warn">Not %s: %s</span>' % (words['verb'], esc(entry[words['error']]))
        out.append('<li>%s</li>' % line)
    out.append('</ul></details>')
    return out


def shown_status(entry):
    """An entry's status as reported: a skip of a file type Fusion cannot export, recorded by a
    version before "unsupported" existed, is reported as unsupported too."""
    status = entry.get('status')
    if status == 'skipped' and entry.get('kind') == 'file' and str(entry.get('error') or '').startswith(
            LEGACY_NATIVE_REASON):
        return 'unsupported'
    return status


def unsupported_count(manifest):
    """How many files in the folder Fusion's API cannot export."""
    return sum(1 for entry in manifest.get('entries', []) if shown_status(entry) == 'unsupported')


def link(path):
    """A relative URL for a manifest file path (forward slashes), safe for any name."""
    return '/'.join(quote(part) for part in path.split('/'))


STYLE = '''
:root { color-scheme: light dark; --bg: #fff; --text: #1f2328; --muted: #5d6670; --line: #d8dee4;
  --bad: #b42318; --warn: #8a5a00; --good: #1a7f37; --link: #0a5fb4; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #16181c; --text: #e3e6ea; --muted: #9aa4b1; --line: #343a42;
    --bad: #ff8178; --warn: #e3b341; --good: #56d364; --link: #79b8ff; } }
body { background: var(--bg); color: var(--text); margin: 24px;
  font: 14px/1.45 -apple-system, "Segoe UI", "Helvetica Neue", Arial, sans-serif; }
h1 { font-size: 20px; margin: 0 0 4px; } h2 { font-size: 16px; margin: 24px 0 8px; }
.muted { color: var(--muted); } a { color: var(--link); }
.counts span { display: inline-block; margin: 8px 16px 0 0; }
table { border-collapse: collapse; width: 100%; } th, td { text-align: left; vertical-align: top;
  padding: 6px 8px; border-bottom: 1px solid var(--line); } th { color: var(--muted); font-weight: 600; }
.failed, .unreadable { color: var(--bad); font-weight: 600; } .skipped { color: var(--warn); }
.unsupported { color: var(--muted); } .done { color: var(--good); } img.thumb { width: 64px; height: 64px; object-fit: contain;
  float: left; margin-right: 8px; } .warn { color: var(--warn); } .stop { border-left: 4px solid var(--bad); padding: 4px 12px; }
.views { margin: 0 0 8px; } .views button { font: inherit; color: var(--text); background: var(--bg);
  border: 1px solid var(--line); padding: 4px 14px; cursor: pointer; }
.views button:focus-visible { outline: 2px solid var(--link); outline-offset: 2px; }
.views button[aria-pressed="true"] { background: var(--line); font-weight: 600; }
.group { margin: 0 0 12px; content-visibility: auto; contain-intrinsic-size: auto 480px; }
.group:not([open]) { content-visibility: visible; }
.group summary { cursor: pointer; font-weight: 600; padding: 6px 2px; overflow-wrap: anywhere; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(178px, 1fr)); gap: 12px; padding: 4px 2px; }
.card { border: 1px solid var(--line); border-radius: 6px; padding: 8px; min-width: 0; text-align: center; }
.pic { display: flex; align-items: center; justify-content: center; width: 160px; height: 160px; margin: 0 auto 6px; }
.pic img { width: 160px; height: 160px; object-fit: contain; }
span.pic { border: 1px dashed var(--line); box-sizing: border-box; color: var(--muted); font-weight: 600; }
.name { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; overflow: hidden;
  overflow-wrap: anywhere; line-height: 1.45; max-height: 2.9em; }
.card .failed, .card .skipped, .card .unsupported, .card .warn { font-size: 12px; font-weight: 600; }
'''

# Shows the List | Pictures toggle and remembers the choice. Storage may be blocked (and for pages
# opened from disk some browsers refuse it): every access is guarded and the page starts on List.
VIEW_SCRIPT = '''<script id="view-script">
(function () {
  var bar = document.getElementById('views'), list = document.getElementById('list-view');
  var grid = document.getElementById('picture-view'), key = 'fusion-bulk-export-view';
  function show(view) {
    var pictures = view === 'pictures';
    list.hidden = pictures;
    grid.hidden = !pictures;
    Array.prototype.forEach.call(bar.querySelectorAll('button'), function (button) {
      button.setAttribute('aria-pressed', String((button.getAttribute('data-view') === 'pictures') === pictures));
    });
  }
  bar.addEventListener('click', function (event) {
    var view = event.target.getAttribute('data-view');
    if (!view) return;
    show(view);
    try { window.localStorage.setItem(key, view); } catch (error) {}
  });
  var saved = null;
  try { saved = window.localStorage.getItem(key); } catch (error) {}
  show(saved);
  bar.hidden = false;
}());
</script>'''


def counts_html(counts):
    return ('<div class="counts"><span>Exported now: <b>%d</b></span><span>Already up to date: <b>%d</b></span>'
            '<span>Other files saved: <b>%d</b></span><span>Other files up to date: <b>%d</b></span>'
            '<span>Skipped: <b>%d</b></span><span>Can\'t be exported by an add-in: <b>%d</b></span>'
            '<span>Failed: <b>%d</b></span></div>'
            % (counts.get('exported', 0), counts.get('up_to_date', 0), counts.get('files', 0),
               counts.get('files_up_to_date', 0), counts.get('skipped', 0), counts.get('unsupported', 0),
               counts.get('failed', 0)))


def table_html(rows, heading, column):
    """One table of items (designs, or other files). With heading None, the table only."""
    esc = html.escape
    out = ['%s<table aria-label="%s"><thead><tr><th scope="col">Status</th><th scope="col">Project</th><th scope="col">Folder</th><th scope="col">%s</th>'
           '<th scope="col">Files</th><th scope="col">Reason and next step</th></tr></thead><tbody>'
           % ('' if heading is None else '<h2>%s</h2>' % esc(heading), esc(heading or 'Designs'), esc(column))]
    for row in rows:
        files = file_links(row)
        if row.get('step_off'):
            files += (' ' if files else '') + '<span class="muted">%s</span>' % esc(STEP_NOT_REQUESTED)
        if row.get('archive_off'):
            files += (' ' if files else '') + '<span class="muted">%s</span>' % esc(ARCHIVE_NOT_REQUESTED)
        version = ' v%s' % row['version'] if row['version'] is not None and row['kind'] in ('design', VERSION) else ''
        name = ('Drawing: ' if row['kind'] == 'drawing' else '') + esc(row['name'] + version)
        if row['kind'] == 'file' and row['version'] is not None:
            name += ' <span class="muted">(version %s)</span>' % esc(str(row['version']))
        if row.get('up_axis') == 'y':
            name += ' <span class="muted">%s</span>' % esc(Y_UP)  # Z up is the usual: not shown
        if row['thumbnail']:
            name = ('<img class="thumb" src="%s" alt="" width="64" height="64" loading="lazy" decoding="async">%s'
                    % (esc(link(row['thumbnail'])), name))
        why = esc(row['reason'])
        for warning in row['warnings']:
            why += ('<br>' if why else '') + '<span class="warn">Warning: ' + esc(warning) + '</span>'
        if row.get('format_problems'):
            why += ('<br>' if why else '') + '<span class="warn">Format problem: ' + esc(row['format_problems']) + '</span>'
        note = row.get('note')
        if note:
            why += ('<br>' if why else '') + '<span class="muted">Note: ' + esc(note) + '</span>'
        if row['fusion_error']:
            why += ('<br>' if why else '') + '<span class="muted">Fusion said: ' + esc(row['fusion_error']) + '</span>'
        if row['links_unreadable']:
            text = LINKS_UNREADABLE if row['status'] == 'done' else 'Links to other designs could not be read.'
            why += ('<br>' if why else '') + '<span class="warn">Warning: ' + esc(text) + '</span>'
        if row['links_out_of_date']:
            why += ('<br>' if why else '') + '<span class="muted">Note: ' + esc(LINKS_OUT_OF_DATE) + '</span>'
        if row.get('kept'):
            why += ('<br>' if why else '') + '<span class="muted">Note: ' + esc(row['kept']) + '</span>'
        if row.get('account_changed'):
            why += ('<br>' if why else '') + '<span class="warn">Warning: ' + esc(ACCOUNT_CHANGED_NOTE) + '</span>'
        if row['next_step']:
            why += ('<br>' if why else '') + '<span class="muted">' + esc(row['next_step']) + '</span>'
        label = LABEL.get(row['status'], row['status'] or '')
        if row['status'] == 'done' and row['kind'] == 'file':
            label = 'Saved'
        out.append('<tr><td class="%s">%s</td><td>%s<div class="muted">%s</div></td><td>%s</td><td>%s</td>'
                   '<td>%s</td><td>%s</td></tr>'
                   % (esc(row['status'] or ''), esc(label + (', with a warning' if row['warnings'] else '')),
                      esc(row['project']), esc(row['hub']), esc(row['folder']), name, files, why))
    if not rows:
        out.append('<tr><td colspan="6" class="muted">No items to list.</td></tr>')
    out.append('</tbody></table>')
    return out


def file_links(row):
    """The links to an item's files, labeled as the report labels them."""
    esc = html.escape
    roles = row.get('roles') or [None] * len(row['files'])
    links = []
    for path, role in zip(row['files'], roles):
        label = (ROLE_LABEL[role] if row['kind'] in ('design', 'drawing', 'electronics', VERSION) and role in ROLE_LABEL
                 else path.rsplit('.', 1)[-1].upper() if '.' in path.rsplit('/', 1)[-1] else 'File')
        links.append('<a href="%s" aria-label="%s">%s</a>' % (
            esc(link(path)), esc('%s: %s' % (row['name'], label)), esc(label)))
    return ' '.join(links)


def picture_groups(rows):
    """[((hub, project, folder, ...), rows)] for the designs, in the order the manifest records
    them (the export's order). A hub, project, or folder stays together, ahead of its subfolders,
    when a later run adds to it."""
    first = {}
    groups = {}
    for row in sorted(rows, key=lambda row: row['position']):
        where = (row['hub'], row['project']) + tuple(row['path'])
        for depth in range(1, len(where) + 1):
            first.setdefault(where[:depth], row['position'])
        groups.setdefault(where, []).append(row)
    return sorted(groups.items(), key=lambda group: [first[group[0][:depth]]
                                                    for depth in range(1, len(group[0]) + 1)])


def card_mark(row):
    """A card's status mark, or '' for a design exported cleanly."""
    status = row['status'] or ''
    if status != 'done':
        label = LABEL.get(status, status)
    elif row['warnings'] or row['links_unreadable'] or row['account_changed']:
        status, label = 'warn', 'Warning'
    else:
        return ''
    return '<div class="%s">%s</div>' % (html.escape(status), html.escape(label))


def card_html(row):
    """One design as a card: its picture (or a placeholder), name, status mark, and file links."""
    esc = html.escape
    if row['thumbnail']:
        url = esc(link(row['thumbnail']))
        picture = ('<a class="pic" href="%s"><img src="%s" alt="Open picture" width="160" height="160" '
                   'loading="lazy" decoding="async"></a>' % (url, url))
    else:
        picture = '<span class="pic">F3D</span>'
    name = ('Drawing: ' if row['kind'] == 'drawing' else '') + esc(row['name'] + (' v%s' % row['version'] if row['version'] is not None else ''))
    files = file_links(row)
    if row['bundle']:
        files += (' ' if files else '') + '<a href="%s">%s</a>' % (esc(link(row['bundle'])), ROLE_LABEL['f3z_bundle'])
    return '<div class="card">%s<div class="name" title="%s">%s</div>%s<div>%s</div></div>' % (
        picture, name, name, card_mark(row), files)


def pictures_html(rows):
    """The designs as pictures, grouped under Hub / Project / Folder."""
    out = []
    for where, found in picture_groups(rows):
        title = ' / '.join(part for part in where if part)
        out.append('<details class="group" open><summary>%s</summary><div class="grid">' % html.escape(title))
        out += [card_html(row) for row in found]
        out.append('</div></details>')
    return out


def designs_html(rows, drawings=()):
    """The "Designs" part of the page: the list (designs, then a "Drawings" table when there are
    drawings) and, when there are designs or drawings, the same as pictures, with the toggle
    between them. The toggle stays hidden without JavaScript."""
    drawings = list(drawings)
    pictured = [row for row in list(rows) + drawings if row['kind'] in ('design', 'drawing')]
    if not pictured:
        return table_html(rows, 'Designs', 'Design')
    out = ['<h2>Designs</h2>',
           '<div class="views" id="views" role="group" aria-label="View" hidden>'
           '<button type="button" data-view="list" aria-pressed="true">List</button>'
           '<button type="button" data-view="pictures" aria-pressed="false">Pictures</button></div>',
           '<div id="list-view">']
    out += table_html(rows, None, 'Design')
    if drawings:
        out += table_html(drawings, 'Drawings', 'Drawing')
    out.append('</div>')
    out.append('<div id="picture-view" hidden>')
    out += pictures_html(pictured)
    out.append('</div>')
    out.append(VIEW_SCRIPT)
    return out


def render_html(manifest, run_info, counts, by_hand=()):
    # Reuse these sorted lists in the summary too; rebuilding them repeats both
    # the comparison sorts and every item's display data. Keep them local to this page.
    assemblies = inserted_designs(manifest)
    rows = items(manifest, run_info, assemblies)
    esc = html.escape
    out = ['<!doctype html>', '<html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           '<title>Fusion Bulk Export report</title><style>' + STYLE + '</style></head><body>',
           '<h1>Fusion Bulk Export report</h1>']
    finished = (run_info or {}).get('finished') or ''
    out.append('<div class="muted">Last run finished %s. This page lists everything in this folder\'s '
               'manifest.json.</div>' % esc(finished))
    data = summary(counts or {}, run_info, manifest, '', None, item_rows=rows, assemblies=assemblies)
    out.append('<h2>%s</h2>' % esc(data['headline']))
    # Put recovery before timings and optional-export notes. A stop's prerequisite
    # takes priority over item retry advice (especially an account change).
    from .errors import NEXT_STEP
    stop_action = NEXT_STEP.get((run_info or {}).get('stopped_code'))
    opening = []
    if stop_action:
        opening.append(stop_action)
    elif not (run_info or {}).get('stopped_reason') and not was_canceled(run_info or {}):
        actions = dict.fromkeys(row['next_step'] for row in rows if row['status'] == 'failed')
        if actions:
            opening.append('%s failed to export.' % plural(
                sum(row['status'] == 'failed' for row in rows), 'item'))
            opening.extend(action for action in actions if action)
    unreadable = toollibs.count_of((run_info or {}).get('discovery_errors'))
    unread_notes = unreadable_notes(run_info)
    opening += unread_notes
    whole = unreadable - sum(1 for row in rows if row.get('left_out') and not row['earlier'])
    if whole and not stop_action:
        opening.append('Check you can open these folders in Fusion, then export again.'
                       if whole != 1 else next_step('unreadable', ''))
    if unreadable > whole and not stop_action:
        opening.append(ITEMS_STEP)
    if (run_info or {}).get('unfinished_uploads'):
        opening.append(uploads_left_out(run_info['unfinished_uploads']))
    earlier = earlier_line(gap_counts(earlier_gaps(manifest)))
    if earlier:
        opening.append(earlier)
    step_warnings = sum(bool(row['warnings']) for row in rows)
    if step_warnings:
        opening.append('%s exported with warnings. %s' % (
            plural(step_warnings, 'item'), WARNING_STEP))
    for note in opening:
        out.append('<p class="stop">%s</p>' % esc(note))
    if counts:
        out.append(counts_html(counts))
    timing = step_line((manifest.get('runs') or [run_info or {}])[-1])
    if timing:
        out.append('<p class="muted">%s</p>' % esc(timing))
    pauses = stall_line((manifest.get('runs') or [run_info or {}])[-1])
    if pauses:
        out.append('<p class="muted">%s</p>' % esc(pauses))
    if warned(manifest):
        out.append('<div class="counts"><span>Warnings: <b>%d</b></span></div>' % warned(manifest))
    for note in data['notes']:
        if note not in opening:
            out.append('<p class="muted">%s</p>' % esc(note))
    designs = [row for row in rows if row['kind'] not in ('file', 'drawing', 'electronics', VERSION)]
    versions = [row for row in rows if row['kind'] == VERSION]
    drawings = [row for row in rows if row['kind'] == 'drawing']
    electronics = [row for row in rows if row['kind'] == 'electronics']
    others = [row for row in rows if row['kind'] == 'file']
    totals = {}
    for row in designs:
        if row.get('earlier'):
            continue  # said apart, above
        status = 'left_out' if row.get('left_out') else row['status']
        totals[status] = totals.get(status, 0) + (row.get('left_out') or 1)
    line = ('In this folder: %s exported, %d failed, %d skipped%s'
            % (plural(totals.get('done', 0), 'design'), totals.get('failed', 0), totals.get('skipped', 0),
               ''.join(', %s not read' % plural(totals[key], word) for key, word in
                       (('unreadable', 'folder'), ('left_out', 'item')) if totals.get(key))))
    if versions:
        saved = sum(1 for row in versions if row['status'] == 'done')
        line += '; %s saved, %d not saved' % (plural(saved, 'earlier version'), len(versions) - saved)
    if others:
        saved = sum(1 for row in others if row['status'] == 'done')
        unsupported = sum(1 for row in others if row['status'] == 'unsupported')
        line += '; %s saved, %d not saved' % (plural(saved, 'other file'), len(others) - saved - unsupported)
        if unsupported:
            line += '; ' + unsupported_text(unsupported)
    stale = links_out_of_date(manifest)
    if stale:
        line += '; %d with out-of-date links (a note, not a failure)' % stale
    unread = links_unreadable(manifest)
    if unread:
        line += '; %d whose links could not be read (exported all the same)' % unread
    if assemblies:
        line += '; %s with inserted designs' % plural(len(assemblies), 'assembly')
    out.append('<div class="muted">%s.</div>' % esc(line))
    if (run_info or {}).get('step') is False:
        out.append('<p class="muted">Note: %s</p>' % esc(STEP_OFF_NOTE))
    if (run_info or {}).get('archive') is False:
        out.append('<p class="muted">Note: %s</p>' % esc(ARCHIVE_OFF_NOTE))
    hidden = hidden_note(hidden_left_out(manifest))
    if hidden:
        out.append('<p class="muted">Note: %s</p>' % esc(hidden))
    memory = memory_line(run_info)
    if memory:
        out.append('<div class="muted">%s</div>' % esc(memory))
    if low_memory(run_info):
        out.append('<p class="muted">Note: %s</p>' % esc(LOW_MEMORY_NOTE))
    long_paths = long_path_count(manifest)
    if long_paths:
        out.append('<p class="stop">%s</p>' % esc(long_paths_text(long_paths)))
    if manifest.get('older_layout'):
        out.append('<p class="muted">Note: %s</p>' % esc(OLDER_LAYOUT))
    if by_hand:
        out.append('<p>%s <a href="%s">%s</a></p>' % (esc(' '.join(by_hand)), link(HAND_PAGE), esc(HAND_PAGE)))
    out += slow_html(rows)
    out += assemblies_html(assemblies, manifest, run_info)
    out += designs_html(designs, drawings)
    if electronics:
        out += table_html(electronics, 'Electronics', 'Electronics file')
    if versions:
        out += table_html(versions, 'Earlier versions from your account', 'Design')
    if others:
        out += table_html(others, 'Other files', 'File')
    out += tool_libraries_html(manifest, run_info)
    out += older_html(manifest, MOVED) + older_html(manifest, REMOVED)
    out.append('</body></html>')
    return '\n'.join(out) + '\n'


NOT_IN_EXPORT = 'not in this export'


def inserted_text(design):
    """An inserted design in words, for the CSV: its .f3d here, or its name and why there is none."""
    if design['path']:
        return design['path']
    return '%s (%s)' % (design['name'] or 'a design', NOT_IN_EXPORT)


def bundle_text(entry):
    """An assembly's .f3z in words, for the CSV: its path, or why none could be built (with the
    path of an earlier one, when there is one)."""
    bundle = bundle_info(entry)
    reason = entry.get('f3z_not_built')
    if reason:
        return '%s(%s: %s)' % (bundle['path'] + ' ' if bundle else '', F3Z_NOT_BUILT, reason)
    return bundle['path'] if bundle else ''


F3Z_NOT_BUILT = '.f3z not built'
F3Z_EARLIER = 'the .f3z beside it is from an earlier build'


def assemblies_note(assemblies, manifest, run_info=None):
    """The assemblies note (checks.inserted_note) with the state of their .f3z files."""
    from .f3z import folder_counts
    return inserted_note(assemblies, folder_counts(manifest, assemblies), bool((run_info or {}).get('f3z_bundles')))


def assemblies_html(assemblies, manifest=None, run_info=None):
    """The "Assemblies with inserted designs" section: each assembly (checks.inserted_designs) by
    name, with a link to its folder and its files (its .f3z too, when one was built beside it, or
    why none could be), and the designs inserted into it, each linked to its own exported .f3d (or
    "not in this export"). Nothing when there are none."""
    if not assemblies:
        return []
    esc = html.escape
    note = assemblies_note(assemblies, manifest if manifest is not None else dict(entries=[]), run_info)
    out = ['<h2>Assemblies with inserted designs</h2><p class="muted">%s</p><ul>' % esc(note)]
    for item in assemblies:
        entry = item['entry']
        files = [info for info in entry.get('files') or [] if info.get('path')]
        archive = next((info['path'] for info in files if file_role(info) == 'archive'), None)
        where = ' / '.join(part for part in (entry.get('project') or '', '/'.join(entry.get('path') or [])) if part)
        if archive and '/' in archive:
            where = '<a href="%s/">%s</a>' % (esc(link(archive.rsplit('/', 1)[0])), esc(where or 'folder'))
        else:
            where = esc(where)
        own = ' '.join('<a href="%s" aria-label="%s">%s</a>' % (
            esc(link(info['path'])), esc('%s: %s' % (entry.get('name') or '', ROLE_LABEL[file_role(info)])),
            esc(ROLE_LABEL[file_role(info)]))
                       for info in files if file_role(info) in ('archive', 'step', 'iges', 'sat', 'smt', 'stl', '3mf', 'obj', 'usd'))
        bundle = bundle_info(entry)
        if bundle:
            own += (' ' if own else '') + '<a href="%s">%s</a>' % (esc(link(bundle['path'])), ROLE_LABEL['f3z_bundle'])
        if entry.get('f3z_not_built'):
            own += (' ' if own else '') + '<span class="warn">(%s: %s%s)</span>' % (
                F3Z_NOT_BUILT, esc(str(entry['f3z_not_built'])), '; ' + F3Z_EARLIER if bundle else '')
        version = ' v%s' % entry['version'] if entry.get('version') is not None else ''
        inserted = []
        for design in item['inserted']:
            name = esc(design['name'] or 'a design')
            inserted.append('<a href="%s">%s</a>' % (esc(link(design['path'])), name) if design['path']
                            else '%s <span class="muted">(%s)</span>' % (name, NOT_IN_EXPORT))
        out.append('<li><b>%s</b> <span class="muted">(%s)</span>%s<br>Inserted: %s</li>' % (
            esc(str(entry.get('name') or '') + version), where, ' ' + own if own else '', join_list(inserted)))
    out.append('</ul>')
    return out


def tool_libraries_html(manifest, run_info=None):
    """The "Tool libraries" section: every CAM tool library saved into this folder, with its
    location, folder, tool count, and file, and notes (gone from Fusion, previous copies). Also
    this run's warning when they could not be read at all. Nothing when there are none."""
    found = toollibs.entries(manifest)
    tally = (run_info or {}).get('tool_libraries') or {}
    if not found and not tally.get('warning') and not tally.get('unreadable') and not tally.get('cancelled'):
        return []
    esc = html.escape
    out = ['<h2>Tool libraries</h2>']
    if found:
        out.append('<p class="muted">%s. %s</p>' % (esc(toollibs.count_line(found)), esc(toollibs.IMPORT_HINT)))
    if tally.get('cancelled'):
        out.append('<p class="warn">%s</p>' % esc(toollibs.CANCELLED))
    if tally.get('warning'):
        out.append('<p class="warn">%s</p>' % esc('Not exported in the last run. ' + tally['warning']))
    problems = tally.get('unreadable') or []
    for problem in problems if isinstance(problems, list) else []:
        out.append('<p class="warn">%s</p>' % esc('Could not be read in %s: %s' % (
            problem.get('location') or 'Fusion', problem.get('error') or 'unknown reason')))
    if not found:
        return out
    out.append('<table aria-label="Tool libraries"><thead><tr><th scope="col">Status</th><th scope="col">Location</th><th scope="col">Folder</th><th scope="col">Library</th><th scope="col">Tools</th>'
               '<th scope="col">File</th><th scope="col">Notes</th></tr></thead><tbody>')
    for entry in found:
        status = entry.get('status') or ''
        label = 'Saved' if status == 'done' else LABEL.get(status, status)
        path = entry.get('path') or ''
        notes = [esc(entry['error'])] if status == 'failed' and entry.get('error') else []
        if status == 'failed' and path:
            notes.append('<span class="muted">%s</span>' % esc('The file from the last export that worked is kept.'))
        notes += ['<span class="muted">%s</span>' % esc(note) for note in toollibs.entry_notes(entry, run_info)]
        tools = entry.get('tools')
        out.append('<tr><td class="%s">%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
            esc(status), esc(label), esc(str(entry.get('location') or '')), esc('/'.join(entry.get('folder') or [])),
            esc(str(entry.get('name') or '')), '' if tools is None else esc(str(tools)),
            '<a href="%s">JSON</a>' % esc(link(path)) if path else '', '<br>'.join(notes)))
    out.append('</tbody></table>')
    return out


SLOW_NOTE = ('Fusion took over a minute on each of these (a design locked in another team, or a large '
             'assembly, can block it). Taking this long does not by itself mean the export failed.')


def slow_html(rows):
    """The "Slow items" list: items Fusion took over a minute on, slowest first."""
    slow = sorted((row for row in rows if row.get('slow_seconds')), key=lambda row: -row['slow_seconds'])
    if not slow:
        return []
    esc = html.escape
    out = ['<h2>Slow items</h2><p class="muted">%s</p><ul>' % esc(SLOW_NOTE)]
    for row in slow:
        where = ' / '.join(part for part in (row['project'], row['folder']) if part)
        steps = join_list(['%s %.0f s' % part for part in slow_steps(row)[:2]])
        detail = duration_text(row['slow_seconds']) + ('; ' + steps if steps else '')
        out.append('<li>%s <span class="muted">(%s)</span>: %s</li>'
                   % (esc(row['name']), esc(where), esc(detail)))
    out.append('</ul>')
    return out


def low_memory(run_info):
    """Whether to say the computer was low on memory: lasting pressure Fusion did not cause, in a
    run that did not stop for memory (whose own note says what to do)."""
    run_info = run_info or {}
    return bool(run_info.get('low_memory')) and run_info.get('stopped_code') != 'memory'


def memory_line(run_info):
    """'Fusion memory: 1.4 GB (at most 1.6 GB during the last run, 0.8 GB at its start).', from
    run_info['memory'], or None when it was not measured."""
    from .memory import gigabytes
    facts = (run_info or {}).get('memory') or {}
    last, peak, start = (gigabytes(facts.get(key)) for key in ('last_rss', 'peak_rss', 'start_rss'))
    if last is None:
        return None
    more = []
    if peak is not None and peak != last:
        more.append('at most %s during the last run' % peak)
    if start is not None:
        more.append('%s at its start' % start)
    return 'Fusion memory: %s%s.' % (last, ' (%s)' % join_list(more) if more else '')


def duration_text(seconds):
    seconds = int(seconds or 0)
    return '%d s' % seconds if seconds < 120 else '%d min %02d s' % (seconds // 60, seconds % 60)


def slow_count(manifest):
    return sum(1 for entry in manifest.get('entries', []) if entry.get('slow_seconds'))


def csv_cell(value):
    """Keep untrusted cells as text when a spreadsheet opens the CSV."""
    if isinstance(value, str) and value.startswith(('=', '+', '-', '@', '\t', '\r', '\n')):
        return "'" + value
    return value


def render_csv(manifest, run_info):
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator='\r\n')

    def write_row(values):
        writer.writerow([csv_cell(value) for value in values])

    write_row(['status', 'hub', 'project', 'folder', 'design', 'version', 'archive', 'step',
                     'reason', 'next_step', 'warnings', 'thumbnail', 'kind', 'file', 'has_links', 'links',
                     'links_out_of_date', 'fusion_error', 'links_unreadable', 'slow_seconds', 'note',
                     'location', 'tools', 'inserted_designs', 'f3z', 'up_axis',
                     'dxf', 'dwg', 'pdf', 'extra_formats', 'format_problems', 'export_seconds', 'slowest_step'])
    extra_roles = [r for r in ROLE_LABEL if r in ('iges', 'sat', 'smt', 'stl', '3mf', 'obj', 'obj_material', 'usd')]
    for row in items(manifest, run_info):
        design = row['kind'] != 'file'
        by_role = {}
        for path, role in zip(row['files'], row['roles']):
            by_role.setdefault(role, path)
        extra = '; '.join('%s: %s' % (ROLE_LABEL[role], path) for path, role in zip(row['files'], row['roles'])
                          if role in extra_roles) if row['kind'] == 'design' else ''
        timings = (row.get('step_seconds') or {}) if row['kind'] == 'design' else {}
        slowest = min(timings, key=lambda name: (-timings[name], name)) if timings else ''
        seconds = row.get('slow_seconds') if row['kind'] == 'design' else None
        archive = (ARCHIVE_NOT_REQUESTED if row.get('archive_off') else by_role.get('archive', '')) if design else ''
        step = (STEP_NOT_REQUESTED if row.get('step_off') else by_role.get('step', '')) if design else ''
        write_row([row['status'], row['hub'], row['project'], row['folder'], row['name'],
                         '' if row['version'] is None else row['version'], archive, step, row['reason'],
                         row['next_step'], '; '.join(row['warnings']), row['thumbnail'], row['kind'],
                         '' if design else (row['files'][0] if row['files'] else ''),
                         yes_no(row['has_links']), row['links'] or '', 'yes' if row['links_out_of_date'] else '',
                         row['fusion_error'], 'yes' if row['links_unreadable'] else '',
                         row['slow_seconds'] or '', row.get('note') or row.get('kept') or '', '', '',
                         '; '.join(inserted_text(design) for design in row['inserted']), row['f3z'],
                         row.get('up_axis') or '', by_role.get('dxf', ''), by_role.get('dwg', ''),
                         by_role.get('pdf', ''), extra, row.get('format_problems') or '',
                         '' if seconds is None else seconds, slowest])
    for status, reason, label in ((MOVED, 'Older version moved to the %s folder on %%s' % OLDER_FOLDER, 'Moved: '),
                                  (REMOVED, 'Older version deleted from this folder on %s', 'Deleted: ')):
        # One row per moved or deleted older version: its status, and its files in note.
        for entry in older_versions(manifest, status):
            paths = older_files(entry, status)
            write_row([status, entry.get('hub') or '', entry.get('project') or '',
                             '/'.join(entry.get('path') or []), entry.get('name') or '',
                             '' if entry.get('version') is None else entry['version'], '', '',
                             reason % str(entry.get(OLDER_WORDS[status]['field']) or '')[:10],
                             '', '', '', 'design', '', '', '', '', '', '', '',
                             (label + '; '.join(paths)) if paths else '', '', '', '', '', '', '', '', '', '', '', '', ''])
    for entry in toollibs.entries(manifest):
        # One row per tool library (kind tool_library): its location and tool count in the last
        # two columns, its name in "design", its .json in "file".
        tools = entry.get('tools')
        write_row([entry.get('status') or '', '', '', '/'.join(entry.get('folder') or []), entry.get('name') or '',
                         '', '', '', (entry.get('error') or '') if entry.get('status') == 'failed' else '', '', '', '',
                         toollibs.KIND, entry.get('path') or '', '', '', '', '', '', '',
                         '; '.join(toollibs.entry_notes(entry, run_info)), entry.get('location') or '',
                         '' if tools is None else tools, '', '', '', '', '', '', '', '', '', ''])
    return stream.getvalue()


def yes_no(value):
    """A CSV cell for a fact that may be unknown: yes, no, or empty."""
    return '' if value is None else ('yes' if value else 'no')


def _write(path, text, encoding):
    temporary = str(path) + '.tmp'
    try:
        with open(long_path(temporary), 'w', encoding=encoding, newline='') as stream:
            stream.write(text)
        os.replace(long_path(temporary), long_path(path))
    except BaseException:
        try:
            os.unlink(long_path(temporary))
        except OSError:
            pass
        raise


def write(exporter, counts=None):
    """Write index.html and index.csv into the exporter's folder; returns their paths."""
    root = exporter.root
    run_info = exporter.run_info
    page, table = root / 'index.html', root / 'index.csv'
    try:
        by_hand = hand.write(exporter.manifest, root)
        _write(page, render_html(exporter.manifest, run_info, counts or run_info.get('counts'),
                                 hand.count_lines(hand.counts(by_hand))), 'utf-8')
        _write(table, render_csv(exporter.manifest, run_info), 'utf-8-sig')  # utf-8-sig: Excel reads it
    except OSError as error:
        if disk_full(error):
            run_info.update(stopped_reason='The disk is full.', stopped_code='disk_full')
            try:
                exporter.save()
            except OSError:
                pass  # the journal and the previous manifest remain available for resume
        raise
    return page, table


OLDER_LAYOUT = ('Older exports keep their old folder names; new items go in readable folders. Both are in '
                'this folder and listed here.')


def long_paths_text(count):
    """How many items have a path over 260 characters, and what that means."""
    return ('%s %s a path over 260 characters: %s saved, but Explorer and some programs cannot open %s. '
            'A shorter output folder (such as C:\\FusionExport) avoids this.'
            % (plural(count, 'item'), form(count, 'has'), 'it is' if count == 1 else 'they are', form(count, 'it')))


def links_out_of_date(manifest):
    """How many designs in the folder use an older version of a linked design (a note)."""
    return sum(1 for entry in manifest.get('entries', []) if entry.get('kind', 'design') == 'design'
               and entry.get('references_out_of_date'))


def links_unreadable(manifest):
    """How many designs were exported although their links could not be read (a warning)."""
    return sum(1 for entry in manifest.get('entries', []) if entry.get('kind', 'design') == 'design'
               and entry.get('status') == 'done' and entry.get('references_unreadable'))


def long_path_count(manifest):
    return sum(1 for entry in manifest.get('entries', []) if entry.get('status') == 'done' and entry.get('long_path'))


FAILURES_SHOWN = 3  # failures named in the results dialog; the rest are in the report


def failures(manifest, run_info=None, rows=None):
    """[{"name", "reason"}] for every failed design and unreadable folder, in report order."""
    found = []
    if rows is None:
        # Successful entries cannot produce failure rows. Avoid formatting every
        # saved design just to discard it, especially in a large backup's status.
        failed = dict(manifest, entries=[entry for entry in manifest.get('entries', [])
                                        if shown_status(entry) in ('failed', 'unreadable')])
        rows = items(failed, run_info, assemblies=[])
    for row in rows:
        if row['status'] not in ('failed', 'unreadable'):
            break
        if row.get('earlier'):
            continue  # not this run's: a line of its own says so
        shown = row['name'] + (' v%s' % row['version'] if row['kind'] == VERSION else '')
        name = shown if row['status'] == 'failed' else ' / '.join(
            part for part in (row['project'], row['folder']) if part)
        found.append(dict(name=name, reason=row['reason'] or 'unknown reason'))
    return found


def warned(manifest):
    """How many exported items carry a warning (a thin STEP, links that could not be read, an
    account that changed). A design with no solid bodies, whose STEP is empty, is not one."""
    return sum(1 for entry in manifest.get('entries', []) if entry.get('status') == 'done'
               and (entry_step(entry)['warnings'] or entry.get('references_unreadable')
                    or entry.get('account_changed')))


def hidden_left_out(manifest):
    """How many exported designs have a STEP without their hidden bodies (this Fusion could not
    include them)."""
    return sum(1 for entry in manifest.get('entries', []) if entry.get('status') == 'done'
               and entry_step(entry)['hidden_left_out'])


def hidden_note(count):
    """The summary's one line about them, or None when there are none."""
    if not count:
        return None
    return ('%s %s a STEP file without %s hidden bodies: this version of Fusion cannot include them. '
            'The .f3d holds every body.' % (plural(count, 'design'), form(count, 'has'),
                                             form(count, 'its', 'their')))


def older_notes(run_info):
    """The summary's lines about older versions moved or deleted in this run ("Older versions of
    a design"): how many, and any kept or not moved or deleted."""
    run_info = run_info or {}
    moved, removed = run_info.get(MOVED) or {}, run_info.get(REMOVED) or {}
    notes = []
    if moved.get('versions'):
        notes.append(moved_text(moved['versions'], moved.get('files', 0)))
    if removed.get('versions'):
        notes.append(removed_text(removed['versions'], removed.get('files', 0)))
    kept = moved.get('kept', 0) + removed.get('kept', 0)
    if kept:
        notes.append('%s kept as %s (changed since %s exported); the report says which.'
                     % (plural(kept, 'older version'), form(kept, 'it was', 'they were'),
                        form(kept, 'it was', 'they were')))
    for tally, verb in ((moved, 'moved'), (removed, 'deleted')):
        if tally.get('errors'):
            notes.append('%s could not be %s; the next run tries again (see the report).'
                         % (plural(tally['errors'], 'older version'), verb))
    return notes


def drawing_formats_text(formats=None):
    """'DXF, DWG, PDF' for the drawing formats the run chose (all three when it did not say)."""
    return join_list(ROLE_LABEL.get(f, str(f).upper()) for f in (formats or ['dxf', 'dwg', 'pdf']))


DRAWINGS_OFF = 'Drawing export is switched off'


def drawings_off_count(manifest):
    """How many drawings a run left out because drawing export is off (not a failure)."""
    return sum(1 for entry in (manifest or {}).get('entries', []) if isinstance(entry, dict)
               and entry.get('kind') == 'drawing' and entry.get('status') == 'skipped' and entry.get('error') == DRAWINGS_OFF)


def summary(counts, run_info, manifest, output, page=None, *, item_rows=None, assemblies=None):
    """What the results dialog shows at the end of a run, as data: a one-line headline, the
    counts (zero rows left out, except "Exported now"), up to three failures by name with how
    many more the report lists, the retry hint when something failed, short notes, the output
    folder and, when it was written, the report."""
    run_info = run_info or {}
    if was_canceled(run_info):
        headline = 'Canceled'
    elif run_info.get('stopped_reason'):
        headline = 'Stopped: ' + run_info['stopped_reason']
    elif run_info.get('discovery_errors'):
        headline = NOT_COMPLETE
    else:
        headline = 'Finished'
    rows = [['Exported now', counts.get('exported', 0)]]
    if counts.get('drawings'):
        rows.append(['Drawings exported (%s)' % drawing_formats_text(run_info.get('drawing_formats')), counts['drawings']])
    if counts.get('electronics'):
        rows.append(['Electronics files exported', counts['electronics']])
    if counts.get('versions'):
        rows.append(['Earlier versions exported', counts['versions']])
    for label, value in (('Moved', counts.get('moved', 0)),
                         ('Already up to date', counts.get('up_to_date', 0)),
                         ('Earlier versions up to date', counts.get('versions_up_to_date', 0)),
                         ('Other files saved', counts.get('files', 0)),
                         ('Other files up to date', counts.get('files_up_to_date', 0)),
                         ('Skipped', counts.get('skipped', 0)),
                         ('Failed', counts.get('failed', 0)),
                         ('Warnings', warned(manifest))):
        if value:
            rows.append([label, value])
    failed = failures(manifest, run_info, item_rows)
    notes = []
    if counts.get('drawings'):
        notes.append('Exported %s (%s).' % (plural(counts['drawings'], 'drawing'), drawing_formats_text(run_info.get('drawing_formats'))))
    if counts.get('electronics'):
        notes.append('Exported %s (EAGLE files, PDF, and STEP).' % plural(counts['electronics'], 'electronics file'))
    off = drawings_off_count(manifest)
    if off:
        notes.append('%s not exported (drawing export is off).' % plural(off, 'drawing'))
    unlisted = run_info.get('versions_unlisted')
    if unlisted:
        notes.append(versions_unlisted_line(unlisted))
    if was_canceled(run_info):
        notes.append('Run again to carry on where it stopped.')
    if run_info.get('stopped_code'):
        from .errors import NEXT_STEP
        if NEXT_STEP.get(run_info['stopped_code']):
            notes.append(NEXT_STEP[run_info['stopped_code']])
    notes += toollibs.summary_notes(run_info.get('tool_libraries'))
    if run_info.get('low_space'):
        free = run_info.get('free_bytes')
        notes.append('Low disk space: %s free.' % ('%d MB' % (free >> 20) if free is not None else 'little'))
    if low_memory(run_info):
        notes.append(LOW_MEMORY_NOTE)
    long_paths = long_path_count(manifest)
    if long_paths:
        notes.append(long_paths_text(long_paths))
    unsupported = unsupported_count(manifest)
    if unsupported:
        notes.append(unsupported_note(unsupported))
    by_hand = hand.count_lines(hand.counts(hand.items(manifest, output))) if str(output) else []
    if by_hand:
        notes.append('%s The list is in %s in the export folder.' % (' '.join(by_hand), HAND_PAGE))
    if run_info.get('step') is False:
        notes.append(STEP_OFF_NOTE)
    if run_info.get('archive') is False:
        notes.append(ARCHIVE_OFF_NOTE)
    notes += older_notes(run_info)
    hidden = hidden_note(hidden_left_out(manifest))
    if hidden:
        notes.append(hidden)
    stale = links_out_of_date(manifest)
    if stale:
        notes.append('%s %s older versions of linked designs (a note, not a failure).'
                     % (plural(stale, 'design'), form(stale, 'uses')))
    if assemblies is None:
        assemblies = inserted_designs(manifest)
    if assemblies:
        notes.append(assemblies_note(assemblies, manifest, run_info))
    notes += bundle_notes(run_info.get('f3z'))
    if run_info.get('upgraded_schema'):
        notes.append(OLDER_LAYOUT)
    slow = slow_count(manifest)  # the same folder total as status and the report
    if slow:
        notes.append('%s took Fusion over a minute%s; the report lists %s under \u201cSlow items\u201d.'
                     % (plural(slow, 'item'), '' if slow == 1 else ' each', form(slow, 'it', 'them')))
    if run_info.get('drawings_stuck'):
        notes.append(DRAWINGS_STUCK_NOTE)
    if run_info.get('electronics_stuck'):
        notes.append(ELECTRONICS_STUCK_NOTE)
    notes += unreadable_notes(run_info)
    if run_info.get('unfinished_uploads'):
        notes.append(uploads_left_out(run_info['unfinished_uploads']))
    earlier = earlier_line(gap_counts(earlier_gaps(manifest)))
    if earlier:
        notes.append(earlier)
    return dict(headline=headline, rows=rows, failures=failed[:FAILURES_SHOWN],
                more=max(len(failed) - FAILURES_SHOWN, 0),
                retry=('Run again to retry %s.' % plural(counts['failed'], 'failed item')) if counts.get('failed') else '',
                notes=notes, output=str(output), report=str(page) if page else '')


ELECTRONICS_STUCK_NOTE = 'Electronics export stopped: Fusion stayed stuck on electronics files. The other items were exported. Save your work, quit Fusion, open it again and run the export again for the rest.'
DRAWINGS_STUCK_NOTE = 'Drawing export stopped: Fusion stayed stuck on drawings. The other items were exported. Save your work, quit Fusion, open it again and run the export again for the rest.'


def bundle_notes(tally):
    """The summary's lines about the previous .f3z files this run replaced, and a pass that
    stopped (the assemblies note says how many were built)."""
    if not isinstance(tally, dict):
        return []
    notes = []
    changed = []
    for key, words in (('moved', 'moved to ' + OLDER_FOLDER), ('kept', 'kept beside the new one'),
                       ('removed', 'replaced')):
        if tally.get(key):
            changed.append('%s %s' % (plural(tally[key], 'previous .f3z file'), words))
    if changed:
        notes.append('Rebuilt .f3z files: %s.' % join_list(changed))
    if tally.get('error'):
        notes.append('Building the .f3z files stopped (%s); export again to build the rest.' % tally['error'])
    return notes


def text_of(data):
    """The plain text of summary() data: the fallback dialog's text, and the log's."""
    lines = [data['headline'], '']
    width = max(len(label) for label, _ in data['rows'])
    lines += ['%s  %d' % (label.ljust(width), value) for label, value in data['rows']]
    if data['failures']:
        lines += [''] + ['- %s: %s' % (item['name'], item['reason']) for item in data['failures']]
        if data['more']:
            lines.append('and %d more in the report.' % data['more'])
    if data['retry']:
        lines += ['', data['retry']]
    if data['notes']:
        lines += [''] + data['notes']
    lines += ['', 'Folder: ' + data['output']]
    if data['report']:
        lines.append('Report: ' + data['report'])
    return '\n'.join(lines)


def summary_text(counts, run_info, manifest, output, page=None):
    """The end-of-run summary as plain text (see summary())."""
    return text_of(summary(counts, run_info, manifest, output, page))


def open_path(path, platform=None, run=None, startfile=None):
    """Show a file or folder in the system's file browser or default app."""
    platform = sys.platform if platform is None else platform
    if platform == 'win32':
        (startfile or getattr(os, 'startfile'))(str(path))
    elif platform == 'darwin':
        (run or subprocess.Popen)(['open', str(path)])
    else:
        (run or subprocess.Popen)(['xdg-open', str(path)])
