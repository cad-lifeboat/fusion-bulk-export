#!/usr/bin/env python3
"""Unattended Fusion Bulk Export on macOS or Windows.

  autorun.py inventory OUTPUT                       list everything, open nothing
  autorun.py export OUTPUT [--project ID ...] [--folder ID:Folder/Sub ...]
                    [--folder ID:id=FOLDER_ID ...] [--limit N] [--designs-only] [--no-step]
                    [--older-versions {move,keep,delete}] [--cloud-versions {N,all}]
                    [--no-tool-libraries | --tool-libraries-only] [--f3z]
                    [--recent-first]
                                                    export (rerun the same command to resume);
                                                    each design as .f3d and .step (.f3d only
                                                    with --no-step); other files (PDFs,
                                                    uploads) are saved too unless
                                                    --designs-only; --drawings adds
                                                    drawings as DXF, DWG, and PDF (off
                                                    by default; --drawing-formats,
                                                    --retry-drawings); --electronics adds
                                                    boards, schematics, and libraries (off
                                                    by default; --retry-electronics);
                                                    --formats also
                                                    saves designs as iges,sat,smt,stl,
                                                    3mf,obj,usd; without --electronics
                                                    electronics are listed as not supported;
                                                    once a design's newest version is saved,
                                                    the files this export wrote for its older
                                                    versions are moved into the "Older
                                                    versions" folder (--older-versions move,
                                                    the default), left beside it (keep) or
                                                    deleted (delete); first of all, your CAM
                                                    tool libraries are saved, one .json each
                                                    in "Tool libraries" (--no-tool-libraries
                                                    leaves them out; --tool-libraries-only
                                                    saves only them, no designs); --f3z
                                                    also builds an .f3z beside each
                                                    assembly's .f3d at the end;
                                                    --recent-first lists everything
                                                    first, then exports the designs
                                                    changed most recently first;
                                                    --cloud-versions also exports earlier
                                                    versions of each design from your account
                                                    into "Older versions", after all the rest
  autorun.py bundle OUTPUT [--older-versions {move,keep,delete}]
                                                    build an .f3z beside each assembly's
                                                    .f3d in a folder already exported,
                                                    from its .f3d files; needs no Fusion
                                                    (the .f3d files are never changed)
  autorun.py status OUTPUT                          counts so far (no design names)
  autorun.py check OUTPUT                           check every exported file again (full hashes,
                                                    archives, STEP files); needs no Fusion
  autorun.py stop OUTPUT                            pause an export between designs

The add-in in Fusion is installed or updated from this checkout only when it is missing
or older (by version) than this checkout: an installed add-in is never downgraded, an
installation of the same version is kept, and nothing is replaced while an export runs.
One line says which it used (scripts/install.py replaces it on purpose).

Sign in to Fusion first, and switch the add-in on in Fusion once: Shift+S, find
FusionBulkExport in the list (Search, or check Add-ins under Type), check its Run on Startup
box first, then switch Run on (the window closes; that is normal). Until it runs, this
command says so and keeps waiting. If Fusion is closed it is opened. The running add-in always watches for jobs,
and its toolbar button stays available. A job sent while an export
from the button is running is refused with a "busy" message: run the command again later.
Environment: FUSION_APP (app name, .app or .exe path), AUTORUN_TIMEOUT_SECONDS
(default 86400), FUSION_BULK_EXPORT_MEMORY_GUARD=off (switches the memory guard off for the job).

Exit status: 0 done; 1 the job failed or was refused; 75 the export stopped itself because
Fusion was using a lot of memory (restart Fusion and run the same command again: it carries on);
76 --restart-fusion opened Fusion again but the add-in did not start (switch on its Run on
Startup); 77 Fusion closed or crashed before the export finished (open it and run again);
78 Fusion was stuck opening one drawing or electronics file for 15 minutes (quit it, Force Quit if it will not close, and
run again: that drawing is skipped; --restart-fusion does the quitting, =force also ends it);
2 invalid command arguments; 130 interrupted (Ctrl-C).

OUTPUT is required: relative paths use the current folder, and a leading ~ expands
to your home folder. Use the absolute path to this script from any current folder
(python3 on macOS, py on Windows). OUTPUT must not be an existing file.

export --restart-fusion (opt-in) does that by itself: after a memory stop it quits Fusion
politely (only when no saved design or unsaved document is open in it), opens it again, waits
for the add-in and sends the same job; after a crash it opens Fusion again. At most
--max-restarts times (default 20), never more than once per 50 designs exported: a memory stop
within 50 designs of a start ends the command with status 75 and one line saying so.
--restart-fusion=force also ends a Fusion that does not quit within 60 s.
"""
import argparse
import contextlib
import glob
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time
import threading

REPO = Path(__file__).resolve().parent.parent


def _installer():
    """scripts/install.py, which owns the one list of run-time files (job files, logs, caches)."""
    spec = importlib.util.spec_from_file_location('fusion_bulk_export_install', str(Path(__file__).with_name('install.py')))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def words():
    """The add-in's words module (counts in words: "1 design", "8 designs"), from this checkout."""
    package = REPO / 'FusionBulkExport'
    if str(package) not in sys.path:
        sys.path.insert(0, str(package))
    from fusion_bulk_export import words as module
    return module


def join_list(items, conjunction="and"):
    return words().join_list(items, conjunction)


def plural(count, word, many=None):
    return words().plural(count, word, many)


def form(count, word, many=None):
    return words().form(count, word, many)


def runtime_files(directory, names):
    """copytree's ignore: the files the add-in creates at run time are never copied over an
    installation (install.is_runtime decides, by exact names, never a broad glob)."""
    is_runtime = _installer().is_runtime
    try:
        relative = Path(directory).resolve().relative_to((REPO / 'FusionBulkExport').resolve())
    except ValueError:
        relative = Path()
    return {name for name in names if is_runtime(relative / name)}
ALIVE_SECONDS = 20
INTERRUPTED = 130  # the exit status after Ctrl-C
# Exit status of an export that stopped itself because Fusion was using a lot of memory: restart
# Fusion and run the same command again (it carries on), or let --restart-fusion do that.
EXIT_MEMORY = 75
MEMORY_LINE = ('Stopped: Fusion is using a lot of memory. Close Fusion, open it again and run the same command: '
               'it carries on where it stopped (--restart-fusion does this by itself).')
# Exit status when Fusion closed (or crashed) before the export finished: open it and run again.
EXIT_FUSION_GONE = 77
# Exit status when Fusion has been stuck opening one drawing for STUCK_SECONDS: quit Fusion (Force
# Quit if it will not close) and run the same command again; that drawing is then skipped.
EXIT_STUCK = 78
STUCK_SECONDS = 15 * 60  # opening a drawing takes seconds on a working Fusion
STUCK_LINE = ('Fusion has been stuck opening one drawing for %d minutes.' % (STUCK_SECONDS // 60))
STUCK_QUIT_LINE = (STUCK_LINE + ' Save your work in Fusion if you can, quit Fusion (Force Quit if it will not '
                   'close), then run the same command again; that drawing is skipped.')
# The same for an electronics file; stuck_line() and friends pick by what the journal says was started.
ELECTRONICS_STUCK_LINE = 'Fusion has been stuck opening one electronics file for %d minutes.' % (STUCK_SECONDS // 60)
ELECTRONICS_STUCK_QUIT_LINE = (ELECTRONICS_STUCK_LINE + ' Save your work in Fusion if you can, quit Fusion (Force '
                               'Quit if it will not close), then run the same command again; that electronics '
                               'file is skipped.')
STUCK_KIND = ['drawing']  # what the last stuck wait was on: 'drawing' or 'electronics'


def stuck_line():
    return ELECTRONICS_STUCK_LINE if STUCK_KIND[0] == 'electronics' else STUCK_LINE


def stuck_quit_line():
    return ELECTRONICS_STUCK_QUIT_LINE if STUCK_KIND[0] == 'electronics' else STUCK_QUIT_LINE
GONE_LINE = ('Fusion closed before the export finished (it may have crashed). Open Fusion and run the same '
             'command again: it carries on where it stopped.')
# Exit status when --restart-fusion opened Fusion again but the add-in did not start in it.
EXIT_NO_ADDIN = 76
SAFE_LOG = re.compile(r'^\S+ (project \d+/\d+ design \d+|finding folder: \d+ folders listed|autorun (start (export|inventory|diagnostics)|finished|busy)|inventory: [\d ,a-z]+|inventory hub \d+/\d+ project \d+/\d+: \d+ files?|inventory stopped)$')
# A job the add-in took (autorun.json gone) while it is idle (heartbeat not busy) and no result
# anywhere for this long: it could not answer (wait() stops with LOST_JOB_LINE, exit status 1).
LOST_JOB_SECONDS = 60
LOST_JOB_LINE = ('Fusion took the job but wrote no result, and it is not exporting. It may not reach the output '
                 'folder (a network drive must be connected for Fusion too): choose another folder, or run the '
                 'same command again.')
MANUAL_HINT_SECONDS = 180
MANUAL_STEPS = ('Fusion has not started the add-in. In Fusion press Shift+S and find FusionBulkExport in '
                'the list: type its name in Search, or check Add-ins under Type on the left. Check its Run on '
                'Startup box first, then switch Run on. The window closes when you switch it on; that is '
                'normal.')
MANUAL_HINT = MANUAL_STEPS + ' This command keeps waiting.'


def system():
    name = platform.system()
    if name not in ('Darwin', 'Windows'):
        raise SystemExit('Fusion runs only on macOS and Windows.')
    return name


def addins_dir(name=None, environ=None):
    name = name or system()
    environ = os.environ if environ is None else environ
    if name == 'Windows':
        base = Path(environ['APPDATA'])
    else:
        base = Path(environ.get('HOME', str(Path.home()))) / 'Library' / 'Application Support'
    return base / 'Autodesk' / 'Autodesk Fusion 360' / 'API' / 'AddIns'


def windows_launcher(environ=None):
    """Newest FusionLauncher.exe (else Fusion360.exe) under the webdeploy folders."""
    environ = os.environ if environ is None else environ
    production = Path(environ['LOCALAPPDATA']) / 'Autodesk' / 'webdeploy' / 'production'
    for exe in ('FusionLauncher.exe', 'Fusion360.exe'):
        found = [Path(p) for p in glob.glob(str(production / '*' / exe))]
        if found:
            return max(found, key=lambda p: p.stat().st_mtime)
    return None


def system_command(command, **kwargs):
    """Bound short operating-system helpers, never Fusion's export work."""
    try:
        return subprocess.run(command, timeout=30, **kwargs)
    except subprocess.TimeoutExpired:
        raise SystemExit('A system command did not finish within 30 seconds. Save your work, '
                         'close Fusion, and run the same command again.') from None


def fusion_running(name=None):
    name = name or system()
    for attempt in range(3):
        try:
            if name == 'Windows':
                result = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq Fusion360.exe', '/NH'],
                                        capture_output=True, text=True, timeout=5)
                if result.returncode == 0 and result.stdout.strip():
                    return 'Fusion360.exe' in result.stdout
            else:
                result = subprocess.run(['pgrep', '-x', 'Autodesk Fusion'],
                                        capture_output=True, timeout=5)
                if result.returncode in (0, 1):
                    return result.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            pass
        # A failed query says nothing about Fusion. Only the terminal waits here.
        if attempt < 2:
            time.sleep(0.1)
    raise SystemExit('Cannot check whether Fusion is running. Try again.')


def launch_fusion(name=None):
    name = name or system()
    app = os.environ.get('FUSION_APP')
    if name == 'Windows':
        exe = app or windows_launcher()
        if not exe:
            raise SystemExit('Fusion not found; set FUSION_APP to FusionLauncher.exe.')
        subprocess.Popen([str(exe)], close_fds=True)
    else:
        system_command(['open', '-a', app or 'Autodesk Fusion'], check=True)


def alive(installed, now=None):
    try:
        age = (time.time() if now is None else now) - (installed / 'autorun.alive').stat().st_mtime
    except OSError:
        return False
    return age < ALIVE_SECONDS


def heartbeat(installed):
    """What the running add-in's autorun.alive says: {"busy": None | "button" | "job"}, or {} when
    it holds no such facts (an add-in from before they were written, or none running)."""
    try:
        value = json.loads((installed / 'autorun.alive').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def started_kind(output):
    """'drawing' or 'electronics': what the add-in last asked Fusion to open, from the journal."""
    try:
        with open(output / 'manifest.journal', 'rb') as stream:
            lines = stream.read().splitlines()
    except OSError:
        return 'drawing'
    for line in reversed(lines):
        try:
            record = json.loads(line.decode('utf-8'))
        except ValueError:
            continue
        if isinstance(record, dict) and record.get('event') == 'electronics-start':
            return 'electronics'
        break
    return 'drawing'


def drawing_since(output):
    """When (time.time()) the add-in last asked Fusion to open a drawing that has not finished, from
    the last line of manifest.journal; None when no drawing is in progress. No names are read out."""
    try:
        with open(output / 'manifest.journal', 'rb') as stream:
            lines = stream.read().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            record = json.loads(line.decode('utf-8'))
        except ValueError:
            continue  # a line cut short by a crash
        if isinstance(record, dict) and record.get('event') in ('drawing-start', 'electronics-start'):
            started = record.get('started')
            return started if isinstance(started, (int, float)) and not isinstance(started, bool) else None
        return None
    return None


def exporting(installed, now=None):
    """Whether the running add-in says an export is running now (a fresh heartbeat with busy set)."""
    return _installer().read_busy(installed / 'autorun.alive', now, ALIVE_SECONDS)


def choose_addin(installed, source=None):
    """(install, line): whether to copy this checkout's add-in over the installed one, and one
    line saying which add-in is used. Installed only when none is there or the installed one is
    older by version; never downgraded; one of the same version is kept (its files may differ:
    a test build, an edited checkout), since which is newer cannot be told.

    The installed copy is judged by its files, not by its install-stamp.json, which may be
    missing (copied by hand) or old: the same files are the same add-in. The same files with
    another version in the manifest (an install that copied everything but the manifest and the
    stamp) are this checkout with a stale label: the label is corrected, and the line says so."""
    installer = _installer()
    source = Path(source or REPO / 'FusionBulkExport')
    mine = installer.manifest_version(source)
    theirs = installer.manifest_version(installed)
    if theirs is None and installed.exists():
        return True, 'Repairing the installed add-in from this checkout (%s): its manifest is missing or unreadable.' % mine
    if theirs is None:
        return True, 'Installing the add-in %s from this checkout (none was installed).' % mine
    if installer.content_hash(installed) == installer.content_hash(source):
        return False, 'Using the installed add-in %s (the same as this checkout).' % theirs
    mine_key, theirs_key = installer.version_key(mine), installer.version_key(theirs)
    if mine_key and theirs_key and theirs_key > mine_key:
        return False, ('Using the installed add-in %s: it is newer than this checkout (%s) and is never '
                       'downgraded.' % (theirs, mine))
    label = (installer.MANIFEST,)
    if installer.content_hash(installed, leave_out=label) == installer.content_hash(source, leave_out=label):
        return True, ('The installed add-in has the files of this checkout (%s) but an out-of-date version label '
                      '(%s); correcting the label.' % (mine, theirs))
    mine_key, theirs_key = installer.version_key(mine), installer.version_key(theirs)
    stamp = installer.read_stamp(installed)
    if (stamp and stamp.get('sha256') != installer.content_hash(installed)
            and mine_key and theirs_key and mine_key >= theirs_key):
        return True, 'Repairing an incomplete installed add-in from this checkout (%s).' % mine

    if mine_key is None or theirs_key is None:
        return False, ('The installed add-in has an unknown version; kept it. '
                       'Run scripts/install.py to replace it with this checkout.')
    if mine_key > theirs_key:
        return True, 'Updating the installed add-in %s to %s from this checkout.' % (theirs, mine)
    if mine_key != theirs_key:
        return False, ('Using the installed add-in %s: it is newer than this checkout (%s) and is never '
                       'downgraded.' % (theirs, mine))
    return False, ('Using the installed add-in %s: installed copy differs from this checkout; kept the installed '
                   'one; run scripts/install.py to replace it.' % theirs)


def update_addin(installed, source=None):
    try:
        return _update_addin(installed, source)
    except OSError:
        raise SystemExit('Cannot read or update the add-in. Close Fusion, check that the add-ins folder is '
                         'writable, and run scripts/autorun.py again.') from None


def _update_addin(installed, source=None):
    """Install this checkout's add-in when choose_addin() says so, unless an export is running
    in Fusion (then nothing is replaced at all). Prints one line; returns whether it copied."""
    if exporting(installed):
        print('An export is running in Fusion: the installed add-in is used as it is (%s).'
              % (_installer().manifest_version(installed) or 'unknown version'), flush=True)
        return False
    _installer().recover(installed.parent)
    copy, line = choose_addin(installed, source)
    if not copy:
        print(line, flush=True)
        return False
    try:
        _installer().install(installed.parent, Path(source or REPO / 'FusionBulkExport'), preserve_runtime=True)
    except PermissionError:
        raise SystemExit('Fusion has the add-in files open. Close Fusion and retry; the installed copy was kept.')
    print(line, flush=True)
    return True


def check_output(output):
    """The output folder as an absolute path, never resolved: a mapped network drive (X:) keeps
    its letter (resolve() gives its \\\\server\\share path on Windows). Its length is not limited:
    the add-in writes long paths itself (and says so if a folder cannot be used)."""
    path = Path(os.path.normpath(os.path.abspath(os.path.expanduser(str(output)))))
    if path.exists() and not path.is_dir():
        raise SystemExit('OUTPUT must be a folder, not a file. Choose another output folder.')
    return path


def folder_map(values):
    """--folder values as {project id: [paths or {"id": folder id}]}: ID:Path/To/Folder by
    names, or ID:id=FOLDER_ID by the folder's id (from inventory.json's folder_ids), which also
    works for a folder whose name holds "/"."""
    folders = {}
    for value in values or []:
        project, sep, path = value.partition(':')
        if path.startswith('id='):
            if not sep or not project or not path[3:]:
                raise SystemExit('--folder needs PROJECT_ID:id=FOLDER_ID, got ' + repr(value))
            folders.setdefault(project, []).append(dict(id=path[3:]))
            continue
        if not sep or not project or not path.strip('/'):
            raise SystemExit('--folder needs PROJECT_ID:Folder/Subfolder or PROJECT_ID:id=FOLDER_ID, got '
                             + repr(value))
        folders.setdefault(project, []).append(path.strip('/'))
    return folders or None





def make_output(output):
    """Create the output folder, or stop with one plain line saying why it cannot be. True when
    this call created it (so a rejected job can take it away again: drop_new_output)."""
    existed = output.is_dir()
    try:
        output.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise SystemExit('The output folder cannot be created: %s (%s). Choose another folder.'
                         % (output, error.strerror or type(error).__name__))
    return not existed


def drop_new_output(output):
    """Remove the output folder this command just created, if it is still empty (a job the
    add-in rejected leaves nothing behind). A folder with anything in it is never touched."""
    try:
        output.rmdir()  # only an empty folder can go
    except OSError:
        pass


def root_problem(output, name=None):
    """Why output cannot be an export's folder on this system (the add-in's own rule), or None."""
    package = REPO / 'FusionBulkExport'
    if str(package) not in sys.path:
        sys.path.insert(0, str(package))
    from fusion_bulk_export.names import output_root_problem
    return output_root_problem(output, 'win32' if (name or system()) == 'Windows' else 'darwin')


def install(installed, output, mode, projects=None, limit=None, folders=None, designs_only=False, step=True,
            older_versions='move', tool_libraries=True, f3z_bundles=False, drawings=False, drawing_formats=None, retry_drawings=False, design_formats=None, details=False,
            electronics=False, retry_electronics=False, recent_first=False, cloud_versions=None):
    """Put the job in place (after updating the add-in when needed); True when the output folder
    was created for it."""
    created = make_output(output)
    if not exporting(installed):
        # A running export may be writing to this very folder (its STOP, its result): left alone
        # then. wait() only takes a result written after this command started.
        for stale in ('autorun-result.json', 'STOP'):
            try:
                (output / stale).unlink()
            except FileNotFoundError:
                pass
    update_addin(installed)
    for stale in ('startup-error.txt', 'autorun-output/autorun-result.json'):
        try:
            (installed / stale).unlink()
        except FileNotFoundError:
            pass
    config = dict(output=str(output), mode=mode)
    if projects:
        config['projects'] = projects
    if folders:
        config['folders'] = folders
    if limit:
        config['limit'] = limit
    if details:
        config['details'] = True
    config['design_formats'] = design_formats or []
    config.update(drawings=drawings, drawing_formats=drawing_formats or ['dxf', 'dwg', 'pdf'], retry_drawings=retry_drawings)
    if electronics:
        config['electronics'] = True
    if retry_electronics:
        config['retry_electronics'] = True
    if recent_first and mode == 'export':
        config['recent_first'] = True  # the add-in's default is false
    if designs_only:
        config['designs_only'] = True
    if not step:
        config['step'] = False
    if older_versions != 'move':
        config['older_versions'] = older_versions  # the add-in's default is "move"
    if cloud_versions:
        config['cloud_versions'] = cloud_versions  # the add-in's default is 0 (none)
    if tool_libraries is not True and mode == 'export':
        config['tool_libraries'] = tool_libraries  # false, or "only"; the add-in's default is true
    if f3z_bundles and mode == 'export':
        config['f3z_bundles'] = True  # the add-in's default is false
    if not memory_guard_wanted():
        config['memory_guard'] = False
    experiment = linked_copies_experiment()
    if experiment:
        config['experiment_linked_copies'] = experiment
    (installed / 'autorun.json').write_text(json.dumps(config, indent=2) + '\n', encoding='utf-8')
    return created


MEMORY_GUARD_ENV = 'FUSION_BULK_EXPORT_MEMORY_GUARD'  # the add-in's core.MEMORY_GUARD_ENV


def memory_guard_wanted(environ=None):
    """False when this command's environment switches the memory guard off (off, 0, false, no):
    the job then tells the add-in, whose own environment (Fusion's) is out of reach here."""
    value = (os.environ if environ is None else environ).get(MEMORY_GUARD_ENV)
    return not (value is not None and value.strip().lower() in ('off', '0', 'false', 'no'))


# Testing only, not for users: the add-in's core.LINKED_COPIES_ENV. Passed on in the job like
# MEMORY_GUARD_ENV, so a test run started here can switch the experimental copies with linked
# parts on ("1", "innermost", or "compute"); unset or anything else leaves them off.
LINKED_COPIES_ENV = 'FUSION_BULK_EXPORT_EXPERIMENT_LINKED_COPIES'
LINKED_COPIES_VALUES = ('1', 'both', 'innermost', 'compute')  # the add-in's core.LINK_RECIPES


def linked_copies_experiment(environ=None):
    """The LINKED_COPIES_ENV value to pass on in the job (lower case), or None (not set or not
    a value the add-in knows: off)."""
    value = (os.environ if environ is None else environ).get(LINKED_COPIES_ENV)
    value = value.strip().lower() if isinstance(value, str) else None
    return value if value in LINKED_COPIES_VALUES else None


ACCOUNT_CHANGED_LINE = ("Stopped by itself (account_changed): a design's version or date in the Fusion account "
                        "changed while it was exported with its linked parts. Do not run again; check the "
                        "design's version history in Fusion and report it (export.log in the output folder).")
STEP_OFF_NOTE = 'STEP files were not requested for this export.'  # the add-in's core.STEP_OFF_NOTE
# The add-in's core.ARCHIVE_OFF_NOTE.
ARCHIVE_OFF_NOTE = 'Only STEP files were requested for this export: no .f3d files were written.'
LOW_MEMORY_NOTE = 'This computer was low on memory during the export; closing other programs may speed it up.'


OLDER_FOLDER = 'Older versions'  # the add-in's names.OLDER_FOLDER
TOOL_FOLDER = 'Tool libraries'   # the add-in's names.TOOL_FOLDER
TOOL_LIBRARIES_ONLY = 'only'     # the add-in's autorun.TOOL_LIBRARIES_ONLY


def tool_library_lines(tally):
    """The run's tool libraries in words (counts only), from the result's "tool_libraries"."""
    if not isinstance(tally, dict):
        return []
    if tally.get('warning'):
        warning = tally['warning']
        if warning != package_module('toollibs').NO_CAM:
            warning = 'Could not read tool libraries.'
        return ['Tool libraries: not exported. ' + warning]
    parts = []
    if tally.get('exported'):
        parts.append('exported %s (%s)' % (plural(tally['exported'], 'tool library'),
                                           plural(tally.get('tools_exported') or 0, 'tool')))
    if tally.get('moved'):
        parts.append('%d moved' % tally['moved'])
    if tally.get('up_to_date'):
        parts.append('%d already up to date' % tally['up_to_date'])
    for key, words in (('moved', 'previous %s moved to ' + OLDER_FOLDER), ('kept', 'previous %s kept beside'),
                       ('removed', 'previous %s replaced')):
        if tally.get(key):
            parts.append('%d %s' % (tally[key], words % form(tally[key], 'copy')))
    if tally.get('failed'):
        parts.append('%d failed (see the report)' % tally['failed'])
    if tally.get('unreadable'):
        parts.append('%s could not be read' % plural(tally['unreadable'], 'location or folder', 'locations or folders'))
    return ['Tool libraries: ' + (join_list(parts) if parts else 'none of your own found')]


def removed_text(versions, files):
    """'Deleted 2 older versions (5 files).' (the add-in's report.removed_text)"""
    return 'Deleted %s (%s).' % (plural(versions, 'older version'), plural(files, 'file'))


def moved_text(versions, files):
    """'Moved 2 older versions (5 files) to Older versions.' (the add-in's report.moved_text)"""
    return 'Moved %s (%s) to %s.' % (plural(versions, 'older version'), plural(files, 'file'), OLDER_FOLDER)


def count_line(counts, drawing_formats=None):
    """The run's counts in words; results of versions before 0.3 had done/failed/skipped."""
    if 'exported' in counts:
        unchanged = counts.get('files_up_to_date', 0)
        unsupported = counts.get('unsupported', 0)
        return ('Counts: %s exported now, %s already up to date, %s saved%s, %d skipped, %d failed%s'
                % (plural(counts.get('exported', 0), 'design'), plural(counts.get('up_to_date', 0), 'design'), plural(counts.get('files', 0), 'other file'),
                   ', %s already up to date' % plural(unchanged, 'other file') if unchanged else '',
                   counts.get('skipped', 0), counts.get('failed', 0),
                   ("; %s can't be exported by an add-in (electronics)" % plural(unsupported, 'file')
                    if unsupported else ''))) + ('; Exported %s (%s).' % (plural(counts['drawings'], 'drawing'), package_module('report').drawing_formats_text(drawing_formats))
                                if counts.get('drawings') else '') + ('; %d designs moved' % counts['moved'] if counts.get('moved') else '') + (
                '; Exported %s.' % plural(counts['electronics'], 'electronics file') if counts.get('electronics') else '') + (
                '; Exported %s.' % plural(counts['versions'], 'earlier version') if counts.get('versions') else '')
    if not counts:
        return 'No totals recorded for the last export.'
    return 'Last export: ' + join_list([
        plural(counts.get('done', 0), 'item') + ' saved',
        plural(counts.get('skipped', 0), 'item') + ' skipped',
        plural(counts.get('failed', 0), 'item') + ' failed']) + '.'


def memory_line(facts):
    """'Fusion memory: 1.4 GB at the end (at most 1.6 GB, 0.8 GB at the start)' from the result's
    memory facts, or None when the add-in did not measure it."""
    facts = facts if isinstance(facts, dict) else {}
    size = lambda key: None if not isinstance(facts.get(key), int) else '%.1f GB' % (facts[key] / float(1 << 30))
    last, peak, start = size('last_rss'), size('peak_rss'), size('start_rss')
    if last is None:
        return None
    more = [text for text in ('at most ' + peak if peak else None, start + ' at the start' if start else None) if text]
    return 'Fusion memory: %s at the end%s' % (last, ' (%s)' % join_list(more) if more else '')


def folder_memory_line(manifest):
    """The Fusion memory line over every run into this folder (each launch is a run: a long
    export resumed after stops is several), from the manifest's runs: the last run's end, the
    highest of all, the first run's start. None when no run measured it."""
    measured = [run['memory'] for run in (manifest or {}).get('runs') or []
                if isinstance(run, dict) and isinstance(run.get('memory'), dict)
                and isinstance(run['memory'].get('last_rss'), int)]
    if len(measured) < 2:
        return memory_line(measured[0]) if measured else None
    size = lambda value: '%.1f GB' % (value / float(1 << 30))
    peaks = [facts['peak_rss'] for facts in measured if isinstance(facts.get('peak_rss'), int)]
    first = measured[0].get('start_rss')
    more = []
    if peaks:
        more.append('at most %s over the %d runs into this folder' % (size(max(peaks)), len(measured)))
    if isinstance(first, int):
        more.append('%s at the start of the first' % size(first))
    return 'Fusion memory: %s at the end%s' % (size(measured[-1]['last_rss']), ' (%s)' % join_list(more) if more else '')


def status_run_facts(run, facts):
    """Copy only known numeric fields; never pass through private strings or keys."""
    def numbers(source, keys):
        return {key: int(source[key]) if isinstance(source[key], bool) else source[key]
                for key in keys if isinstance(source.get(key), (int, float))
                and math.isfinite(source[key]) and source[key] >= 0}
    facts['counts'] = numbers(run.get('counts') or {},
        ('moved', 'exported', 'up_to_date', 'renamed', 'files', 'files_up_to_date', 'skipped', 'failed',
         'unsupported', 'drawings', 'drawings_up_to_date', 'electronics', 'electronics_up_to_date',
         'versions', 'versions_up_to_date',
         'done'))
    facts.update(numbers(run, ('found', 'bytes', 'free_bytes', 'low_memory', 'low_space', 'step', 'archive',
                               'unfinished_uploads', 'versions_unlisted')))
    facts['canceled'] = int(bool(run.get('canceled', run.get('cancelled'))))
    facts['errors'] = len(run.get('errors') or [])
    discovery = run.get('discovery_errors', 0)
    facts['discovery_errors'] = len(discovery) if isinstance(discovery, list) else (discovery if isinstance(discovery, int) else 0)
    left_out = (sum(p.get('items') or 0 for p in discovery if isinstance(p, dict))
                if isinstance(discovery, list) else run.get('unreadable_items'))
    facts['unreadable_items'] = left_out if isinstance(left_out, int) else 0
    facts['tool_libraries_warning'] = int(bool((run.get('tool_libraries') or {}).get('warning')))
    code = run.get('stopped_code')
    facts['stop_reason'] = {key: int(code == key) for key in
        ('memory', 'account_changed', 'failing', 'disk_full', 'output_missing', 'output_unwritable')}
    facts['stopped'] = int(bool(code or run.get('stopped_reason')))
    for key, keys in (('moved', ('versions', 'files', 'kept', 'errors')),
                      ('removed', ('versions', 'files', 'kept', 'errors')),
                      ('tool_libraries', ('exported', 'tools_exported', 'up_to_date', 'moved',
                                          'kept', 'removed', 'failed', 'unreadable')),
                      ('memory', ('last_rss', 'peak_rss', 'start_rss'))):
        facts[key] = numbers(run.get(key) or {}, keys)


# Public numeric codes: keep these stable for status --json consumers.
LIVE_STEP_CODES = dict(references=1, link_tree=2, open=3, inspect=4, f3d=5,
                       step=6, formats=7, close=8, thumbnail=9)


def live_progress(output):
    """Read advisory progress only while its export lock is live; never expose file text."""
    try:
        lock = package_module('lock').FolderLock(output)
        owner = lock.facts()
        if not owner or lock.stale():
            return None
        current = json.loads((output / 'progress.json').read_text(encoding='utf-8'))
        if not isinstance(current, dict):
            return None
        code = LIVE_STEP_CODES.get(current.get('step'))
        started, began, now = current.get('started'), owner.get('started'), time.time()
        if (not code or type(started) not in (int, float) or type(began) not in (int, float)
                or not all(math.isfinite(value) for value in (started, began, now))
                or not began <= started <= now):
            return None
        facts, left = dict(code=code, seconds=int(now - started)), current.get('minutes_left')
        if type(left) is int and 0 < left < 10 ** 6:
            facts['minutes_left'] = left
        return facts
    except (OSError, ValueError, TypeError, OverflowError):
        return None


# Notes of the report's summary that status gives in its own words.
REPEATED_NOTE = re.compile(r'Exported \d+ (drawing|electronics)|Run again to carry on|\d+ (folders?|items?) could not be read'
                           r'|.* older versions of linked designs \(|.* took Fusion over a minute'
                           r'|.* It is not a failure; the report lists (it|them)')


def stop_line(code):
    if code == 'account_changed':
        return ACCOUNT_CHANGED_LINE
    steps = package_module('errors').NEXT_STEP
    action = steps.get(code, 'Run export again to carry on.')
    code = code if code in steps else 'unknown'
    return 'Stopped by itself (%s): %s' % (code, action)


INTERRUPTED_EXPORT_LINE = 'Export was interrupted. Run the same export command again to carry on.'


def export_interrupted(output):
    """A leftover lock proves interruption only when its owner is no longer live."""
    lock = package_module('lock').FolderLock(output)
    return Path(lock.path).exists() and lock.stale()


NOT_COMPLETE_LINE = ('Not complete: some folders or items could not be read and were left out. Run the same command '
                     'again to try them.')


def unreadable_lines(facts):
    """After the "Unreadable folders" count, which counts a folder with items left out once too."""
    if not facts.get('discovery_errors'):
        return []
    left_out = facts.get('unreadable_items')
    return (['Unreadable items: %d' % left_out] if left_out else []) + [NOT_COMPLETE_LINE]


def last_export(whole, report):
    """(the last export's own gaps, all earlier ones' records) for status. report, the last job's
    result, may be about something else than the last export in the manifest: an inventory or a job that
    never got to export came after it, or an export from Fusion's toolbar came after the job. The gaps are
    {} when report has the right ones."""
    gaps = package_module('gaps')
    run = (whole.get('runs') or [{}])[-1]
    began, ended = (report or {}).get('started'), (report or {}).get('finished')
    started = run.get('started')
    if not all(isinstance(when, str) for when in (began, ended, started)):
        return {}, gaps.earlier_gaps(whole)
    if started < began:
        return {}, gaps.earlier_gaps(whole, last_run_too=True)
    if started <= ended and 'discovery_errors' in report:
        return {}, gaps.earlier_gaps(whole)
    own = dict(discovery_errors=run.get('discovery_errors') or [])
    if run.get('unfinished_uploads'):
        own['unfinished_uploads'] = run['unfinished_uploads']
    return own, gaps.earlier_gaps(whole)


def earlier_lines(records, facts):
    """What earlier exports missed: one line, and its counts in facts."""
    counts = package_module('gaps').gap_counts(records)
    facts.update(counts)
    line = words().earlier_line(counts)
    return [line] if line else []


def summary(output, facts=None):
    """Counts only: manifests and logs hold design names, which stay private."""
    facts = {} if facts is None else facts
    facts.update(stop_requested=int((output / 'STOP').exists()), report_available=int((output / 'index.html').is_file()))
    lines = [INTERRUPTED_EXPORT_LINE] if export_interrupted(output) else []
    try:
        busy = json.loads((output / 'fusion-busy.json').read_text(encoding='utf-8'))
        age = time.time() - (output / 'fusion-busy.json').stat().st_mtime
        if (busy.get('kind') in ('open', 'export', 'close', 'listing', 'references')
                and -package_module('lock').WRITING_SECONDS < age < 30):
            seconds = int(busy['seconds'])
            if seconds < 900:
                raise ValueError('Not a prolonged call')
            facts['fusion_call_seconds'] = seconds
            doing = dict(open='opening a design', export='exporting a design', close='closing a design',
                         listing='listing folders', references='reading links between designs')[busy['kind']]
            lines.append('Fusion has been %s for %d minutes. Large designs can take this long. If nothing changes '
                         'for much longer, save your work, quit Fusion, and run the same export again: it carries on.'
                         % (doing, seconds // 60))
    except (OSError, ValueError, TypeError, KeyError):
        pass
    result = output / 'autorun-result.json'
    earlier = []
    if result.is_file():
        report = json.loads(result.read_text(encoding='utf-8'))
        recorded = None
        if (output / 'manifest.json').is_file():
            try:
                recorded = package_checks().read_manifest(output)
                own, earlier = last_export(recorded, report)
                if own:
                    for key in ('unreadable_items', 'unfinished_uploads'):
                        report.pop(key, None)
                    report.update(own)
            except (OSError, ValueError):
                pass
        lines.append('Result: mode %s, finished %s, Fusion %s' % (
            report.get('mode'), report.get('finished'), report.get('fusion_version')))
        status_run_facts(report, facts)
        counts = dict(report.get('counts') or {})
        if (output / 'manifest.json').is_file():
            counts = {key: value for key, value in counts.items() if key not in ('drawings', 'electronics', 'versions')}
        lines.append(count_line(counts, report.get('drawing_formats')))
        if report.get('stopped_code') == 'memory':
            lines.append('Stopped by itself (memory): Fusion is using a lot of memory. Restart Fusion, then run '
                         'export again to carry on.')
        elif report.get('stopped_code') == 'account_changed':
            lines.append(ACCOUNT_CHANGED_LINE)
        elif report.get('stopped_code') or report.get('stopped_reason'):
            lines.append(stop_line(report.get('stopped_code')))
        if report.get('step') is False:
            lines.append(STEP_OFF_NOTE)
        if report.get('archive') is False:
            lines.append(ARCHIVE_OFF_NOTE)
        for key, text, verb in (('moved', moved_text, 'moved'), ('removed', removed_text, 'deleted')):
            tally = report.get(key) or {}
            if tally.get('versions'):
                lines.append(text(tally['versions'], tally.get('files', 0)))
            if tally.get('kept'):
                lines.append('Kept: %s changed since %s exported (not %s)'
                             % (plural(tally['kept'], 'older version'), form(tally['kept'], 'it was', 'they were'),
                                verb))
            if tally.get('errors'):
                lines.append('Not %s: %s (the next run tries again)' % (verb, plural(tally['errors'], 'older version')))
        lines += tool_library_lines(report.get('tool_libraries'))
        if isinstance(report.get('f3z'), dict):
            lines += package_module('f3z').tally_lines(report['f3z'])
        if report.get('low_memory') and report.get('stopped_code') != 'memory':
            lines.append('Note: ' + LOW_MEMORY_NOTE)
        if report.get('low_space'):
            lines.append('Low disk space: %d MB free' % ((report.get('free_bytes') or 0) >> 20))
        memory = folder_memory_line(recorded) if recorded is not None else None
        memory = memory or memory_line(report.get('memory'))
        if memory:
            lines.append(memory)
        if 'canceled' in report or 'cancelled' in report:
            # `cancelled` alone: a result written by 0.4.2 or earlier.
            report['canceled'] = report.get('canceled', report.get('cancelled'))
        for key in ('found', 'canceled', 'discovery_errors', 'bytes'):
            if key in report:
                if key != 'bytes' or not (output / 'manifest.json').is_file():
                    value = report[key]
                    if key == 'discovery_errors' and isinstance(value, list):
                        value = len(value)
                    lines.append({'found': 'Items found: %s', 'canceled': 'Export paused: %s',
                                  'discovery_errors': 'Unreadable folders: %s',
                                  'bytes': 'Total saved: %s bytes'}[key] % (
                                      ('yes' if report[key] else 'no') if key == 'canceled' else value))
        lines += unreadable_lines(facts)
        lines += earlier_lines(earlier, facts)
        lines.append('Errors: %d' % len(report.get('errors', [])))
    manifest = output / 'manifest.json'
    if manifest.is_file():
        # With manifest.journal: the items finished since manifest.json was last written in full.
        whole = package_checks().read_manifest(output)
        entries = whole.get('entries', [])
        latest = (whole.get('runs') or [{}])[-1]
        if not result.is_file():
            status_run_facts(latest, facts)
            earlier = package_module('gaps').earlier_gaps(whole)
        whole['earlier_gaps'] = earlier  # what the report's notes below say too
        facts['canceled'] = int(bool(latest.get('canceled', latest.get('cancelled')) or facts.get('canceled')))
        measured = [run['memory'] for run in whole.get('runs') or []
                    if isinstance(run.get('memory'), dict) and isinstance(run['memory'].get('last_rss'), int)]
        if measured:
            facts['memory'] = dict(last_rss=measured[-1]['last_rss'], runs=len(measured))
            peaks = [item['peak_rss'] for item in measured if isinstance(item.get('peak_rss'), int)]
            if peaks:
                facts['memory']['peak_rss'] = max(peaks)
            if isinstance(measured[0].get('start_rss'), int):
                facts['memory']['start_rss'] = measured[0]['start_rss']
        facts['groups'] = {}
        # The result file may not exist yet after a stop or interrupted first run.
        if not result.is_file():
            lines.append(count_line({key: value for key, value in (latest.get('counts') or {}).items()
                                     if key not in ('drawings', 'electronics', 'versions')}, latest.get('drawing_formats')))
            if latest.get('stopped_code'):
                lines.append(stop_line(latest['stopped_code']))
            if 'discovery_errors' in latest:
                lines.append('Unreadable folders: %d' % len(latest.get('discovery_errors') or []))
                lines += unreadable_lines(facts)
            lines += earlier_lines(earlier, facts)
        if latest.get('canceled', latest.get('cancelled')):
            lines.append('Canceled; run export again to carry on.')
        # Use the same notes as the dialog and HTML, without exposing library API errors.
        note_info = dict(latest)
        if result.is_file():
            note_info.update({key: value for key, value in report.items()
                              if key != 'discovery_errors'})
            if 'discovery_errors' not in note_info and isinstance(report.get('discovery_errors'), int):
                note_info['discovery_errors'] = report['discovery_errors']
            if not report.get('unfinished_uploads'):
                note_info.pop('unfinished_uploads', None)
        libraries_tally = dict(note_info.get('tool_libraries') or {})
        if libraries_tally.get('warning'):
            libraries_tally['warning'] = 'Could not read tool libraries.'
        note_info['tool_libraries'] = libraries_tally
        # Bundle errors can contain filesystem paths from the API.
        if isinstance(note_info.get('f3z'), dict):
            note_info['f3z'] = dict(note_info['f3z'])
            if note_info['f3z'].get('error'):
                note_info['f3z']['error'] = 'see the report'
        reporter = package_module('report')
        data = reporter.summary(note_info.get('counts') or {}, note_info, whole, '')
        # Every note of the report is shown, except those status says in a line of its own.
        inserted = reporter.inserted_designs(whole)
        repeats = {package_module('errors').NEXT_STEP.get(note_info.get('stopped_code')),
                   reporter.assemblies_note(inserted, whole, note_info) if inserted else None}
        if any(line.startswith('Tool libraries') for line in lines):
            repeats.update(package_module('toollibs').summary_notes(dict(libraries_tally, cancelled=False)))
        for note in data['notes']:
            if note not in repeats and not REPEATED_NOTE.match(note) and not any(note.rstrip('.') in line for line in lines):
                lines.append(note)

        libraries = [e for e in whole.get('tool_libraries') or [] if isinstance(e, dict)]
        if libraries:
            done = [e for e in libraries if e.get('status') == 'done']
            failed = sum(1 for e in libraries if e.get('status') == 'failed')
            facts['folder_tool_libraries'] = dict(done=len(done), failed=failed,
                                                   tools=sum(e.get('tools') or 0 for e in done))
            lines.append('Tool libraries in this folder: %s (%s)%s' % (
                plural(len(done), 'tool library'), plural(sum(e.get('tools') or 0 for e in done), 'tool'),
                ', %d failed' % failed if failed else ''))
        size = sum(f.get('bytes', 0) for e in entries if e.get('status') == 'done' for f in e.get('files', []))
        facts['bytes'] = size
        for label, kind in (('Manifest', None), ('Designs', 'design'), ('Drawings', 'drawing'),
                            ('Electronics', 'electronics'), ('Earlier versions', 'version'), ('Other files', 'file')):
            chosen = [e for e in entries if kind is None or (e.get('kind') or 'design') == kind]
            if kind is not None and not chosen:
                continue
            statuses = {}
            for entry in chosen:
                state = entry.get('status')
                if state not in ('done', 'failed', 'skipped', 'unsupported', 'crashed', 'moved', 'removed'):
                    state = 'unknown'
                statuses[state] = statuses.get(state, 0) + 1
            facts['groups'][{None: 'manifest', 'design': 'designs', 'drawing': 'drawings', 'electronics': 'electronics', 'version': 'versions', 'file': 'files'}[kind]] = dict(entries=len(chosen), **{key: statuses.get(key, 0) for key in ('done', 'failed', 'skipped', 'unsupported', 'crashed', 'moved', 'removed')})
            if kind is not None:
                tally = words().join_list(['%d %s' % (statuses[key], {'done': 'saved', 'unsupported': 'not supported'}.get(key, key))
                                            for key in sorted(statuses)])
                lines.append('%s in this folder: %s' % (label, tally))
        lines.append('Total saved: %d bytes' % size)
        drawings = [e for e in entries if e.get('kind') == 'drawing']
        run_counts = latest.get('counts') or {}
        if run_counts.get('moved') or run_counts.get('renamed'):
            lines.append('Moved this run: %d; renamed: %d' % (
                run_counts.get('moved', 0), run_counts.get('renamed', 0)))
        move_errors = sum(1 for e in entries if (e.get('kind') or 'design') == 'design'
                          and (e.get('relocate_error') or e.get('rename_error')))
        facts['move_errors'] = move_errors
        if move_errors:
            lines.append('%d designs could not be moved or renamed (a file in the way or in use); the next run tries again'
                         % move_errors)
        if drawings or run_counts.get('drawings') or run_counts.get('drawings_up_to_date'):
            lines.append('Drawings this run: %d exported, %d up to date' % (
                run_counts.get('drawings', 0), run_counts.get('drawings_up_to_date', 0)))
        boards = [e for e in entries if e.get('kind') == 'electronics']
        if boards or run_counts.get('electronics') or run_counts.get('electronics_up_to_date'):
            lines.append('Electronics this run: %d exported, %d up to date' % (
                run_counts.get('electronics', 0), run_counts.get('electronics_up_to_date', 0)))
        if run_counts.get('versions') or run_counts.get('versions_up_to_date'):
            lines.append('Earlier versions this run: %d exported, %d up to date' % (
                run_counts.get('versions', 0), run_counts.get('versions_up_to_date', 0)))
        problems = sum(1 for e in entries if (e.get('kind') or 'design') == 'design' and e.get('status') == 'done'
                       and (e.get('format_errors') or e.get('unavailable_formats')))
        facts['format_problems'] = problems
        if problems:
            lines.append('Format problems: %s with a format that was not saved (see the report)'
                         % plural(problems, 'design'))
        for status, files, label in (('moved', 'moved_files', 'Older versions moved to the %s folder' % OLDER_FOLDER),
                                     ('removed', 'removed_files', 'Older versions deleted from this folder')):
            gone = [e for e in entries if e.get('status') == status]
            if gone:
                lines.append('%s: %s (%s)'
                             % (label, len(gone), plural(sum(len(e.get(files) or []) for e in gone), 'file')))
        unsupported = sum(1 for e in entries if e.get('status') == 'unsupported' or (
            e.get('status') == 'skipped' and e.get('kind') == 'file'
            and str(e.get('error') or '').startswith('Fusion cannot export this file type')))
        facts['unsupported'] = unsupported
        if unsupported:
            lines.append("Not supported: %s can't be exported by an add-in (electronics); %s not %s"
                         % (plural(unsupported, 'file'), form(unsupported, 'it is', 'they are'),
                            form(unsupported, 'a failure', 'failures')))
        entry_step = package_checks().entry_step
        steps = [entry_step(e) for e in entries if e.get('status') == 'done']
        warned = package_module('report').warned(whole)
        facts['warnings'] = warned
        if warned:
            lines.append('Warnings: %s exported with a warning (see the report)' % plural(warned, 'item'))
        hidden = sum(1 for step in steps if step['hidden_left_out'])
        facts['hidden_bodies_left_out'] = hidden
        if hidden:
            lines.append('Note: %s %s a STEP file without %s hidden bodies (this version of Fusion cannot '
                         'include them; the .f3d holds every body)' % (plural(hidden, 'design'), form(hidden, 'has'),
                                                                       form(hidden, 'its', 'their')))
        designs = [e for e in entries if (e.get('kind') or 'design') == 'design']
        broken = sum(1 for e in designs if e.get('status') == 'failed' and e.get('fusion_error') is not None)
        facts['links_failed'] = broken
        if broken:
            lines.append('Links: %s failed with a linked design missing or not opening (see the report). Fix the links in Fusion, then export again.'
                         % plural(broken, 'design'))
        unread = sum(1 for e in designs if e.get('status') == 'done' and e.get('references_unreadable'))
        facts['links_unreadable'] = unread
        if unread:
            lines.append('Warning: %s whose links to other designs could not be read; %s exported all the same'
                         % (plural(unread, 'design'), form(unread, 'it was', 'they were')))
        slow = sum(1 for e in entries if e.get('slow_seconds'))
        facts['slow'] = slow
        if slow:
            lines.append('Slow: %s took Fusion over a minute%s (the report lists %s)'
                         % (plural(slow, 'item'), '' if slow == 1 else ' each', form(slow, 'it', 'them')))
        slow_designs = words().slow_designs_line(entries)
        if slow_designs:
            lines.append(slow_designs)
        pauses = words().stall_line(latest)
        if pauses:
            lines.append(pauses)
        numeric = lambda values: {key: value for key, value in values.items()
                                  if isinstance(value, (int, float))}
        facts['pauses'] = numeric({key: latest[key] for key in ('stall_max_seconds', 'stalls_over_5s') if key in latest})
        seconds, designs_count = latest.get('step_seconds') or {}, latest.get('step_designs') or 0
        if designs_count and seconds:
            facts['timing'] = dict(designs=designs_count, total_seconds=round(sum(seconds.values()) / designs_count, 1),
                                   seconds_per_step={key: round(seconds.get(key, 0) / designs_count, 1)
                                                     for key, _ in words().STEP_LABELS})
            known = sum(seconds.get(key, 0) for key, _ in words().STEP_LABELS)
            facts['timing']['seconds_per_step']['other'] = round((sum(seconds.values()) - known) / designs_count, 1)
        inserted = package_checks().inserted_designs(whole)
        facts['assemblies'] = len(inserted)
        facts['assemblies_without_step'] = sum(
            not any(package_checks().file_role(f) == 'step' for f in item['entry'].get('files') or [])
            for item in inserted)
        missing_ids = {link['id'] for item in inserted for link in item['inserted']
                       if link['path'] is None and link['id'] is not None}
        facts['inserted_designs_missing'] = len(missing_ids) + sum(
            link['path'] is None and link['id'] is None for item in inserted for link in item['inserted'])
        for kind in ('drawing', 'electronics'):
            selected = [e for e in entries if e.get('kind') == kind]
            facts[kind + '_run'] = dict(exported=run_counts.get('drawings' if kind == 'drawing' else kind, 0),
                up_to_date=run_counts.get(('drawings' if kind == 'drawing' else kind) + '_up_to_date', 0),
                crashed=sum(e.get('status') == 'crashed' for e in selected),
                skipped=sum(e.get('status') in ('skipped', 'unsupported') for e in selected))

        facts['f3z'] = package_module('f3z').folder_counts(whole)
        hand = package_module('hand')
        by_hand = hand.counts(hand.items(whole, output))
        if by_hand:
            facts['saved_by_hand'] = by_hand
            lines += hand.count_lines(by_hand)
        timing = step_line((whole.get('runs') or [{}])[-1])
        if timing:
            lines.append(timing)
        hint = slow_step_hint((whole.get('runs') or [{}])[-1])
        if hint:
            lines.append(hint)
        stale = sum(1 for e in designs if e.get('references_out_of_date'))
        facts['links_out_of_date'] = stale
        if stale:
            lines.append('Note: %s with out-of-date links (exported as %s, not a failure)'
                         % (plural(stale, 'design'), form(stale, 'it is', 'they are')))
        assemblies = assemblies_line(whole)
        if assemblies:
            lines.append(assemblies)
    if not (facts.get('stop_reason') or {}).get('account_changed') and (
            (facts.get('counts') or {}).get('failed') or
            (facts.get('groups', {}).get('manifest') or {}).get('failed')):
        lines.append('Failed items: see the report for reasons, then export again to retry them.')
    current = live_progress(output)
    if current:
        facts['current_step'] = current
        label = next(key for key, code in LIVE_STEP_CODES.items() if code == current['code'])
        if current['seconds'] > 120:
            lines.append('Current step: ' + words().live_step(label, current['seconds']).replace(', ', ' for ', 1)
                         + ', still working')
        else:
            lines.append('Current step: ' + words().live_step(label, current['seconds']))
        left = words().time_left(current.get('minutes_left'))
        if left:
            lines.append(left)
    log = output / 'autorun.log'
    if log.is_file():
        # Only known counter lines: error lines can carry project or design names.
        safe = [l for l in log.read_text(encoding='utf-8').splitlines() if SAFE_LOG.match(l)]
        if safe:
            # The first word is not checked, and an inventory line's lowercase words could be a name.
            progress = safe[-1].split(' ', 1)[1]
            if not progress.startswith('inventory:'):
                lines.append('Last progress: ' + progress)
    if (output / 'index.html').is_file():
        lines.append('Report: open index.html in the export folder.')
    if (output / 'STOP').exists():
        lines.append('STOP is set; the export pauses between designs.')
    # Recovery comes before counts and timings, even when only a manifest survived.
    actions = [line for line in lines if line.startswith((
        'Stopped by itself', 'Canceled;', 'STOP is set', 'Links:', 'Failed items:',
        'Drawing export stopped:', 'Electronics export stopped:'))]
    return actions + [line for line in lines if line not in actions] or ['No export results in this folder yet.']


WAITING_LINE_SECONDS = 5  # an answer within this long (a rejected job) comes without "Waiting for"


class WaitTimeout(SystemExit):
    """The terminal stopped waiting; Fusion may still be working."""


def wait(installed, output, timeout, hint_after=MANUAL_HINT_SECONDS, sleep=time.sleep, clock=time.monotonic,
         running=None, stuck_after=STUCK_SECONDS):
    """Wait for this job's autorun-result.json and print its summary; the exit status. Once the
    add-in's heartbeat has been seen, a heartbeat gone stale while Fusion's process is gone too
    means Fusion closed or crashed mid-run: EXIT_FUSION_GONE. (A stale heartbeat alone is not:
    Fusion can be busy for minutes in one design.) One drawing in progress for stuck_after seconds
    stops the wait with EXIT_STUCK."""
    result = output / 'autorun-result.json'
    waiting = False  # the "Waiting for" line, printed only once an answer is not there at once
    previous = clock()
    elapsed = 0
    started_at = time.time() - 5
    hinted = False
    seen = False  # the add-in's heartbeat was fresh at some point while waiting
    lost = None   # since when the job is taken, the add-in idle, and no result written
    running = running or fusion_running

    def fresh(path):
        try:
            return path.stat().st_mtime >= started_at
        except OSError:
            return False
    def fresh_report(path):
        if not fresh(path):
            return None
        try:
            value = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None
        return value if isinstance(value, dict) else None

    while True:
        report = fresh_report(result)
        if report is not None:
            break
        now = clock()
        elapsed += max(0, now - previous)
        previous = now
        fallback = installed / 'autorun-output' / 'autorun-result.json'
        fallback_report = fresh_report(fallback)
        if fallback_report is not None:
            # The add-in could not use this job's configuration; its report went beside it.
            report = fallback_report
            if report.get('busy'):
                # Answered beside the add-in, never in the output folder (it may be the running export's).
                for error in report.get('errors', []):
                    print('Fusion is busy: ' + error.get('error', ''), flush=True)
                return 1
            if isinstance(report.get('counts'), dict):
                # It ran, but its output folder could not take the result.
                print(count_line(report['counts'], report.get('drawing_formats')), flush=True)
            errors = [str(error.get('error', '')) for error in report.get('errors', [])] or ['no reason given']
            for error in errors:
                print('The add-in rejected the job: ' + ' '.join(error.split()), flush=True)
            return 1
        if elapsed >= timeout:
            # A result can arrive between the first read and the deadline check.
            report = fresh_report(result)
            if report is not None:
                break
            raise WaitTimeout('Timed out waiting for Fusion. Check scripts/autorun.py status, then run the same command again.')
        if not waiting and elapsed >= WAITING_LINE_SECONDS:
            print('Waiting for Fusion (progress: autorun.log).', flush=True)
            waiting = True
        crash = installed / 'startup-error.txt'
        if crash.is_file():
            print('The add-in failed to start:\n' + crash.read_text(encoding='utf-8')
                  + '\nReport this startup error before trying again.', flush=True)
            return 1
        if not hinted and elapsed >= hint_after and not (installed / 'autorun.alive').exists():
            print(MANUAL_HINT, flush=True)
            hinted = True
        if alive(installed):
            seen = True
            beat = heartbeat(installed)
            # The heartbeat comes from a thread of its own, so it goes on while Fusion's main thread is
            # blocked inside one drawing's open for good (nothing inside Fusion can time that out).
            opened = drawing_since(output)
            if opened is not None and opened >= started_at and time.time() - opened >= stuck_after:
                STUCK_KIND[0] = started_kind(output)
                print(stuck_line(), flush=True)
                return EXIT_STUCK
            # The add-in took the job (it renames autorun.json as it starts) and is not running it,
            # yet no result appeared anywhere: it could not answer. Not waiting a day for nothing.
            # (Only with an add-in whose heartbeat says whether it is busy.)
            if 'busy' in beat and not beat.get('busy') and not (installed / 'autorun.json').exists():
                lost = clock() if lost is None else lost
                if clock() - lost >= LOST_JOB_SECONDS:
                    print(LOST_JOB_LINE, flush=True)
                    return 1
            else:
                lost = None
        elif seen and not running():
            print(GONE_LINE, flush=True)
            return EXIT_FUSION_GONE
        sleep(5)
    if report.get('busy'):
        for error in report.get('errors', []):
            print('Fusion is busy: ' + error.get('error', ''), flush=True)
        return 1
    for line in summary(output):
        print(line)
    if any(e.get('stage') == 'autorun' for e in report.get('errors', [])):
        if report.get('reason') == 'not_found':
            print('A requested selection was not found. Run inventory to check its current name or id.')
        return 1
    if report.get('stopped_code') == 'memory':
        print(MEMORY_LINE, flush=True)
        return EXIT_MEMORY
    if report.get('stopped_code'):
        return 1
    return 0


def design_formats(value):
    formats = value.lower().split(',')
    if any(f not in ('iges', 'sat', 'smt', 'stl', '3mf', 'obj', 'usd') for f in formats):
        raise argparse.ArgumentTypeError('Choose iges,sat,smt,stl,3mf,obj,usd')
    return list(dict.fromkeys(formats))


def drawing_formats(value):
    formats = value.lower().split(',')
    if not formats or any(f not in ('dxf', 'dwg', 'pdf') for f in formats):
        raise argparse.ArgumentTypeError('Choose dxf,dwg,pdf')
    return list(dict.fromkeys(formats))


def start(args):
    name = system()
    output = check_output(args.output)
    problem = root_problem(output, name)
    if problem:
        raise SystemExit(problem)
    installed = addins_dir(name) / 'FusionBulkExport'
    mode = getattr(args, 'restart_fusion', None) if args.command == 'export' else None
    if not mode:
        return run_job(args, name, output, installed)
    return with_restarts(lambda: run_job(args, name, output, installed, True), FusionProcess(name, installed),
                         output, force=mode == 'force', limit=getattr(args, 'max_restarts', MAX_RESTARTS))


def run_job(args, name, output, installed, restarting=False):
    with _installer().exclusive(installed.parent, 'terminal'):
        _installer().recover(installed.parent)
        return _run_job(args, name, output, installed, restarting)


def _run_job(args, name, output, installed, restarting=False):
    """Send the job to the add-in (opening Fusion if it is closed) and wait for its result. An
    output folder this command created and the job left empty (a rejected job) is removed again."""
    if exporting(installed):
        raise SystemExit('An export is running in Fusion; wait for it to finish, then retry.')
    watching = alive(installed)
    created = install(installed, output, args.command, getattr(args, 'project', None), getattr(args, 'limit', None),
                      folder_map(getattr(args, 'folder', None)), getattr(args, 'designs_only', False),
                      not getattr(args, 'no_step', False), getattr(args, 'older_versions', 'move'),
                      tool_libraries_choice(args), getattr(args, 'f3z', False), getattr(args, 'drawings', False) and not getattr(args, 'no_drawings', False),
                      getattr(args, 'drawing_formats', None), getattr(args, 'retry_drawings', False), getattr(args, 'formats', []), getattr(args, 'details', False),
                      getattr(args, 'electronics', False), getattr(args, 'retry_electronics', False),
                      getattr(args, 'recent_first', False),
                      **({'cloud_versions': args.cloud_versions} if getattr(args, 'cloud_versions', None) else {}))
    try:
        status = send(args, name, output, installed, watching)
    except WaitTimeout:
        if withdraw_job(installed, quiet=True):
            print('Timed out waiting for Fusion; the job was not started by Fusion and has been withdrawn.',
                  file=sys.stderr, flush=True)
        else:
            print('Timed out waiting for Fusion. Check scripts/autorun.py status, then run the same command again.',
                  file=sys.stderr, flush=True)
        return 1
    except KeyboardInterrupt:
        # Ctrl-C: one plain line, never a traceback. A job Fusion never took is withdrawn (that
        # says so); one it took goes on.
        if not withdraw_job(installed):
            print('Stopped waiting; the export goes on in Fusion ("autorun.py stop %s" pauses it).' % output,
                  file=sys.stderr, flush=True)
        return INTERRUPTED
    finally:
        withdraw_job(installed)
    if status == 1 and created:
        drop_new_output(output)
    if status == EXIT_STUCK and not restarting:
        print(stuck_quit_line(), flush=True)
    return status


def tool_libraries_choice(args):
    """The job's "tool_libraries" from the flags: True (the default), False, or "only"."""
    if getattr(args, 'tool_libraries_only', False):
        return TOOL_LIBRARIES_ONLY
    return not getattr(args, 'no_tool_libraries', False)


def send(args, name, output, installed, watching):
    """Wait for the job's result, opening Fusion first if it is closed; the exit status."""
    if watching:
        return wait(installed, output, args.timeout)
    if fusion_running(name):
        # Open but not watching: the job is in place; starting the add-in by hand picks it up.
        print(MANUAL_HINT, flush=True)
        return wait(installed, output, args.timeout, hint_after=float('inf'))
    # Whether Fusion starts the add-in is Fusion's own Run on Startup setting (kept in Fusion's
    # settings, not in the add-in's manifest), so nothing here can switch it on. If the add-in
    # does not come up, wait() prints MANUAL_HINT once.
    launch_fusion(name)
    return wait(installed, output, args.timeout)


MAX_RESTARTS = 20           # --restart-fusion restarts Fusion at most this many times in one command...
DESIGNS_PER_RESTART = 50    # ...and only after at least this many designs were exported since the last start
# A memory stop within DESIGNS_PER_RESTART designs of a start: restarting would not help (and could
# loop), so the command stops there with EXIT_MEMORY and this line.
EARLY_MEMORY_LINE = ("Not restarting Fusion: it stopped for memory after only %d %s since Fusion was started: "
                     "Fusion's memory is high for another reason, so a restart would not help. Close other "
                     "programs (or restart the computer), then run the same command again.")
QUIT_SECONDS = 60           # how long Fusion gets to quit when asked politely
KILL_SECONDS = 30           # how long a forced kill gets to take effect


class FusionProcess:
    """What --restart-fusion does to Fusion, one method per action (the tests use a fake)."""
    def __init__(self, name, installed, sleep=time.sleep, clock=time.monotonic):
        self.name, self.installed, self.sleep, self.clock = name, installed, sleep, clock

    def running(self):
        return fusion_running(self.name)

    def quit(self):
        """Ask Fusion to quit, as the user would (it may refuse or ask about unsaved work)."""
        if self.name == 'Windows':
            command = ['taskkill', '/IM', 'Fusion360.exe']  # no /F: a close request, not a kill
        else:
            command = ['osascript', '-e', 'tell application "Autodesk Fusion" to quit']
        try:
            subprocess.run(command, capture_output=True, timeout=30)  # a stuck Fusion may never answer
        except subprocess.TimeoutExpired:
            pass

    def kill(self):
        if self.name == 'Windows':
            command = ['taskkill', '/F', '/IM', 'Fusion360.exe']
        else:
            command = ['pkill', '-KILL', '-x', 'Autodesk Fusion']
        system_command(command, capture_output=True)

    def end_helpers(self):
        """End the drawing helpers (AcCoreConsole) a Fusion that was ended or crashed left behind: they
        hold on (macOS: a plain TERM does not end them) and would pile up over restarts. Only those
        whose Fusion is gone are ended. Used by --restart-fusion only, never for the person's own
        Fusion without that flag."""
        try:
            for pid in orphan_helpers(process_list(self.name)):
                if self.name == 'Windows':
                    subprocess.run(['taskkill', '/F', '/PID', str(pid)], capture_output=True, timeout=30)
                else:
                    os.kill(pid, 9)
        except (OSError, subprocess.SubprocessError, ValueError):
            pass

    def launch(self):
        launch_fusion(self.name)

    def started_since(self, moment):
        """Whether the add-in's heartbeat was written after moment (time.time()) and is fresh."""
        try:
            return (self.installed / 'autorun.alive').stat().st_mtime > moment and alive(self.installed)
        except OSError:
            return False


DRAWING_HELPER = 'accoreconsole'


def process_list(name):
    """(pid, command line) of every process, for orphan_helpers."""
    if name == 'Windows':
        command = ['powershell', '-NoProfile', '-Command',
                   'Get-CimInstance Win32_Process | ForEach-Object { "$($_.ProcessId) $($_.CommandLine)" }']
    else:
        command = ['ps', '-axww', '-o', 'pid=,command=']
    result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    result.check_returncode()  # an incomplete list cannot prove a helper's parent is gone
    out = result.stdout
    listing = []
    for line in out.splitlines():
        pid, _, rest = line.strip().partition(' ')
        if pid.isdigit():
            listing.append((int(pid), rest))
    return listing


def orphan_helpers(listing):
    """The pids of Fusion drawing helpers whose Fusion is gone: a helper names its Fusion's pid
    after -connectedWindow, and that pid is not in listing."""
    running = {pid for pid, _ in listing}
    found = []
    for pid, command in listing:
        if DRAWING_HELPER not in command.lower():
            continue
        match = re.search(r'-connectedWindow\s+(\d+)', command)
        if match and int(match.group(1)) not in running:
            found.append(pid)
    return found


def done_designs(output):
    """How many designs the folder's manifest (with its journal) holds as exported; an earlier version
    exported from the account is as much work for Fusion as a design, so it counts as one."""
    try:
        entries = package_checks().read_manifest(output).get('entries', [])
    except (OSError, ValueError):
        return 0
    return sum(1 for e in entries if (e.get('kind') or 'design') in ('design', 'version') and e.get('status') == 'done')


def read_result(output):
    try:
        value = json.loads((output / 'autorun-result.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def restart_decision(status, result, restarts, limit, exported):
    """(restart, line): whether --restart-fusion may restart Fusion after a run that ended with
    status, and one plain line saying what happens. result: the run's autorun-result.json (empty
    when Fusion closed before writing it); restarts: done so far in this command; exported:
    designs exported since Fusion was last started by this command (or since it began)."""
    if status not in (EXIT_MEMORY, EXIT_FUSION_GONE, EXIT_STUCK):
        return False, None
    if restarts >= min(limit, MAX_RESTARTS):
        return False, ('Not restarting Fusion again: it was restarted %s in this command already.'
                       % plural(restarts, 'time'))
    if status == EXIT_STUCK:
        # Not about memory: the drawing is skipped from now on, so a restart carries on past it.
        return True, stuck_line() + ' Quitting Fusion to carry on without that %s.' % (
            'electronics file' if STUCK_KIND[0] == 'electronics' else 'drawing')
    if exported < DESIGNS_PER_RESTART:
        if status == EXIT_MEMORY:
            return False, EARLY_MEMORY_LINE % (exported, form(exported, 'design'))
        return False, ('Not restarting Fusion: only %s %s exported since it was started, so restarting '
                       'would not help.' % (plural(exported, 'design'), form(exported, 'was')))
    if status == EXIT_FUSION_GONE:
        return True, 'Fusion closed before the export finished; opening it again to carry on.'
    work = result.get('open_documents_with_work')
    if not isinstance(work, int):
        return False, 'Not restarting Fusion: the add-in did not say which documents are open in it.'
    if work:
        return False, ('Not restarting Fusion: %s in it %s a saved design or unsaved changes. '
                       'Close %s, then run the same command again.'
                       % (plural(work, 'open document'), form(work, 'holds'), form(work, 'it')))
    return True, 'Restarting Fusion to give its memory back, then carrying on.'


def restart_fusion(fusion, status, force, hint_seconds=MANUAL_HINT_SECONDS):
    """Quit Fusion politely (after a memory stop; after a crash it is gone already), with a
    forced kill only when force is set, open it again and wait for the add-in. None when the
    add-in is running again; else the exit status to stop with."""
    if fusion.running():
        if status == EXIT_FUSION_GONE:
            pass  # opened again meanwhile (by the user): used as it is
        else:
            fusion.quit()
            if not gone(fusion, QUIT_SECONDS):
                if not force and status == EXIT_STUCK:
                    print('Fusion is stuck and did not quit within %d s. Force Quit it, then run the same command '
                          'again, or run with --restart-fusion=force to have it ended for you.' % QUIT_SECONDS,
                          flush=True)
                    return status
                if not force:
                    print('Fusion did not quit within %d s (it may be asking something). Close it, then run the '
                          'same command again.' % QUIT_SECONDS, flush=True)
                    return status
                print('Fusion did not quit within %d s; ending it (--restart-fusion=force).' % QUIT_SECONDS, flush=True)
                fusion.kill()
                if not gone(fusion, KILL_SECONDS):
                    print('Fusion could not be ended. Close it, then run the same command again.', flush=True)
                    return status
    moment = time.time()
    if not fusion.running():
        end = getattr(fusion, 'end_helpers', None)
        if end:
            end()  # a Fusion that was ended or crashed can leave its drawing helper running
        fusion.launch()
    began = fusion.clock()
    while not fusion.started_since(moment):
        if fusion.clock() - began >= hint_seconds:
            print(MANUAL_STEPS + ' Then run the same command again.', flush=True)
            return EXIT_NO_ADDIN
        fusion.sleep(5)
    return None


def gone(fusion, seconds):
    """Wait up to seconds for Fusion's process to end; whether it did."""
    began = fusion.clock()
    while fusion.running():
        if fusion.clock() - began >= seconds:
            return False
        fusion.sleep(2)
    return True


def with_restarts(run, fusion, output, force=False, limit=MAX_RESTARTS):
    """run() the job; while it ends with a memory stop or Fusion gone and restart_decision()
    allows, restart Fusion and run the same job again. The last run's exit status."""
    limit = min(limit, MAX_RESTARTS)
    since = done_designs(output)
    restarts = 0
    status = run()
    while True:
        done = done_designs(output)
        allowed, line = restart_decision(status, read_result(output) if status == EXIT_MEMORY else {},
                                         restarts, limit, done - since)
        if line:
            print(line, flush=True)
        if not allowed:
            if status == EXIT_STUCK:
                print(stuck_quit_line(), flush=True)
            return status
        stopped = restart_fusion(fusion, status, force)
        if stopped is not None:
            return stopped
        restarts += 1
        since = done
        print('Fusion restarted (%d of at most %d); carrying on.' % (restarts, limit), flush=True)
        status = run()


def withdraw_job(installed, quiet=False):
    """Remove the job if the add-in never took it (this command was stopped with Ctrl-C, timed
    out, or the add-in failed to start): a later Fusion start must not run it unattended. A job
    the add-in took is gone already (it renames autorun.json as it starts)."""
    try:
        (installed / 'autorun.json').unlink()
    except FileNotFoundError:
        return False
    except OSError:
        return False
    if not quiet:
        print('The job was not started by Fusion and has been withdrawn.', file=sys.stderr, flush=True)
    return True


def package_checks():
    """The add-in's checks module (stdlib only), from this checkout."""
    return package_module('checks')


def package_module(name):
    """One of the add-in's stdlib-only modules (checks, f3z), from this checkout."""
    package = REPO / 'FusionBulkExport'
    if str(package) not in sys.path:
        sys.path.insert(0, str(package))
    return importlib.import_module('fusion_bulk_export.' + name)


def step_line(run):
    """The shared per-design timing line, or None without totals."""
    return words().step_line(run)


def slow_step_hint(run):
    """One hint for the largest measured step when the last run averaged over a minute."""
    seconds, designs = run.get('step_seconds') or {}, run.get('step_designs') or 0
    if designs <= 0 or not seconds or sum(seconds.values()) / designs <= 60:
        return None
    largest = max(seconds, key=seconds.get)
    hints = {
        'open': 'Opening took the most time: large assemblies or a slow connection can cause this. '
                'There is nothing to change in the tool.',
        'step': 'STEP took the most time: complex geometry takes longer. Use --no-step only if you '
                'do not need STEP; you lose full assembly geometry and a copy readable outside Fusion.',
        'formats': 'Other formats took the most time: drop unneeded formats from --formats.',
        'close': 'Closing took the most time: Fusion is freeing memory. Use --restart-fusion on long runs.',
        'f3d': '.f3d took the most time: Fusion is writing the native design archive.',
    }
    return 'Hint: ' + hints.get(largest, 'Other work took the most time between export steps.')


def assemblies_line(manifest):
    """The note about the folder's assemblies with designs inserted from other designs and their
    .f3z files (counts only, never names), or None when there are none."""
    note = package_checks().assemblies_note(manifest)
    return 'Note: ' + note if note else None


def bundle(output, older_versions='move', facts=None):
    """Build an .f3z beside each assembly's .f3d in an export folder, without Fusion (f3z.py):
    counts only. 0 when done (also when some could not be built: the report says why), 1 when
    the folder cannot be used now. A dict passed as facts is filled with the counts for --json
    (error: a fixed code when the folder cannot be used)."""
    f3z = package_module('f3z')
    lock = package_module('lock')
    if not (output / 'manifest.json').is_file():
        print('Nothing to bundle: no manifest.json in ' + str(output)
              + '. Run export into this folder before building bundles.')
        if facts is not None:
            facts['error'] = 'no_export_record'
        return 1
    try:
        with check_progress('bundle') as completed:
            def assembly_done():
                completed[0] += 1
            reasons = {}
            tally = f3z.bundle_folder(output, older_versions, completed=assembly_done, reasons=reasons)
    except KeyboardInterrupt:
        print('Stopped. The finished .f3z files are kept; run it again for the rest.', flush=True)
        if facts is not None:
            facts['error'] = 'interrupted'
        return INTERRUPTED
    except lock.FolderBusy:
        print('Another export is using this folder; run this again once it has finished.')
        if facts is not None:
            facts['error'] = 'folder_busy'
        return 1
    except (OSError, ValueError) as error:
        print('Could not build the .f3z files: %s' % (getattr(error, 'strerror', None) or type(error).__name__))
        if facts is not None:
            facts['error'] = 'unknown_manifest' if isinstance(error, ValueError) else 'not_writable'
        return 1
    if facts is not None:
        facts.update(tally, reasons=reasons, previous_moved=tally.get('moved', 0), previous_kept=tally.get('kept', 0),
                     previous_replaced=tally.get('removed', 0))
    for line in f3z.tally_lines(tally):
        print(line)
    if not tally.get('assemblies'):
        print('No assemblies with inserted designs in this folder: nothing to build.')
    print('The .f3d files Fusion wrote are unchanged. Report: ' + str(output / 'index.html'))
    return 0


BUNDLE_JSON_KEYS = ('assemblies', 'built', 'up_to_date', 'not_built', 'without_roles',
                    'previous_moved', 'previous_kept', 'previous_replaced')


def bundle_json(output, older_versions='move'):
    """bundle --json: one object of counts on stdout (also for an error); the text lines are left out."""
    facts = {}
    with contextlib.redirect_stdout(io.StringIO()):
        code = bundle(output, older_versions, facts)
    result = dict((key, facts.get(key, 0)) for key in BUNDLE_JSON_KEYS)
    result['stopped'] = bool(facts.get('cancelled'))
    reasons = facts.get('reasons') or {}
    result['reasons'] = dict((key, reasons[key]) for key in sorted(reasons))
    result['error'] = facts.get('error')
    result['exit_code'] = code
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return code


def reset(installed):
    """Kept for old instructions: clears a job file that was never picked up. The toolbar button
    is always there. A running job finishes first."""
    removed = []
    for name in ('autorun.json',):
        try:
            (installed / name).unlink()
            removed.append(name)
        except FileNotFoundError:
            pass
    print('Nothing to reset: the Fusion Bulk Export button is always available%s.'
          % (' (removed stale ' + join_list(removed) + ')' if removed else ''))
    return 0


@contextlib.contextmanager
def check_progress(operation='check'):
    """Keep a terminal responsive even while one large file is being read."""
    completed = [0]
    stop = threading.Event()

    def report():
        while not stop.wait(10):
            message = ('Still building: %s assemblies done.' if operation == 'bundle'
                       else 'Still checking: %s items checked.')
            print(message % format(completed[0], ','), flush=True)

    terminal = sys.stdout.isatty()
    thread = None
    if terminal:
        print('Building the .f3z files. Ctrl-C stops; the finished ones are kept.' if operation == 'bundle' else
              'Checking exported files. Reading every file in full; Ctrl-C stops the check.', flush=True)
        thread = threading.Thread(target=report, daemon=True)
        thread.start()
    try:
        yield completed
    finally:
        stop.set()
        if thread is not None:
            thread.join(timeout=1)  # terminal output may be blocked; the reporter is a daemon


def check(output, names=False, strict=False, facts=None):
    """Check this folder: every exported file again, without Fusion. Counts only unless names.

    A dict passed as facts is filled with the counts for --json."""
    checks = package_checks()
    if export_interrupted(output):
        print(INTERRUPTED_EXPORT_LINE)
    if not (output / 'manifest.json').is_file():
        print('Nothing to check: no export record found' + (' in ' + str(output) if names else ''))
        return 1

    # Five examples per kind, however many problems there are; with --names every one, because
    # that list is how a person finds the files.
    groups = {}
    tally = dict(step_header=0, step_ending=0)

    def diagnostic_kind(problem):
        public = checks.public_diagnostic(problem)
        detail = public.removeprefix('copy with linked parts: ').removeprefix('.f3z: ')
        if detail.startswith('file missing'):
            return 'missing'
        if detail.startswith('file changed'):
            return 'changed'
        if detail.startswith(('archive is not a zip', 'corrupt archive member',
                              '.f3d lacks', '.f3z contains no', '.f3z has no')):
            return 'archive'
        if detail.startswith('STEP truncated'):
            return 'ending'
        return 'other'

    def show(number, entry, line, problems, notes):
        completed[0] += 1
        kind = entry.get('kind')
        for message in problems:
            detail = checks.public_diagnostic(message)
            if detail.startswith('STEP header'):
                tally['step_header'] += 1
            elif detail.startswith('STEP truncated'):
                tally['step_ending'] += 1
        label = entry.get('name') if names else ('file %d' if kind == 'file' else 'tool library %d'
                                                 if kind == 'tool_library' else 'design %d') % number
        for level, messages in (('PROBLEM', problems), ('NOTE', notes)):
            for message in messages:
                key = (level, diagnostic_kind(message) if level == 'PROBLEM' else 'notes')
                count, examples = groups.setdefault(key, [0, []])
                groups[key][0] = count + 1
                if names or len(examples) < 5:
                    examples.append('%s: %s %s' % (
                        label, level, message if names else checks.public_diagnostic(message)))
    try:
        with check_progress() as completed:
            totals = checks.check_folder(output, strict=strict, show=show)
    except KeyboardInterrupt:
        print('Check stopped. No files were changed.', flush=True)
        return INTERRUPTED
    except (OSError, ValueError) as error:  # a manifest this version cannot read (checks.UnknownSchema), or not JSON
        message = ('Use a newer version of Fusion Bulk Export.' if isinstance(error, checks.UnknownSchema)
                   else 'The export record could not be read (%s). Run export again.' % type(error).__name__)
        print('Could not check this folder: ' + message)
        return 1
    missing = groups.get(('PROBLEM', 'missing'), [0])[0]
    guidance = {
        'missing': '%s %s missing. Run the export again to restore them.'
                   % (plural(missing, 'file'), form(missing, 'is')),
        'changed': 'Files changed after export. Keep a copy of your edits before running the export again.',
        'archive': 'Archives are damaged. Run the export again to replace them.',
        'ending': 'STEP files have no ending and may be incomplete. Run the export again to replace them.',
        'other': 'Other checks failed. See the list below.',
        'notes': 'Notes, not failures.',
    }
    for (level, kind), (count, examples) in groups.items():
        print('%s: %d. %s' % (level, count, guidance[kind]))
        for example in examples:
            print('  ' + example)
        if count > len(examples):
            print('  %d more (--names lists all, with their names).' % (count - len(examples)))
    failed = totals['failed'] + totals.get('tool_libraries_failed', 0)
    print('Checked %s: %d with a problem, %s, %s, %s missing bodies, %d not exported yet (failed).'
          % (plural(totals['done'] + totals.get('tool_libraries', 0), 'finished item'), totals['failed_checks'] - failed,
             plural(totals['missing'], 'missing file'), plural(totals['changed'], 'changed file'),
             plural(totals['solids_differ'], 'STEP file'), failed))
    if totals.get('tool_libraries') or totals.get('tool_libraries_failed'):
        print('Of them %s (in %s), %d failed in the last export.'
              % (plural(totals.get('tool_libraries', 0), 'tool library'), TOOL_FOLDER,
                 totals.get('tool_libraries_failed', 0)))
    if totals.get('moved'):
        print('%s moved to the %s folder on purpose: not checked, not a problem.'
              % (plural(totals['moved'], 'older version'), OLDER_FOLDER))
    if totals.get('removed'):
        print('%s deleted on purpose (--older-versions delete): not checked, not a problem.'
              % plural(totals['removed'], 'older version'))
    manifest = checks.read_manifest(output)
    last = (manifest.get('runs') or [{}])[-1]
    for note in package_module('report').unreadable_notes(last):
        print('Not complete: in the last export %s Run the export again to try again.' % note)
    if last.get('unfinished_uploads'):
        print('Not complete: in the last export ' + words().uploads_left_out(last['unfinished_uploads']))
    for line in earlier_lines(package_module('gaps').earlier_gaps(manifest), {}):
        print('Not complete. ' + line)
    assemblies = assemblies_line(manifest)
    if assemblies:
        print(assemblies)  # a note about the folder, never a problem
    print('Files checked: %s.' % join_list([
        plural(totals.get('f3d', 0), '.f3d file'),
        plural(totals.get('step_ok', 0), 'readable STEP file'),
        plural(totals.get('formats_ok', 0), 'readable file in other formats',
               'readable files in other formats')]))
    print(json.dumps(totals))  # scripts may read this line
    if facts is not None:
        facts.update(
            files_checked=totals.get('f3d', 0) + totals.get('step_ok', 0) + totals.get('formats_ok', 0),
            missing=totals['missing'], changed=totals['changed'],
            archives_bad=groups.get(('PROBLEM', 'archive'), [0])[0],
            step_header_bad=tally['step_header'], step_ending_bad=tally['step_ending'],
            notes=groups.get(('NOTE', 'notes'), [0])[0],
            items_with_problem=totals['failed_checks'])
    return 0 if not totals['failed_checks'] else 1


CHECK_JSON_KEYS = ('files_checked', 'missing', 'changed', 'archives_bad', 'step_header_bad',
                   'step_ending_bad', 'notes', 'items_with_problem')


def check_json(output, strict=False):
    """check --json: one object of counts on stdout; the text report is left out (it can hold examples)."""
    facts = {}
    with contextlib.redirect_stdout(io.StringIO()):
        code = check(output, False, strict, facts)
    for key in CHECK_JSON_KEYS:  # a folder that could not be checked still gets a full object
        facts.setdefault(key, 0)
    print(json.dumps(dict(facts, exit_code=code), sort_keys=True, allow_nan=False))
    return code


EXPORT_EPILOG = """Exit status: 0 done; 1 the job failed or was refused; 75 the export stopped itself because
Fusion was using a lot of memory (restart Fusion and run the same command again: it carries on;
--restart-fusion does that by itself, except within 50 designs of a start, when a restart would
not help); 76 --restart-fusion opened Fusion again but the add-in did not start (switch on its
Run on Startup); 77 Fusion closed or crashed before the export finished (open it and run again);
78 Fusion was stuck opening one drawing or electronics file for 15 minutes (quit it, Force Quit if it will not close, and
run again: that drawing is skipped; --restart-fusion does the quitting, =force also ends it);
2 invalid command arguments; 130 interrupted (Ctrl-C).

OUTPUT is required: relative paths use the current folder, and a leading ~ expands
to your home folder. Use the absolute path to this script from any current folder
(python3 on macOS, py on Windows). OUTPUT must not be an existing file."""


def cloud_versions(text):
    """--cloud-versions: "all", or a whole number from 1."""
    if text.strip().lower() == 'all':
        return 'all'
    if text.strip().isdigit() and int(text) > 0:
        return int(text)
    raise argparse.ArgumentTypeError('must be a whole number from 1, or all')


def build_parser():
    """Build the command-line parser without running a command."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    for command in ('inventory', 'export', 'diagnostics', 'status', 'stop', 'check', 'bundle'):
        exits = ('Exit status: 0 done; 1 failed; 2 invalid command arguments; '
                 '75 memory stop; 76 add-in did not restart; 77 Fusion closed or crashed; 78 stuck on a drawing or electronics file; '
                 '130 interrupted.' if command in ('export', 'inventory', 'diagnostics') else
                 'Exit status: 0 done; 1 failed; 2 invalid command arguments.')
        epilog = (EXPORT_EPILOG + '\n\n' if command == 'export' else '') + exits
        p = sub.add_parser(command, epilog=epilog,
                           formatter_class=argparse.RawDescriptionHelpFormatter)
        p.add_argument('output', help='output folder; relative to the current folder; leading ~ expands to home')
        if command == 'status':
            p.add_argument('--json', action='store_true', help='print count-only status as one JSON object')
        if command == 'check':
            p.add_argument('--json', action='store_true',
                           help='print counts only as one JSON object (no names or paths)')
            p.add_argument('--names', action='store_true', help='show design names (private) in problem lines')
            p.add_argument('--strict', action='store_true',
                           help='count a STEP file missing bodies as a problem, not a note')
        if command == 'bundle':
            p.add_argument('--json', action='store_true',
                           help='print counts only as one JSON object (no names or paths)')
            p.add_argument('--older-versions', choices=('move', 'keep', 'delete'), default='move',
                           help='what happens to an .f3z built earlier that is replaced because a design in it '
                                'changed (only if unchanged since it was built): move (the default) to the "Older '
                                'versions" folder, keep beside the new one, delete')
        if command == 'export':
            p.add_argument('--project', action='append', help='project id from inventory.json (repeatable)')
            p.add_argument('--folder', action='append', metavar='ID:PATH',
                           help='a folder (and its subfolders) in project ID, by names (ID:Parts/Brackets) or by '
                                'folder id (ID:id=FOLDER_ID, see folder_ids in inventory.json); repeatable')
            p.add_argument('--limit', type=int, metavar='N',
                           help='stop after exporting N designs in this run (designs already up to date, versions '
                                'exported again, and other files do not count). Other files are still saved in every folder '
                                'visited up to then, including the rest of the folder where the Nth design '
                                'was exported; later designs and folders are left for the next run')
            p.add_argument('--recent-first', action='store_true',
                           help='list everything first, then export the designs changed most recently first, '
                                'whatever their folder, project, or hub, and the other files after them; with '
                                '--limit N, the N most recently changed designs not yet exported (the other '
                                'files are left for the next run)')
            p.add_argument('--designs-only', action='store_true',
                           help='skip other files (PDFs, uploads); by default they are saved too')
            p.add_argument('--no-step', action='store_true',
                           help='save each design as .f3d only, without its STEP file (by default both; '
                                'STEP opens in almost any CAD program, .f3d only in Fusion)')
            p.add_argument('--older-versions', choices=('move', 'keep', 'delete'), default='move',
                           help="what happens to the files this export wrote for a design's older versions "
                                'once its newest is saved and checked (only those, and only if unchanged since '
                                'they were exported; entries stay in the manifest): move (the default) puts them '
                                'in the "Older versions" folder at the top of OUTPUT, keep leaves them beside the '
                                'newest, delete deletes them (cannot be undone)')
            p.add_argument('--cloud-versions', type=cloud_versions, metavar='{N,all}',
                           help='also export earlier versions of each design that are still in your account: the N '
                                'newest before the current one, or all. They are exported after every design has its '
                                'current version, into the "Older versions" folder. Off by default. Each one takes as '
                                'long as a design. With --limit they count as designs. --older-versions delete then moves '
                                'the files instead')
            p.add_argument('--restart-fusion', nargs='?', const='polite', choices=('polite', 'force'),
                           metavar='force',
                           help='closes and reopens Fusion by itself after a memory stop or crash, then carries on; '
                                '=force may end Fusion, losing anything unsaved.')
            p.add_argument('--max-restarts', type=int, default=MAX_RESTARTS, metavar='N',
                           help='with --restart-fusion: restart Fusion at most N times (default %d), and never '
                                'more than once per %d designs exported' % (MAX_RESTARTS, DESIGNS_PER_RESTART))
            libraries = p.add_mutually_exclusive_group()
            libraries.add_argument('--no-tool-libraries', action='store_true',
                                   help='leave out your CAM tool libraries (by default each is saved first, as one '
                                        '.json file in "Tool libraries" at the top of OUTPUT)')
            libraries.add_argument('--tool-libraries-only', action='store_true',
                                   help='save only your CAM tool libraries: no designs, no other files (quick)')
            p.add_argument('--f3z', action='store_true',
                           help="also build an .f3z beside each assembly's .f3d at the end: the assembly with every "
                                'design inserted into it, in one file, from the .f3d files of this export (the .f3d '
                                'files Fusion wrote are never changed)')
            # Drawings are off by default; --no-drawings is still accepted so older instructions run.
            p.add_argument('--drawings', action='store_true',
                           help='Also export drawings (DXF, DWG, PDF). Off by default. Fusion may show an Autodesk '
                                'error report after a drawing; your files are complete; you can close it')
            p.add_argument('--no-drawings', action='store_true', help='Leave out drawings (the default)')
            p.add_argument('--details', action='store_true', help="Also save each design's parameters, timeline, components, and joints as a page (HTML) and as JSON")
            p.add_argument('--formats', type=design_formats, default=[], help='Also save designs as iges,sat,smt,stl,3mf,obj,usd')
            p.add_argument('--drawing-formats', type=drawing_formats, help='Comma-separated dxf,dwg,pdf')
            p.add_argument('--retry-drawings', action='store_true', help='Retry drawings and designs that closed Fusion')
            p.add_argument('--electronics', action='store_true',
                           help='Also export electronics: boards as EAGLE .brd, PDF, and STEP, schematics as .sch and PDF, '
                                'libraries as .lbr. Off by default. Needs Fusion from May 2026 or later (a preview API)')
            p.add_argument('--retry-electronics', action='store_true', help='Retry electronics files that closed Fusion')
    sub.add_parser('reset', help='clear stale job files (the button is always available)')
    return parser


def main(argv=None):
    _installer().configure_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == 'reset':
        return reset(addins_dir(system()) / 'FusionBulkExport')
    args.output = str(check_output(args.output))
    if args.command in ('inventory', 'export'):
        try:
            args.timeout = float(os.environ.get('AUTORUN_TIMEOUT_SECONDS', 86400))
            if not math.isfinite(args.timeout) or args.timeout <= 0:
                raise ValueError
        except ValueError:
            print('AUTORUN_TIMEOUT_SECONDS must be a finite positive number.', file=sys.stderr)
            return 1
    if args.command == 'status':
        facts = {}
        try:
            lines = summary(check_output(args.output), facts)
        except (OSError, ValueError) as error:
            print('Could not read export status (%s). Run export again.' % type(error).__name__,
                  file=sys.stderr if args.json else sys.stdout)
            if args.json:
                print(json.dumps(facts, sort_keys=True, allow_nan=False))
            return 1
        if args.json:
            print(json.dumps(facts, sort_keys=True, allow_nan=False))
        else:
            for line in lines:
                print(line)
        return 0
    if args.command == 'check':
        if args.json:
            if args.names:
                parser.error('--json prints counts only; leave out --names')
            return check_json(check_output(args.output), args.strict)
        return check(check_output(args.output), args.names, args.strict)
    if args.command == 'bundle':
        if args.json:
            return bundle_json(check_output(args.output), args.older_versions)
        return bundle(check_output(args.output), args.older_versions)
    if args.command == 'stop':
        output = check_output(args.output)
        output.mkdir(parents=True, exist_ok=True)
        (output / 'STOP').write_text('', encoding='utf-8')
        print('STOP set; the export pauses between export steps. Run export again to resume.')
        return 0
    if getattr(args, 'limit', None) is not None and args.limit < 1:
        parser.error('--limit must be positive')
    if getattr(args, 'tool_libraries_only', False):
        chosen = [flag for flag, value in (('--project', args.project), ('--folder', args.folder),
                                           ('--limit', args.limit), ('--designs-only', args.designs_only),
                                           ('--f3z', args.f3z), ('--recent-first', args.recent_first),
                                           ('--cloud-versions', args.cloud_versions))
                  if value]
        if chosen:
            parser.error('--tool-libraries-only exports no designs; leave out ' + join_list(chosen))
    try:
        return start(args)
    except KeyboardInterrupt:  # before the job was sent (start handles it once it is)
        print('Stopped.', file=sys.stderr, flush=True)
        return INTERRUPTED


if __name__ == '__main__':
    sys.exit(main())
