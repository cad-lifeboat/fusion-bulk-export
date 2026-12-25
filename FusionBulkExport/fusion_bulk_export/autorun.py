"""Unattended export started from autorun.json: no dialogs, progress in files.

Configuration (all paths absolute):
  {"output": "/path/out",            required; same folder resumes
   "mode": "export" | "inventory" | "diagnostics",   default "export"
   "projects": ["<project id>", ...],  optional; whole projects (default: everything)
   "folders": {"<project id>": ["Folder/Subfolder", {"id": "<folder id>"}, ...]},
                                     optional; chosen folders, by name path or by id
                                     (inventory.json lists each file's folder_ids); a folder
                                     by id is exactly that folder, even beside a same-named one
   "designs_only": false,            optional; true: skip other files (PDFs, uploads),
                                     which are otherwise saved as Fusion hands them out
   "step": true,                     optional; false: each design's .f3d only, no STEP
                                     (entries record step: "off"; a later job with STEP adds
                                     them by exporting those designs again)
   "archive": true,                  optional; false: each design's STEP only, no .f3d (entries
                                     record archive: "off"; needs "step"; not with f3z_bundles).
                                     A protocol job's formats ["step"] (jobs.py)
   "older_versions": "move",         optional; what happens to the files this export wrote
                                     for a design's older versions once its newest is saved and
                                     checked (only unchanged ones; entries stay): "move" (the
                                     default) into the "Older versions" folder (status "moved"),
                                     "keep" beside the newest, "delete" (status "removed"; never
                                     set it unless the person asks)
   "cloud_versions": 0,              optional; earlier versions of each design still in the
                                     account, exported after everything else into the "Older
                                     versions" folder: 0 (the default) none, a number (that many
                                     of the newest before the current one), or "all"
   "tool_libraries": true,           optional; the CAM tool libraries, saved first, one .json
                                     file each in "Tool libraries" (toollibs.py): true (the
                                     default), false (not saved), or "only" (only them: no
                                     designs and no other files)
   "f3z_bundles": false,             optional; true: at the end, build an .f3z beside each
                                     assembly's .f3d from the .f3d files in the folder (f3z.py;
                                     the files Fusion wrote are never changed)
   "experiment_linked_copies": "1",  testing only, not for users: the launcher passes on
                                     FUSION_BULK_EXPORT_EXPERIMENT_LINKED_COPIES ("1",
                                     "innermost", or "compute"; see core.LINKED_COPIES_ENV).
                                     Absent: Fusion's own environment decides (off by default)
   "linked_copies": ...,             accepted and ignored (from test builds before the
                                     copies with linked parts became an experiment)
   "drawings": true,                 optional; true: export drawings after the designs as
                                     DXF, DWG, and PDF. Off by default: Fusion may show an
                                     Autodesk error report after a drawing;
                                     the files are complete; it can be closed.
                                     Drawings left out are listed as skipped
   "electronics": true,              optional; true: export electronics after the drawings:
                                     boards as .brd, PDF, and STEP, schematics as .sch and
                                     PDF, libraries as .lbr (EAGLE files). Off by default; needs
                                     Fusion from May 2026 or later
   "retry_electronics": false,       optional; true: try again electronics files that closed
                                     Fusion on an earlier run
   "limit": 25,                      optional; stop after exporting this many designs (those
                                     already up to date, a version exported again, and other
                                     files do not count); other
                                     files in the folders visited until then are saved, including
                                     the rest of the folder where the limit was reached
   "recent_first": false,            optional; true: list everything first, then export the designs
                                     changed most recently first, whatever their folder, project,
                                     or hub, and the other files after all designs. With "limit":
                                     the most recently changed designs not yet exported, and the
                                     other files are left for the next run
   "hub_timeout_seconds": 600,       optional; wait for hubs after sign-in
   "memory_guard": false}            optional; false switches the memory guard off for this
                                     job (it stops a run only when Fusion itself holds too
                                     much memory for a while; see core.py)

"diagnostics" writes diagnostics.json (Fusion version, the export-related API
members and text commands this build offers) for bug reports; it reads no designs.
"inventory" writes inventory.json (every hub, project, and design with ids and
versions; for designs also has_references and references_out_of_date, true, false, or null when
Fusion does not say, and references_unreadable with the error when Fusion raised on reading
them) without opening anything. An export also writes index.html and index.csv (the
human-readable report) into the output folder; counts in autorun-result.json are exported,
up_to_date (designs), files (other files saved), files_up_to_date, skipped, and failed. Creating a file named STOP in the output
folder ends an export between designs; run again to resume.
When step_designs > 0, seconds_per_step holds each step's average seconds per design,
rounded to one decimal (step_seconds / step_designs). It contains numbers keyed by step,
with no names, and is absent when no designs were exported.

A job that arrives while an export from the toolbar button is running is not started: an
autorun-result.json in autorun-output beside the add-in (never in the job's output folder, which
may be the running export's) says busy (true) with the reason, and the command can simply be run
again.
"""
import os
from pathlib import Path
import re
import time
import traceback

import adsk
import adsk.core

from .core import (CLOUD_OFF, LINK_RECIPES, LISTING_REPORT_SECONDS, OLDER_MOVE, OLDER_VERSIONS, Exporter, FileFacts,
                   FolderPath, ItemsUnreadable, Listing, Place, Selection, atomic_write, collection, is_cloud_versions,
                   is_unfinished_upload, link_recipe, note_unreadable, now, place_path, read_item, read_list, readable,
                   reference_facts, select_projects, unreadable_items, walk)
from .fusion import FusionAdapter
from .gaps import earlier_gaps, gap_counts, place_keys
from .stalls import call
from .names import long_path
from .lock import FolderBusy
from .report import memory_line, write as write_report
from .words import plural, join_list


# The documented schema inventory.json follows (docs/inventory-schema.md); additive changes keep /1.
INVENTORY_SCHEMA_ID = 'cad-export-inventory/1'


class NotFound(ValueError):
    """A hub, project, folder, or design id the job names is not in the account."""


class Log:
    def __init__(self, output):
        self.output = output
        from .stalls import watch_output
        watch_output(output)
        self.result = dict(schema=1, started=now(), finished=None, mode=None, fusion_version=None,
                           errors=[], timings={})

    def write(self, message):
        try:
            with open(long_path(self.output / 'autorun.log'), 'a', encoding='utf-8') as stream:
                stream.write(now() + ' ' + message + '\n')
        except OSError:
            pass  # a progress line; the result itself always finds a place (run_autorun)

    def error(self, stage, error):
        detail = dict(stage=stage, error=str(error), traceback=traceback.format_exc())
        self.result['errors'].append(detail)
        self.write(stage + ': ' + detail['traceback'])


def read_config(config_path):
    from .jobs import read_request_file, request_object
    data, _ = read_request_file(config_path)
    # One-shot: later Fusion launches start normally instead of exporting again.
    config_path.replace(config_path.with_name(config_path.name + '.last'))
    config = request_object(data)
    if not isinstance(config, dict):
        raise ValueError('The job must be a JSON object')
    if not isinstance(config.get('output'), str) or not config['output'] or '\x00' in config['output']:
        raise ValueError('output must be a path')
    if '..' in config['output'].replace('\\', '/').split('/'):
        raise ValueError('output must not contain parent steps')
    output = Path(config['output']).expanduser()
    if not output.is_absolute():
        raise ValueError('output must be an absolute path')
    try:
        return (output,) + check_settings(config)
    except Exception as error:
        error.output = output  # report the problem in the folder the user asked for
        raise


def check_settings(config):
    mode = config.get('mode', 'export')
    if mode not in ('export', 'inventory', 'diagnostics'):
        raise ValueError('mode must be "export", "inventory", or "diagnostics"')
    projects = config.get('projects')
    if projects is not None and (not isinstance(projects, list) or not projects):
        raise ValueError('projects must be a nonempty list of project ids')
    folders = config.get('folders')
    if folders is not None and (not isinstance(folders, dict) or not folders
                                or not all(isinstance(v, list) and v for v in folders.values())
                                or not all(isinstance(item, str) or (isinstance(item, dict) and set(item) == {'id'}
                                                                     and isinstance(item['id'], str) and item['id'])
                                           for v in folders.values() for item in v)):
        raise ValueError('folders must map project ids to nonempty lists of folder paths or {"id": folder id}')
    names = None if folders is None else {project: [item for item in items if isinstance(item, str)]
                                          for project, items in folders.items()}
    selection = Selection.from_config(projects, names)
    selection.folder_names = names or {}
    # Folders given by id are turned into name paths once the account can be read.
    selection.folder_ids = {} if folders is None else {
        str(project): [item['id'] for item in items if isinstance(item, dict)]
        for project, items in folders.items() if any(isinstance(item, dict) for item in items)}
    limit = config.get('limit')
    if limit is not None and (not isinstance(limit, int) or limit < 1):
        raise ValueError('limit must be a positive integer')
    timeout = float(config.get('hub_timeout_seconds', 600))
    if not 0 < timeout <= 86400:
        raise ValueError('hub_timeout_seconds must be between 0 and 86400')
    designs_only = config.get('designs_only', False)
    if not isinstance(designs_only, bool):
        raise ValueError('designs_only must be true or false')
    step = config.get('step', True)
    if not isinstance(step, bool):
        raise ValueError('step must be true or false')
    archive = config.get('archive', True)
    if not isinstance(archive, bool):
        raise ValueError('archive must be true or false')
    if not archive and not step:
        raise ValueError('archive and step cannot both be false: each design needs one of them')
    older_versions = config.get('older_versions', OLDER_MOVE)
    if not isinstance(older_versions, str) or older_versions not in OLDER_VERSIONS:
        raise ValueError('older_versions must be one of: ' + join_list(OLDER_VERSIONS, 'or'))
    selection.cloud_versions = config.get('cloud_versions', CLOUD_OFF)
    if not is_cloud_versions(selection.cloud_versions):
        raise ValueError('cloud_versions must be a whole number from 0, or "all"')
    linked_copies = config.get('experiment_linked_copies')
    if linked_copies is not None and link_recipe(linked_copies) is None:
        raise ValueError('experiment_linked_copies must be one of: ' + join_list(sorted(LINK_RECIPES), 'or'))
    tool_libraries = config.get('tool_libraries', True)
    if not (isinstance(tool_libraries, bool) or tool_libraries == TOOL_LIBRARIES_ONLY):
        raise ValueError('tool_libraries must be true, false, or "only"')
    memory_guard = config.get('memory_guard', True)
    if not isinstance(memory_guard, bool):
        raise ValueError('memory_guard must be true or false')
    f3z_bundles = config.get('f3z_bundles', False)
    if not isinstance(f3z_bundles, bool):
        raise ValueError('f3z_bundles must be true or false')
    if f3z_bundles and not archive:
        raise ValueError('f3z_bundles needs the .f3d files: not with archive false')
    drawings = config.get('drawings', False)
    formats = config.get('drawing_formats', ['dxf', 'dwg', 'pdf'])
    retry = config.get('retry_drawings', False)
    if not isinstance(drawings, bool) or not isinstance(retry, bool):
        raise ValueError('drawings and retry_drawings must be true or false')
    if not isinstance(formats, list) or not formats or any(f not in ('dxf', 'dwg', 'pdf') for f in formats):
        raise ValueError('drawing_formats must contain dxf, dwg, or pdf')
    electronics = config.get('electronics', False)
    retry_electronics = config.get('retry_electronics', False)
    if not isinstance(electronics, bool) or not isinstance(retry_electronics, bool):
        raise ValueError('electronics and retry_electronics must be true or false')
    selection.electronics_options = (electronics, retry_electronics)
    selection.details = config.get('details', False)
    if not isinstance(selection.details, bool):
        raise ValueError('details must be true or false')
    extra = config.get('design_formats', [])
    if not isinstance(extra, list) or any(not isinstance(f, str) or f not in ('iges', 'sat', 'smt', 'stl', '3mf', 'obj', 'usd') for f in extra):
        raise ValueError('design_formats must contain iges,sat,smt,stl,3mf,obj,usd')
    selection.design_formats = list(dict.fromkeys(extra))
    recent_first = config.get('recent_first', False)
    if not isinstance(recent_first, bool):
        raise ValueError('recent_first must be true or false')
    selection.recent_first = recent_first
    selection.drawing_options = (drawings, list(dict.fromkeys(formats)), retry)
    return (mode, selection, limit, timeout, not designs_only, linked_copies, step, archive, older_versions,
            tool_libraries, f3z_bundles, memory_guard)


TOOL_LIBRARIES_ONLY = 'only'  # the job's "tool_libraries": only them, no designs
FIND_LOG_EVERY = 50  # folders listed between progress lines while a folder id is looked for


def passed_over(error):
    """readable()'s on_error while a chosen project or folder is looked for: an item that cannot be
    read cannot be matched. When the chosen one is not found, the search says so; an unreadable
    item inside what was chosen is reported by the walk."""


def projects_by_id(data):
    """{project id: project} of every hub."""
    return {identity: project for hub in read_list(lambda: collection(data.dataHubs))
            for project, identity in readable(read_list(lambda: collection(hub.dataProjects)),
                                              lambda project: str(project.id), passed_over)}


def find_folder(folder, identity, path=(), listed=None):
    """The path below folder to the subfolder with this id, or None: a segment per folder,
    {"id": ..., "name": ...} where the folder has an id (so the path picks exactly that folder,
    even beside a same-named sibling), else its name.

    Breadth first, so a folder near the top is found without listing the deep ones; Fusion is
    let work (adsk.doEvents) after each listing, which can be slow. listed(count), when given,
    is called with the number of folders listed so far."""
    queue = [(folder, list(path))]
    count = 0
    while queue:
        parent, where = queue.pop(0)
        children = read_list(lambda: collection(parent.dataFolders))
        count += 1
        adsk.doEvents()
        if listed is not None:
            listed(count)
        for child, place in readable(children, Place, passed_over):
            segment = place.name if place.id is None else dict(id=str(place.id), name=place.name)
            if place.id is not None and str(place.id) == identity:
                return where + [segment]
            queue.append((child, where + [segment]))
    return None


def validate_folder_names(data, selection):
    """Check named targets before exporting, even when a limit ends traversal early.

    List only the requested ancestors, once per parent for this validation. Do not
    list files or descend into unrelated subfolders.
    """
    wanted = getattr(selection, 'folder_names', None) or {}
    if not wanted:
        return
    projects = projects_by_id(data)
    children = {}
    for project_id, paths in wanted.items():
        if project_id not in projects:
            raise NotFound('A requested project was not found')
        for path in dict.fromkeys(paths):
            parents = [projects[project_id].rootFolder]
            for segment in [part for part in path.split('/') if part]:
                matches = []
                for parent in parents:
                    key = id(parent)
                    if key not in children:
                        children[key] = (parent, read_list(lambda: collection(parent.dataFolders)))
                        adsk.doEvents()
                    matches.extend(child for child, name in readable(children[key][1], lambda child: child.name,
                                                                     passed_over) if name == segment)
                if not matches:
                    raise NotFound('A requested folder path was not found; use inventory to check its current name or id')
                parents = matches


def resolve_folder_ids(data, selection, log=None):
    """Add the path of every folder chosen by id, by ids from the project root down: exactly that
    folder, whatever its name (a name may hold "/", and a sibling may have the same name).
    With log, a counts-only line every FIND_LOG_EVERY folders listed."""
    wanted = getattr(selection, 'folder_ids', None) or {}
    if not wanted:
        return
    projects = projects_by_id(data)
    for project_id, identities in wanted.items():
        if project_id not in projects:
            raise NotFound('Project %s was not found' % project_id)
        for identity in identities:
            def listed(count):
                if log is not None and count % FIND_LOG_EVERY == 0:
                    log.write('finding folder: %d folders listed' % count)
            path = find_folder(projects[project_id].rootFolder, identity, listed=listed)
            if path is None:
                raise NotFound('Folder id %s was not found in project %s' % (identity, project_id))
            if selection.projects.get(project_id, []) is not None:
                selection.projects.setdefault(project_id, []).append(path)


def wait_for_hubs(app, timeout, log):
    deadline = time.monotonic() + timeout
    while not app.data.dataHubs.count:
        if time.monotonic() >= deadline:
            raise TimeoutError('No hubs appeared; is Fusion signed in?')
        adsk.doEvents()
        time.sleep(0.5)


def select_hubs(data, hubs):
    """Data view holding only the hubs with these ids (all their projects); NotFound when one is
    not in the account."""
    wanted = [str(hub) for hub in hubs]
    present = {identity: hub for hub, identity in readable(read_list(lambda: collection(data.dataHubs)),
                                                           lambda hub: str(hub.id), passed_over)}
    missing = [hub for hub in wanted if hub not in present]
    if missing:
        raise NotFound('%d of %d hub ids were not found' % (len(missing), len(wanted)))
    chosen, left_out = _View(), []
    chosen.chosen_hubs = True
    chosen.dataHubs = Listing([hub for identity, hub in present.items() if identity in wanted])
    view = select_projects(chosen, lambda hub, project: True, lambda where, error: left_out.append((where, error)))
    view.left_out = left_out  # reported by the walk and the inventory
    return view


class _Folder:
    """A folder of a design list's data view: only the chosen files. They sit below the real
    folders' names and ids (walk() and the Exporter see the account's own layout)."""
    def __init__(self, name=None, identity=None):
        self.name, self.id = name, identity
        self.files, self.children = [], {}

    @property
    def dataFiles(self):
        return Listing(self.files)

    @property
    def dataFolders(self):
        return Listing(self.children.values())


def newest(file):
    """The current version of a cloud file: the file itself, or its latestVersion when Fusion
    handed out an older one (a link names the version it uses)."""
    try:
        latest = getattr(file, 'latestVersion', None)
        if latest is not None and int(getattr(file, 'latestVersionNumber', 0) or 0) > int(file.versionNumber):
            return latest
    except Exception:
        pass
    return file


def find_design(data, identity):
    """The current version of the cloud file with this lineage id (Data.findFileById), or None
    when the account has none (or Fusion raises on it)."""
    try:
        file = data.findFileById(identity)
    except Exception:
        return None
    return newest(file) if file else None


def place_of(data, file):
    """(hub, project, FolderPath) of a cloud file, from its parents: DataFile.parentFolder up to the
    project's root folder (DataFolder.parentFolder, isRoot), DataFile.parentProject and
    DataProject.parentHub (else the hub listing that project). Raises when Fusion cannot say."""
    project = file.parentProject
    hub = getattr(project, 'parentHub', None)
    if hub is None:
        hub = next((h for h in collection(data.dataHubs)
                    if any(str(p.id) == str(project.id) for p in collection(h.dataProjects))), None)
        if hub is None:
            raise NotFound('The hub of a design was not found')
    names, ids = [], []
    folder = file.parentFolder
    while folder is not None and not getattr(folder, 'isRoot', False):
        parent = getattr(folder, 'parentFolder', None)
        if parent is None:
            break  # the root folder itself (a Fusion without isRoot)
        names.insert(0, folder.name)
        ids.insert(0, None if getattr(folder, 'id', None) is None else str(folder.id))
        folder = parent
    return hub, project, FolderPath(names, ids)


def design_list(data, identities, include_references=True, log=None):
    """A data view holding exactly the designs with these lineage ids (their current version), in
    their own hub, project, and folders, so the export lands in the usual layout; with
    include_references also every design they link to (DataFile.childReferences, recursively, each
    once, at its current version). Returns (view, number of designs). NotFound when a listed id is
    not in the account; a linked design that cannot be found is left out (the assembly records
    the link, with no exported file). A design Fusion finds but cannot place (its id, project, or
    folders cannot be read) is left out too: the view's left_out counts them for the walk to report.

    For the gaps a run leaves: designs_at maps each folder (gaps.place_keys) to the ids of its designs,
    () to those without a place; uploads_of holds the designs with a linked design that was still being
    uploaded; linked is include_references."""
    requested = [str(identity) for identity in identities]
    queue = list(requested)
    seen, missing, unreadable, linked_missing = set(), [], 0, 0
    hubs = {}  # hub id -> (hub, {project id: (project, root _Folder)})
    unplaced = []
    designs_at, uploads_of, parents, links_read = {}, [], {}, set()
    count = unfinished = 0

    def placed(file):
        identity = str(file.id)
        hub, project, path = place_of(data, file)
        hub_id, project_id = str(hub.id), str(project.id)
        known = hubs.get(hub_id) or (Place(hub), {})
        if project_id not in known[1]:
            known[1][project_id] = (Place(project), _Folder())
        hubs[hub_id] = known
        return identity, hub_id, project_id, path

    def stands_for(key, identity):
        if not is_unfinished_upload(identity):  # a local path: never recorded
            designs_at.setdefault(key, []).append(identity)

    while queue:
        identity = queue.pop(0)
        if identity in seen:
            continue
        seen.add(identity)
        adsk.doEvents()
        if is_unfinished_upload(identity) and identity not in requested:
            unfinished += 1  # a linked design still being uploaded: left out, and counted by the export
            uploads_of.append(parents[identity])
            continue
        file = find_design(data, identity)
        if file is None:
            if identity in requested:
                missing.append(identity)
            else:
                linked_missing += 1
            continue
        try:
            file_id, hub_id, project_id, path = read_item(file, placed)
        except ItemsUnreadable as error:
            unplaced.append(error)
            stands_for((), identity)
            continue
        seen.add(file_id)
        hub, projects = hubs[hub_id]
        where = place_path(hub, projects[project_id][0], path)
        stands_for(place_keys(where, where.ids)[0], identity if is_unfinished_upload(file_id) else file_id)
        folder = hubs[hub_id][1][project_id][1]
        for name, folder_id in zip(path, path.ids):
            folder = folder.children.setdefault(folder_id or ('name:' + name), _Folder(name, folder_id))
        folder.files.append(file)
        count += 1
        if include_references:
            try:
                links = call('references', lambda: [str(child.id) for child in collection(file.childReferences)])
                queue.extend(links)
                links_read.add(file_id)
                for link in links:
                    parents.setdefault(link, identity)
            except Exception:
                unreadable += 1  # recorded on the design's own entry as its export reads them
    if missing:
        raise NotFound('%d of %d design ids were not found' % (len(missing), len(requested)))
    if log is not None:
        log.write('design list: %s (%d listed, %d linked designs not found, %d with links not read)'
                  % (plural(count, 'design'), len(requested), linked_missing, unreadable))
    views = []
    for hub, projects in hubs.values():
        hub_view = _View()
        hub_view.id, hub_view.name = hub.id, hub.name
        project_views = []
        for project, root in projects.values():
            project_view = _View()
            project_view.id, project_view.name, project_view.rootFolder = project.id, project.name, root
            project_views.append(project_view)
        hub_view.dataProjects = Listing(project_views)
        views.append(hub_view)
    view = _View()
    view.dataHubs = Listing(views)
    view.left_out = [([], ItemsUnreadable(str(unplaced[0]), len(unplaced)))] if unplaced else []
    view.unfinished_uploads = unfinished
    view.designs_at, view.links_read = designs_at, links_read
    view.uploads_of = [identity for identity in dict.fromkeys(uploads_of) if not is_unfinished_upload(identity)]
    return view, count


class _View:
    pass


DIAGNOSTIC_CLASSES = [('core', 'DataFile'), ('core', 'Document'), ('core', 'DataFolder'),
                      ('fusion', 'ExportManager'), ('fusion', 'FusionArchiveExportOptions'),
                      ('fusion', 'FusionDocument'), ('core', 'Application')]
TEXT_COMMAND = re.compile(r'archive|f3z|f3d|export|download', re.IGNORECASE)


def diagnostics(app):
    """API surface relevant to exporting, from this Fusion build. Contains no account data."""
    import adsk.fusion
    modules = dict(core=adsk.core, fusion=adsk.fusion)
    classes = {}
    for module, name in DIAGNOSTIC_CLASSES:
        cls = getattr(modules[module], name, None)
        if cls is None:
            classes[name] = None
            continue
        members = {}
        for member in sorted(m for m in dir(cls) if not m.startswith('_')):
            doc = getattr(getattr(cls, member, None), '__doc__', None) or ''
            members[member] = doc.strip()[:600]
        classes[name] = members
    try:
        listing = app.executeTextCommand('TextCommands.List /hidden')
        commands = [line.strip() for line in listing.splitlines() if TEXT_COMMAND.search(line)]
    except Exception as error:
        commands = ['unavailable: ' + type(error).__name__]  # the message can name a design
    return dict(fusion_version=app.version, classes=classes, text_commands=commands)


def inventory(data, log, stop=lambda: False, output=None):
    """List every hub, project, and file without opening anything.

    Logs one counts-only line per project, saves inventory.json after each project so a long
    listing can be used (or resumed by eye) before it ends. Cancellation is checked
    between files and folders as well as projects, including folders with no files.
    """
    hubs, errors, stopped = {}, [], False
    progress_at = time.monotonic()
    progress_context = None
    file_count = 0
    counts = dict(projects=0, files=0, designs=0, links_out_of_date=0, links_unreadable=0,
                  unfinished_uploads=0)

    def count_file(item, delta=1):
        counts['files'] += delta
        counts['designs'] += delta * (item['extension'].lower() == 'f3d')
        counts['links_out_of_date'] += delta * bool(item.get('references_out_of_date'))
        counts['links_unreadable'] += delta * bool(item.get('references_unreadable'))
        counts['unfinished_uploads'] += delta * bool(item.get('unfinished_upload'))

    def cancelled():
        nonlocal stopped, progress_at
        current = time.monotonic()
        if progress_context is not None and current - progress_at >= 3:
            log.write('inventory hub %d/%d project %d/%d: %s'
                      % (*progress_context, plural(file_count, 'file')))
            progress_at = current
        adsk.doEvents()
        stopped = stopped or bool(stop())
        return stopped

    records = {}

    def unreadable(where, error):
        note_unreadable(errors, where, error, records)

    def summary():
        # Keep counts as files arrive instead of rescanning every earlier project at
        # each checkpoint. The checkpoint still includes every completed project.
        return dict(schema_id=INVENTORY_SCHEMA_ID, hubs=hubs, unreadable=errors, stopped=stopped,
                    counts=dict(counts, hubs=len(hubs), unreadable=len(errors)))

    for where, error in getattr(data, 'left_out', None) or []:
        unreadable(where, error)
    hub_list = readable(read_list(lambda: collection(data.dataHubs)), Place, lambda error: unreadable([], error))
    for hub_number, (_, hub) in enumerate(hub_list, 1):
        h = hubs.setdefault(str(hub.id), dict(name=hub.name, projects={}))
        try:
            projects = read_list(lambda: collection(hub.source.dataProjects))
        except Exception as error:
            unreadable(place_path(hub), error)
            continue
        projects = readable(projects, Place, lambda error: unreadable(place_path(hub), error))
        for project_number, (_, project) in enumerate(projects, 1):
            if cancelled():
                break
            project_id = str(project.id)
            previous = h['projects'].get(project_id)
            if previous is None:
                counts['projects'] += 1
            else:
                for item in previous['files']:
                    count_file(item, -1)
            p = h['projects'][project_id] = dict(name=project.name, files=[])
            progress_context = (hub_number, len(hub_list), project_number, len(projects))
            file_count = 0
            view = _one_project(hub, project)
            for _, _, path, file in walk(view, unreadable, cancelled=cancelled):
                try:
                    facts = read_item(file, FileFacts)
                except ItemsUnreadable as error:
                    unreadable(place_path(hub, project, path), error)
                    continue
                unfinished = is_unfinished_upload(facts.id)
                item = dict(id=None if unfinished else str(facts.id), name=facts.name, path=path,
                            folder_ids=path.ids, extension=str(facts.fileExtension or ''),
                            version=int(facts.versionNumber))
                if unfinished:
                    item['unfinished_upload'] = True
                if item['extension'].lower() == 'f3d':
                    problems = []
                    item.update(reference_facts(file, problems))  # properties of the file in hand: nothing is listed
                    if problems:
                        item.update(references_unreadable=True, references_error=problems[0])
                p['files'].append(item)
                count_file(item)
                file_count += 1
            log.write('inventory hub %d/%d project %d/%d: %s'
                      % (hub_number, len(hub_list), project_number, len(projects), plural(len(p['files']), 'file')))
            if output is not None:
                atomic_write(output / 'inventory.json', summary())
            if stopped:
                break
        if stopped:
            log.write('inventory stopped')
            break
    listing = summary()
    if output is not None:
        atomic_write(output / 'inventory.json', listing)
    counts = listing['counts']
    log.write('inventory: %s, %s, %s, %s, %d unreadable%s'
              % (plural(counts['hubs'], 'hub'), plural(counts['projects'], 'project'), plural(counts['files'], 'file'),
                 plural(counts['designs'], 'design'), counts['unreadable'],
                 ', %d still being uploaded' % counts['unfinished_uploads'] if counts['unfinished_uploads'] else ''))
    return listing


def _one_project(hub, project):
    """Data view holding just this project (both Places), without listing the hub's projects again."""
    hub_view = type('HubView', (), {})()
    hub_view.id, hub_view.name, hub_view.dataProjects = hub.id, hub.name, Listing([project])
    view = type('DataView', (), {})()
    view.dataHubs = Listing([hub_view])
    return view


def open_document_facts(app):
    """open_documents: how many documents are open in Fusion now; open_documents_with_work: how
    many of them hold a cloud file or unsaved changes (anything but an empty, unsaved "Untitled").
    A document whose state cannot be read counts as one with work; when the documents cannot be
    listed at all, both are None (unknown: the launcher then never closes Fusion)."""
    try:
        total = work = 0
        for document in collection(app.documents):
            total += 1
            try:
                cloud = document.dataFile is not None
            except Exception:
                try:
                    cloud = bool(document.isSaved)  # saved once: it has a cloud file
                except Exception:
                    cloud = True
            try:
                modified = bool(document.isModified)
            except Exception:
                modified = True
            if cloud or modified:
                work += 1
        return dict(open_documents=total, open_documents_with_work=work)
    except Exception:
        return dict(open_documents=None, open_documents_with_work=None)


BUSY = ('An export started from the toolbar button is running in Fusion. '
        'Run this command again when it has finished.')


def reject_busy(app, config_path, reason=BUSY):
    """Answer a job that cannot start now: consume autorun.json and write a "busy" result into
    autorun-output beside the add-in, where the launcher looks for it. Never into the job's output
    folder: that may be the folder the running export writes to."""
    config_path = Path(config_path)
    output = config_path.parent / 'autorun-output'
    try:
        config_path.replace(config_path.with_name(config_path.name + '.last'))
    except OSError:
        pass  # gone already
    os.makedirs(long_path(output), exist_ok=True)
    log = Log(output)
    log.result.update(busy=True, finished=now(), fusion_version=getattr(app, 'version', None),
                      errors=[dict(stage='busy', error=reason, traceback='')])
    log.write('autorun busy')
    atomic_write(output / 'autorun-result.json', log.result)
    return log.result


def usable_folder(output):
    """None when the job's output folder exists or could be created; else one plain line saying
    Fusion cannot use it (a drive letter the launcher sees but Fusion's session does not, a
    folder it may not create)."""
    try:
        os.makedirs(long_path(output), exist_ok=True)
        if os.path.isdir(long_path(output)):
            return None
        problem = 'it is not a folder'
    except OSError as error:
        problem = error.strerror or type(error).__name__
    return ('Fusion cannot use the output folder %s (%s). A network drive must be connected for Fusion '
            'too; or choose another folder.' % (output, problem))


def run_autorun(app, config_path, hooks=None):
    """Run the job in config_path. Every job taken gets an autorun-result.json the launcher finds:
    in the output folder, or in autorun-output beside the add-in when the job cannot be read or
    the output folder cannot be used. hooks: see Hooks."""
    config_path = Path(config_path)
    return run_settings(app, lambda: read_config(config_path), config_path.parent / 'autorun-output', hooks)


# Why a job ended without running to its end (result["reason"]; a protocol job's status reason,
# jobs.py), by the error that ended it.
REASON_UNUSABLE, REASON_NOT_SIGNED_IN, REASON_NOT_FOUND, REASON_BUSY, REASON_INVALID, REASON_ERROR = (
    'output_unusable', 'not_signed_in', 'not_found', 'folder_busy', 'invalid_job', 'error')


def reason_of(error):
    if isinstance(error, NotFound):
        return REASON_NOT_FOUND
    if isinstance(error, TimeoutError):
        return REASON_NOT_SIGNED_IN
    if isinstance(error, FolderBusy):
        return REASON_BUSY
    return REASON_ERROR


class Hooks:
    """What a job from another program (jobs.py) adds to a run: more ways to cancel, progress
    reports, a hub filter, and a design list. The defaults change nothing. An autorun.json job only
    has its progress reported (jobs.RunHooks)."""
    hubs = None          # hub ids: only their projects (with designs "all")
    designs = None       # lineage ids: exactly these designs (and, with include_references, theirs)
    include_references = True
    total = None         # set to the design list's size once it is known

    def cancelled(self):
        return False

    def progress(self, state):
        pass


def run_settings(app, settings, beside, hooks=None):
    """Run a job: settings() gives (output,) + check_settings(...) (raising with .output set when
    the job names its folder but is not valid). The result (autorun-result.json, also returned)
    goes into the output folder, or into beside when the job cannot be read or its folder cannot
    be used. result["reason"] says why a job ended with an error (reason_of); hooks: see Hooks."""
    hooks = hooks or Hooks()
    log = None
    started = time.monotonic()
    try:
        unusable = None
        try:
            (output, mode, selection, limit, timeout, other_files, linked_copies, step, archive, older_versions,
             tool_libraries, f3z_bundles, memory_guard) = settings()
        except Exception as error:
            output = getattr(error, 'output', None) or beside
            raise
        finally:
            unusable = usable_folder(output)
            if unusable is not None:
                output = beside
                os.makedirs(long_path(beside), exist_ok=True)
            log = Log(output)
        if unusable is not None:
            raise ValueError(unusable)
        log.result.update(mode=mode, fusion_version=app.version, selection=selection.describe(), limit=limit,
                          other_files=other_files, step=step, archive=archive, older_versions=older_versions,
                          tool_libraries_choice=('only' if tool_libraries == TOOL_LIBRARIES_ONLY
                                                 else 'on' if tool_libraries else 'off'), f3z_bundles=f3z_bundles,
                          recent_first=getattr(selection, 'recent_first', False))
        cloud_versions = getattr(selection, 'cloud_versions', CLOUD_OFF)
        if cloud_versions != CLOUD_OFF:
            log.result['cloud_versions'] = cloud_versions
        log.write('autorun start ' + mode)
        if mode == 'diagnostics':
            report = diagnostics(app)
            atomic_write(output / 'diagnostics.json', report)
            log.result['counts'] = dict(classes=sum(1 for v in report['classes'].values() if v is not None),
                                        text_commands=len(report['text_commands']))
            return log.result
        wait_for_hubs(app, timeout, log)
        data = app.data

        def cancelled():
            return os.path.exists(long_path(output / 'STOP')) or hooks.cancelled()
        if hooks.hubs:
            data = select_hubs(data, hooks.hubs)
            log.result['hubs_matched'] = data.dataHubs.count
        validate_folder_names(data, selection)
        resolve_folder_ids(data, selection, log)
        log.result['selection'] = selection.describe()
        if not selection.everything:
            wanted = set(selection.projects)
            data = select_projects(data, selection.keeps_project)
            log.result['projects_matched'] = sum(view.dataProjects.count for view in collection(data.dataHubs))
            if log.result['projects_matched'] != len(wanted):
                raise NotFound('Only %d of %d requested projects were found'
                               % (log.result['projects_matched'], len(wanted)))
        if hooks.designs is not None:
            data, hooks.total = design_list(app.data, hooks.designs, hooks.include_references, log)
            log.result.update(selection='%s by id' % plural(hooks.total, 'design'), designs_listed=hooks.total)
        if mode == 'inventory':
            listing = inventory(data, log, stop=cancelled, output=output)
            log.result['counts'] = listing['counts']
            log.result['discovery_errors'] = len(listing['unreadable'])
            log.result['unreadable_items'] = unreadable_items(listing['unreadable'])
            log.result['cancelled'] = log.result['canceled'] = bool(listing.get('stopped'))
        else:
            exporter = Exporter(output, FusionAdapter(app), error_callback=log.error)
            exporter.memory_guard = memory_guard
            exporter.recent_first = getattr(selection, 'recent_first', False)
            listed_at = None

            def progress(state):
                nonlocal listed_at
                if state['phase'] == 'listing' and state.get('listing_first'):  # everything is listed before a design
                    current = time.monotonic()
                    if listed_at is None or current - listed_at >= LISTING_REPORT_SECONDS:
                        log.write('listing project %d/%d: %s' % (state['project'], state['projects'],
                                                                 plural(state['design'], 'item')))
                        listed_at = current
                if state['phase'] == 'design':  # counts only: names stay out of the log
                    log.write('project %d/%d design %d' % (state['project'], state['projects'], state['design']))
                hooks.progress(state)
                adsk.doEvents()

            exporter.design_formats = getattr(selection, 'design_formats', [])
            exporter.drawings, exporter.drawing_formats, exporter.retry_drawings = getattr(selection, 'drawing_options', (False, ['dxf', 'dwg', 'pdf'], False))
            exporter.electronics, exporter.retry_electronics = getattr(selection, 'electronics_options', (False, False))
            try:
                log.result['counts'] = exporter.run(
                    data, cancelled=cancelled, progress=progress, limit=limit,
                    selection=selection, other_files=other_files, linked_copies=linked_copies, step=step,
                    older_versions=older_versions, tool_libraries=bool(tool_libraries),
                    details=getattr(selection, 'details', False), designs=tool_libraries != TOOL_LIBRARIES_ONLY, f3z_bundles=f3z_bundles, archive=archive,
                    cloud_versions=cloud_versions)
            finally:
                try:
                    write_report(exporter)
                except OSError as error:
                    log.write('report not written: ' + type(error).__name__)
            info = exporter.run_info
            log.result.update(found=info.get('found'), drawing_formats=info.get('drawing_formats'),
                              canceled=info['canceled'], cancelled=info['cancelled'],
                              stopped_reason=info.get('stopped_reason'), stopped_code=info.get('stopped_code'),
                              low_space=info.get('low_space'), free_bytes=info.get('free_bytes'),
                              discovery_errors=len(info['discovery_errors']),
                              unreadable_items=unreadable_items(info['discovery_errors']),
                              bytes=sum(f['bytes'] for e in exporter.manifest['entries']
                                        if e['status'] == 'done' for f in e['files']),
                              memory=info.get('memory'), gc=info.get('gc'), memory_rule=info.get('memory_rule'),
                              memory_guard=info.get('memory_guard', 'on'), low_memory=bool(info.get('low_memory')))
            if info.get('unfinished_uploads'):
                log.result['unfinished_uploads'] = info['unfinished_uploads']
            earlier = gap_counts(earlier_gaps(exporter.manifest))
            if 'earlier_discovery_errors' in earlier:
                log.result['earlier_discovery_errors'] = earlier['earlier_discovery_errors']
            if 'earlier_unreadable_items' in earlier:
                log.result['earlier_unreadable_items'] = earlier['earlier_unreadable_items']
            if 'earlier_unfinished_uploads' in earlier:
                log.result['earlier_unfinished_uploads'] = earlier['earlier_unfinished_uploads']
            if info.get('step_designs', 0) > 0:
                log.result['seconds_per_step'] = {
                    step: round(seconds / info['step_designs'], 1)
                    for step, seconds in info.get('step_seconds', {}).items()}
            if 'stall_max_seconds' in info:
                log.result['stall_max_seconds'] = round(info['stall_max_seconds'], 1)
                log.result['stalls_over_5s'] = info.get('stalls_over_5s', 0)
            for done in ('moved', 'removed'):
                if info.get(done):
                    log.result[done] = info[done]
            if info.get('versions_unlisted'):
                log.result['versions_unlisted'] = info['versions_unlisted']
            if isinstance(info.get('tool_libraries'), dict):
                tally = info['tool_libraries']
                # Counts only (the locations' error texts can hold names): what the launcher prints.
                log.result['tool_libraries'] = dict(
                    (key, tally.get(key)) for key in ('found', 'exported', 'up_to_date', 'failed', 'tools_exported',
                                                      'tools_up_to_date', 'moved', 'kept', 'removed', 'warning'))
                log.result['tool_libraries']['unreadable'] = len(tally.get('unreadable') or [])
            if isinstance(info.get('f3z'), dict):
                # Counts, and how many for each reason (the reasons never name a design).
                log.result['f3z'] = dict((key, value) for key, value in info['f3z'].items() if key != 'error')
            if info.get('experiment_linked_copies'):
                log.result['experiment_linked_copies'] = info['experiment_linked_copies']
            # For the launcher's --restart-fusion: it closes Fusion only when nothing is open in it
            # that someone could be working on.
            log.result.update(open_document_facts(app))
            line = memory_line(info)
            if line:
                log.write(line)
    except Exception as error:
        if log is not None:
            log.error('autorun', error)
            log.result['reason'] = REASON_UNUSABLE if unusable is not None else reason_of(error)
            log.result['error_type'] = type(error).__name__
            if unusable is not None:  # the line says it all; the traceback adds nothing
                log.result['errors'][-1].update(error=unusable, traceback='')
    finally:
        if log is not None:
            log.result['finished'] = now()
            log.result['timings']['total_seconds'] = time.monotonic() - started
            log.write('autorun finished')
            try:
                atomic_write(log.output / 'autorun-result.json', log.result)
            except OSError as error:
                if log.output == beside:
                    raise
                # The output folder went away or became unwritable: answer beside the add-in.
                log.result['errors'].append(dict(stage='autorun', traceback='', error=(
                    'The result could not be written in the output folder %s (%s).'
                    % (log.output, error.strerror or type(error).__name__))))
                os.makedirs(long_path(beside), exist_ok=True)
                atomic_write(beside / 'autorun-result.json', log.result)
    return log.result if log else None
