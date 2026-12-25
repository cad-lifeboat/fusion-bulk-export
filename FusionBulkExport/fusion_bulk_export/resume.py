"""Carry on an export that did not finish because Fusion crashed or was closed.

While the button's export runs, a small note of what was asked for (folder, projects, options)
lies twice: NOTE in the output folder, and DATA in the add-in's app-data folder, which is how a
new Fusion finds it. Both are removed when the export finishes or the person stops it. At the
next start, check() says whether the export named there may go on; the add-in then shows a small
window (FusionBulkExport.py) and goes on by itself unless the person says "Not now".

Everything here works on files and plain values only; nothing uses Fusion's API.
"""
import hashlib
from html import escape
import json
import os
from pathlib import Path
import uuid

from . import settings
from .journal import Journal, replay
from .lock import NAME as LOCK_NAME, FolderLock, process_alive, process_identity
from .names import long_path

NOTE = 'export-resume.json'          # in the output folder
DATA = 'unfinished-export.json'      # in the add-in's app-data folder
PAGE = 'resume-page.html'            # the window's page, beside DATA while the window is open
SCHEMA = 1
WAIT_SECONDS = 60
USELESS_STARTS = 3                   # starts in a row with nothing new saved, then only when asked

# The options of command.export a note keeps, and the types each may have. The "retry" choices are
# not kept: with them a design that closes Fusion would be opened again at every start.
OPTIONS = dict(other_files=bool, step=bool, drawings=bool, electronics=bool, details=bool, design_formats=list,
               older_versions=str, tool_libraries=bool, f3z_bundles=bool, recent_first=bool,
               cloud_versions=(str, int))


def account_mark(app):
    """A short mark for the account signed in to Fusion, or None while it is not known."""
    try:
        identity = app.currentUser.userId
    except Exception:
        return None
    return hashlib.sha256(identity.encode('utf-8')).hexdigest()[:16] if isinstance(identity, str) and identity else None


def data_path():
    return settings.settings_path().parent / DATA


def read(path):
    """The note at path, or None when there is none or it is damaged."""
    try:
        with open(long_path(path), encoding='utf-8') as stream:
            note = json.loads(stream.read())
        if note['schema'] != SCHEMA or not all(isinstance(note[key], str) and note[key]
                                               for key in ('id', 'output', 'started')):
            return None
        options, projects = note['options'], note['projects']
        if set(options) - set(OPTIONS) or not all(isinstance(value, OPTIONS[key]) for key, value in options.items()):
            return None
        if projects is not None and not (isinstance(projects, dict) and projects and all(
                paths is None or isinstance(paths, list) and all(isinstance(path, list) for path in paths)
                for paths in projects.values())):
            return None
        if not isinstance(note.get('useless', 0), int) or not isinstance(note.get('went', []), list):
            return None
        return note
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


def _write(path, note):
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    with open(long_path(temporary), 'w', encoding='utf-8') as stream:
        stream.write(json.dumps(note, indent=2) + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(long_path(temporary), long_path(path))


def _remove(path):
    try:
        os.unlink(long_path(path))
    except OSError:
        pass


class Running:
    """The notes of the export that is running now. A note that cannot be written never stops the
    export: it then just does not go on by itself."""
    def __init__(self, output, projects, options, previous=None, path=None, pid=None, log=lambda message: None,
                 account=None):
        self.path = Path(path) if path is not None else data_path()
        self.output, self.projects, self.options = str(output), projects, options
        self.previous = previous or {}
        self.pid = os.getpid() if pid is None else pid
        self.log = log
        self.account = account
        self.note = None
        self.over = False

    def start(self, started):
        """Once the folder is this export's: started is its run's "started" in the manifest."""
        if self.over:
            return
        self.note = dict(schema=SCHEMA, id=uuid.uuid4().hex, output=self.output, started=started,
                         account=self.account, projects=self.projects, options=self.options, total=self.previous.get('total'),
                         fusion=dict(pid=self.pid, identity=process_identity(self.pid)),
                         useless=self.previous.get('useless', 0))
        if 'went' in self.previous:
            self.note['went'] = self.previous['went']
        self.save()

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            _write(Path(self.output) / NOTE, self.note)
            _write(self.path, self.note)
        except (OSError, UnicodeError) as error:
            self.log('could not note the export for after a restart: ' + type(error).__name__)

    def total(self, designs):
        """How many designs the export has to save in all, once that is known."""
        if self.note is not None and not self.over and designs and self.note.get('total') != designs:
            self.note['total'] = designs
            self.save()

    def forget(self):
        """Finished, or stopped by the person: nothing goes on by itself."""
        self.over = True
        if self.note is not None:
            _remove(self.path)
            _remove(Path(self.output) / NOTE)


def manifest_of(root):
    """The folder's manifest with the journal applied; None when it cannot be read."""
    root = Path(root)
    try:
        try:
            with open(long_path(root / 'manifest.json'), encoding='utf-8') as stream:
                manifest = json.loads(stream.read())
        except FileNotFoundError:
            manifest = {}
        manifest.setdefault('entries', [])
        manifest.setdefault('runs', [])
        replay(manifest, Journal(root / 'manifest.journal').read())
        return manifest
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return None


def marks(manifest):
    """One short mark per saved thing: a new design, a new version, or one more file changes them."""
    return sorted({hashlib.sha256(('%s %s %d' % (entry.get('key'), entry.get('version'),
                                                 len(entry.get('files') or []))).encode('utf-8')).hexdigest()[:12]
                   for entry in manifest['entries'] if entry.get('status') == 'done'})


def designs_saved(manifest):
    return sum(entry.get('status') == 'done' and (entry.get('kind') or 'design') == 'design'
               for entry in manifest['entries'])


def fusion_running(owner, pid):
    """Whether the Fusion that wrote the note still runs (this one, or another)."""
    if not isinstance(owner, dict) or not isinstance(owner.get('pid'), int):
        return False
    other = owner['pid']
    if other != pid and not process_alive(other):
        return False
    known, current = owner.get('identity'), process_identity(other)
    return not (known and current and known != current)  # unsure: taken as still running


def page(found, template=None):
    """The window's HTML; every value is escaped."""
    template = template or (Path(__file__).resolve().parent.parent / 'ui' / 'resume.html').read_text(encoding='utf-8')
    headline, after = message(found)
    for mark, value in (('<!--HEADLINE-->', headline), ('<!--NEXT-->', after),
                        ('<!--SECONDS-->', str(WAIT_SECONDS if found['auto'] else 0)),
                        ('<!--FOLDER-->', found['note']['output'])):
        template = template.replace(mark, escape(value, quote=True))
    return template


def folder_of(path=None):
    """The output folder an unfinished export is about, or None."""
    note = read(path if path is not None else data_path())
    return note['output'] if note else None


def check(path=None, pid=None, account=None):
    """What a starting Fusion may carry on: None, or dict(note, saved, total, auto). auto is False
    after USELESS_STARTS starts in a row saved nothing new. Jobs of other programs are the
    caller's to ask about. account: the signed-in account's mark; an export of another account, or of
    one that was not known, never goes on (its note is kept). A note that is over (the folder was exported into since) is removed."""
    path = Path(path) if path is not None else data_path()
    pid = os.getpid() if pid is None else pid
    note = read(path)
    if note is None or fusion_running(note.get('fusion'), pid):
        return None
    if account is not None and note.get('account') != account:
        return None
    root = Path(note['output'])
    if not os.path.isdir(long_path(root)):
        return None  # the folder is gone, or its drive is not connected: kept for a later start
    there = read(root / NOTE)
    if there is None or there['id'] != note['id']:
        return None
    if os.path.lexists(long_path(root / LOCK_NAME)) and not FolderLock(root).stale():
        return None  # another export is using the folder
    manifest = manifest_of(root)
    if manifest is None:
        return None
    if any(str(run.get('started') or '') > note['started'] for run in manifest['runs'] if isinstance(run, dict)):
        _remove(path)  # the folder was exported into after this export: that one counts now
        _remove(root / NOTE)
        return None
    if 'went' in note:  # it went on by itself or by "Go on now" once: did that save anything?
        new = set(marks(manifest)) - set(note.pop('went'))
        note['useless'] = 0 if new else note.get('useless', 0) + 1
        try:
            _write(path, note)
        except OSError:
            return None  # uncounted starts could go on for ever
    saved, total = designs_saved(manifest), note.get('total')
    if not isinstance(total, int) or total < saved:
        total = None
    return dict(note=note, saved=saved, total=total, auto=note.get('useless', 0) < USELESS_STARTS)


def going(found, path=None):
    """Right before the export goes on: remember what is saved, to see at the next start whether
    anything was added. False when that cannot be written."""
    note = found['note']
    manifest = manifest_of(note['output'])
    if manifest is None:
        return False
    note['went'] = marks(manifest)
    try:
        _write(path if path is not None else data_path(), note)
    except OSError:
        return False
    return True


def message(found, seconds=WAIT_SECONDS):
    """(headline, what happens next) for the window."""
    saved = ('%d of %d designs saved' % (found['saved'], found['total']) if found['total'] is not None
             else '%d design%s saved' % (found['saved'], '' if found['saved'] == 1 else 's'))
    headline = 'The last export did not finish: %s.' % saved
    if found['auto']:
        return headline, 'It goes on in %d seconds.' % seconds
    return headline, ('It does not go on by itself any more: nothing new was saved in the last %d starts. '
                      '"Go on now" tries once more.' % found['note']['useless'])
