"""Adapter using Autodesk's public Fusion API. Imported only inside Fusion."""
import importlib
import os
import re
from pathlib import Path
import shutil
import time

import adsk.core
import adsk.fusion
from .stalls import call
from .words import join_list
from . import checks, readable
from .core import (DRAWING_REASON, ELECTRONICS_OLD_FUSION, RECIPE_BOTH, RECIPE_COMPUTE, RECIPE_INNERMOST, UNSUPPORTED,
                   native_reason, DesignCanceled, DrawingTimeout, electronics_ending, ElectronicsTimeout, ElectronicsUnavailable, NonDesign, NotSaved,
                   OpenInFusion, DesignProblem, StepNotWritten, collection, disk_full, extension_of, is_drawing, is_electronics,
                   is_unfinished_upload)
from .names import LINKED_SUFFIX, fusion_path, long_path
from .staging import Staging
from .upaxis import up_axis

# Fusion's own types other than designs (core.UNSUPPORTED): the exporter records them without
# asking Fusion; download() refuses them too, in case it is ever handed one.
FUSION_NATIVE = UNSUPPORTED | {'f2d'}
# A drawing opened hidden never finished opening on Fusion 2707 (no sheets after 40 minutes,
# macOS, 2026-12-07); opened shown it was ready in seconds. It is closed again after export.
DRAWING_OPEN_VISIBLE = True
# The whole wait for one drawing (opening it and its sheets showing) is at most this long; then it is
# closed without saving, recorded as failed, and the run goes on (core.DRAWING_TIMEOUT_LIMIT in a
# row stops drawing export for the run).
DRAWING_OPEN_TIMEOUT = 10 * 60
DRAWING_SETTLE_SECONDS = 10
# Seconds each try waits for Fusion to write a drawing file after its export call returned; two tries.
DRAWING_WRITE_WAITS = (3, 10)
# Electronics files (the preview adsk.electron API, Fusion from May 2026): one is open at a time,
# opened shown (as the drawings are), waited for within a bound, closed without saving, and Fusion is
# let settle before the next one (real Fusion crashed on a board closed and a schematic opened at
# once).
ELECTRONICS_OPEN_TIMEOUT = 5 * 60
ELECTRONICS_SETTLE_SECONDS = 5
ELECTRONICS_WRITE_WAIT = 10   # seconds to wait for a file Fusion was asked to write
ELECTRONICS_PRODUCTS = {'fbrd': 'Board', 'fsch': 'Schematic', 'flbr': 'Library'}
POLL_SECONDS = 0.25
STABLE_POLLS = 4
PRODUCT_TRIES = 5         # a just-opened document's products can fail to read the first time


# Cloud ids of documents this add-in opened (hidden) and Fusion did not close yet. Kept for the
# whole Fusion session, not one run, so a later run still knows they are the add-in's own.
LEFT_OPEN = set()
# Cloud ids of documents whose links this add-in removed in memory (see linked_copy) and that are
# not closed yet. Such a document is never exported from again: its export would not be the
# design as it is in the account.
BROKEN = set()

# The experimental copy of an assembly with its linked parts included (linked_copy), written only
# while the testing switch core.LINKED_COPIES_ENV is on. Not offered to users: copies written by
# the first recipe crashed Fusion when opened (File > Open and the import API alike), and the
# recipes here (core.LINK_RECIPES) each opened once, on one assembly. Fusion also refuses
# breakLink for some occurrences ("essential dependent instances"); that copy is then skipped.
LINK_PASSES = 10          # at most this many passes over the occurrences (breaking one can expose more)
SETTLE_EVENTS = 5         # adsk.doEvents calls after design.computeAll(), before the copy is exported
LINK_SLOW_SECONDS = 120   # removing the links of one design taking longer is recorded as slow
OPEN_IN_FUSION = 'open in Fusion; close it to get the copy with linked parts'
LINKS_UNKNOWN = "Fusion could not list this design's linked components"


class FusionAdapter:
    def __init__(self, app):
        self.app = app
        self.details = {}  # facts about the last exported design, stored in its manifest entry
        self.staging = None  # set by the Exporter: where Fusion writes before files are moved
        # Documents this add-in opened and could not close yet (see LEFT_OPEN). They are its own
        # (opened hidden, never shown to the user), so they may be closed or exported from
        # later even though they are open "before" a later export.
        self.left_open = LEFT_OPEN
        self.broken = BROKEN
        # The documents open when the run began (begin_run; None outside a run): never closed.
        self.at_start = None
        # Documents closed after the item that left them had finished (Fusion opened them late).
        self.late_closed = 0
        # Testing only: the recipe (core.LINK_RECIPES) for the experimental
        # "<stem> (with linked parts, experimental).f3d" of a design with linked components, or
        # None (off, the default). The Exporter sets it from core.LINKED_COPIES_ENV or the job.
        self.linked_copies = None
        # Write <stem>.step too (the dialog's STEP box, the job's "step"; set by the Exporter).
        self.step = True
        self.design_formats = []
        self.readable_details = False
        self.keep_roles = set()
        # Write <stem>.f3d (False: the STEP only, which must then be written; set by the Exporter).
        self.archive = True
        self.clock = time.monotonic

    def references(self, data_file):
        """Designs this one references (linked components, derives), by cloud id, name, and the
        version it uses (versionNumber of the DataFile Fusion lists; left out when unreadable).

        The Fusion API can only write a design's own archive (.f3d), never a .f3z bundle with
        its references, so the links are recorded instead; each referenced design in the
        account is exported in its own right.
        """
        found = []
        for child in self.children(data_file):
            # A linked design still being uploaded has a local path for an id: never recorded. The
            # link is read again on the next run (Exporter.links_without_versions).
            identity = str(child.id)
            reference = dict(id=None if is_unfinished_upload(identity) else identity, name=child.name)
            try:
                version = child.versionNumber  # the version of it this design uses (f3z.py matches by it)
                if isinstance(version, int) and not isinstance(version, bool):
                    reference['version'] = version
            except Exception:
                pass  # unknown: an .f3z built later takes the newest exported version
            found.append(reference)
        return found

    def observe(self, design, data_file):
        """Called with each opened design before export; records facts for the manifest."""
        # Y-up or Z-up, from the design's own named views (read only; upaxis.up_axis never raises).
        axis, problem = up_axis(design)
        self.details['up_axis'] = axis
        if problem:
            self.details['up_axis_error'] = problem
        try:
            # Distinct solid bodies over all components (including hidden ones) (the .f3d keeps all).
            self.details['solid_bodies'] = sum(
                1 for component in collection(design.allComponents)
                for body in collection(component.bRepBodies) if body.isSolid)
        except Exception as error:
            # Counting is for checking only; it never stops an export.
            self.details['count_error'] = str(error)
        try:
            self.details.update(visible_counts(design.rootComponent))
        except Exception as error:
            self.details['count_error'] = str(error)
        if self.details.get('solid_bodies') == 0:
            # Only for a design with no solid bodies: what it holds instead (its note says so).
            try:
                self.details['surface_bodies'] = sum(
                    1 for component in collection(design.allComponents)
                    for body in collection(component.bRepBodies) if not body.isSolid)
                self.details['mesh_bodies'] = sum(
                    component.meshBodies.count for component in collection(design.allComponents))
            except Exception:
                self.details.pop('surface_bodies', None)  # unknown: the note names both
                self.details.pop('mesh_bodies', None)

    def open_ids(self):
        """Cloud ids of the documents open now. A document without a cloud file (new and never
        saved) has no id; it is never one this add-in opened, so it is simply not listed."""
        ids = set()
        for document in collection(self.app.documents):
            identity = document_id(document)
            if identity is not None:
                ids.add(identity)
        return ids

    def snapshot(self):
        """The documents open now (OpenDocuments). Never raises: when they cannot be listed, an
        empty snapshot that protects every document (see OpenDocuments.unknown)."""
        try:
            return OpenDocuments(list(collection(self.app.documents)))
        except Exception:
            return OpenDocuments(None)

    def begin_run(self):
        """Called by the Exporter as a run starts: remembers the documents open now, which this
        add-in never closes (the user's, and anything else that was there). Returns how many."""
        settle_documents()
        self.child_cache = {}  # links can change between runs
        self.at_start = self.snapshot()
        self.late_closed = 0
        self.shown_links = set()
        return self.at_start.count

    def finish_run(self):
        """Called by the Exporter as a run ends: closes what the run left open, then returns
        (documents open now, documents closed after their own item had finished). Never raises.

        Closed: every cloud design that was not open when the run began and is hidden (this
        add-in's own, or a linked design Fusion opened with one; the user cannot have edited a
        hidden document), or shown but unmodified; and an empty, unmodified, never-saved
        "Untitled" that Fusion made during the run, but only while another document stays shown
        (with none shown, Fusion would at once make another one). Never closed: a document open
        when the run began, a modified shown one, a local document with anything in it, and any
        document that cannot be read."""
        closed = 0
        try:
            settle_documents()
            if self.at_start is not None:
                documents = list(collection(self.app.documents))
                for document in documents:  # cloud designs first: the Untitled check counts what is left shown
                    if is_cloud(document) and self.leftover(document):
                        closed += 1 if self.close(document) else 0
                for document in documents:
                    if not is_cloud(document) and self.leftover(document):
                        closed += 1 if self.close(document) else 0
                documents = None
                settle_documents()
            count = self.app.documents.count
        except Exception:
            count = None
        self.at_start = None  # holds the user's documents: not kept past the run
        closed += self.late_closed
        self.late_closed = 0
        return count, closed

    def leftover(self, document):
        """At the end of a run: whether document is one the run left behind and may be closed
        (see finish_run)."""
        if not valid(document) or self.at_start is None:
            return False
        identity = document_id(document)
        if not visible(document) and identity is not None and identity in self.left_open:
            return True
        if self.at_start.holds(document):
            return False
        if is_cloud(document):
            return (not visible(document) or
                    (document_id(document) in self.shown_links and not modified(document)))
        return (document_key(document) is not None and not modified(document) and never_saved(document)
                and empty_design(document) and self.other_shown(document))

    def other_shown(self, document):
        """Whether a document other than this one is shown in Fusion (closing this one then
        does not make Fusion open a new empty "Untitled")."""
        for other in collection(self.app.documents):
            if other is document or same_document(other, document) or not valid(other):
                continue
            if document_key(other) == document_key(document):
                continue
            if visible(other):
                return True
        return False

    def mine(self, document, before):
        """After an item: whether this add-in may close document (open now) without asking.
        before: the documents open when the item began (an OpenDocuments).

        Never: a document that cannot be read, one without a cloud file (new and unsaved), one
        open when the run began (self.at_start; except a hidden one this add-in left open,
        LEFT_OPEN). A hidden cloud design that was not open when the run began is this
        add-in's own (opened by it, or with a design it opened, perhaps late: Fusion can open a
        linked design only after the item's own cleanup); without a run (at_start None) only
        when it was not open when the item began. A shown cloud design only when it appeared
        during this item and nobody changed it."""
        if not valid(document) or not is_cloud(document):
            return False
        hidden = not visible(document)
        if hidden and document_id(document) in self.left_open:
            return True
        if self.at_start is not None and self.at_start.holds(document):
            return False
        if hidden:
            return self.at_start is not None or not before.holds(document)
        return (document_id(document) in getattr(self, 'shown_links', set())
                and not before.holds(document) and not modified(document))

    def close(self, document):
        """Close a document this add-in opened, without saving. Never raises; False when Fusion
        did not close it (it is then remembered in left_open and tried again later). A document
        that is gone already (closing a design also closes the linked designs it pulled in) is
        closed, not an error."""
        identity = document_id(document)
        if not valid(document):
            closed = True
        else:
            try:
                closed = call('close', document.close, False) is not False
            except Exception:
                closed = not valid(document)
        if identity is not None:
            (self.left_open.discard if closed else self.left_open.add)(identity)
            if closed:
                self.broken.discard(identity)
        return closed

    def close_opened(self, before):
        """Close the documents this add-in caused to be opened since `before` (a snapshot()),
        without saving. Never raises.

        Opening an assembly makes Fusion open the designs it links to as well (and their own
        links), sometimes only a moment later; left open they pile up over a long run. So Fusion
        is first let to finish (settle_documents), then every document mine() allows is closed:
        documents are compared by cloud id and version (a linked design can open under another
        version than one already open) and by the document object, never by creationId (not
        stable on real Fusion). Documents open when the run began are never touched. A hidden
        document left by an earlier item (opened late) is closed now too and counted
        (late_closed). Returns how many documents this add-in opened are still open."""
        try:
            settle_documents()
            for document in list(collection(self.app.documents)):
                if not self.mine(document, before):
                    continue
                late = before.holds(document) and not visible(document)
                if self.close(document) and late:
                    self.late_closed += 1
            document = None
            still = self.open_ids() & self.left_open
        except Exception:
            still = set(self.left_open)
        self.left_open &= still
        if still:
            self.details['documents_left_open'] = len(still)
        return len(still)

    def acquire(self, data_file, what, failure, blocked=None):
        """(document, opened) for exporting data_file. A document already open for it is used
        as it is and never closed (opened False): the user's, if it has no unsaved edits and is
        the same version (else blocked(plain reason) is raised, default failure). One this
        add-in left open, or a hidden one opened during this run (a linked design an earlier
        assembly pulled in), is closed and opened again. Otherwise the file is opened hidden
        (opened True); failure(reason) when Fusion hands back nothing. A drawing is
        opened through this method only by the drawing exporter after it records a crash marker."""
        blocked = blocked or failure
        identity = str(data_file.id)
        candidate = None
        for existing in list(collection(self.app.documents)):
            if document_id(existing) != identity:
                continue
            if identity in self.broken and not visible(existing):
                # This add-in's own hidden copy, with its links removed: never exported from.
                if self.close(existing):
                    continue  # opened afresh below (unless the user has it open too)
                raise blocked('Fusion could not close a hidden copy of this %s that had its links removed; '
                              'restart Fusion, then run again.' % what)
            own = identity in self.left_open or (self.at_start is not None and not self.at_start.holds(existing))
            if own and not visible(existing):
                if self.close(existing):
                    continue  # opened afresh below (unless the user has it open too)
                if same_version(existing, data_file):
                    return existing, True  # still this add-in's own; closing is tried again after
                raise blocked('Fusion could not close an older version of this %s; restart Fusion, '
                              'then run again.' % what)
            if existing.isModified:
                raise (DesignProblem if blocked is OpenInFusion else blocked)('This %s is open in Fusion with unsaved changes; save or close it, then run again.'
                              % what)
            if not same_version(existing, data_file):
                raise (DesignProblem if blocked is OpenInFusion else blocked)('Another version of this %s is open in Fusion; close it, then run again.' % what)
            candidate = existing
        if candidate is not None:
            return candidate, False
        existing = None
        before = self.snapshot()
        document = call('open', self.app.documents.open, data_file, DRAWING_OPEN_VISIBLE if (is_drawing(data_file) or is_electronics(data_file)) else False)
        if not document:
            raise failure('Fusion could not open the %s' % what)
        # Fusion may hand back a document that was open already: that one is not closed.
        return document, not before.holds(document) or self.mine(document, before)

    def download(self, data_file, target):
        """Save a file that is not a design to target, its readable final path. Uploaded files
        (PDF, images, STEP...) come down as they are; drawings, electronics, and other Fusion-only
        types cannot be had through the API and are refused without asking Fusion (the exporter
        records them as unsupported before getting here). Raises NotSaved with the reason when nothing could be saved.
        Reads only: nothing in the account changes."""
        extension = str(data_file.fileExtension or '').lower().strip('.')
        if is_drawing(data_file):
            raise NotSaved(DRAWING_REASON)
        if extension in FUSION_NATIVE:
            raise NotSaved(native_reason(extension))
        staging = self.stage()
        # A short file path in a fresh folder: Fusion writes exactly that file (it would hang on
        # a long path, and the folder form writes the file under its cloud name, which can be long).
        folder = staging.fresh_folder()
        staged = os.path.join(folder, 'download' + Path(str(target)).suffix)
        try:
            try:
                result = data_file.download(fusion_path(staged), None)
            except Exception as error:
                if disk_full(error):
                    raise  # stops the run, like any write to a full disk
                raise NotSaved(reason(extension, 'Fusion could not download it: %s' % (error or type(error).__name__)))
            if result is False:
                raise NotSaved(reason(extension, 'Fusion did not download it'))
            if not os.path.isfile(long_path(staged)):
                found = []
                for place, _, names in os.walk(long_path(folder)):
                    found += [os.path.join(place, name) for name in names]
                if not found:
                    raise NotSaved(reason(extension, 'Fusion reported a download but wrote no file'))
                if len(found) > 1:
                    raise NotSaved('Fusion downloaded %d files for it; not saved' % len(found))
                staged = found[0]
            return staging.place(staged, target)
        finally:
            shutil.rmtree(long_path(folder), ignore_errors=True)

    def export_drawing(self, data_file, stem, formats, cancelled=lambda: False):
        before = self.snapshot()
        document, opened = None, False
        paths, unavailable = [], []
        self.drawing_paths = paths
        self.drawing_stuck = False
        began = time.monotonic()
        self.begin('thumbnail')
        future = thumbnail_future(data_file)
        timed_out = False
        try:
            document, opened = self.acquire(data_file, 'drawing', NotSaved, OpenInFusion)
            deadline = began + DRAWING_OPEN_TIMEOUT  # opening the file counts against the same bound
            while True:
                if cancelled():
                    raise NotSaved('Drawing export canceled')
                drawing = drawing_product(document)
                ready = False
                if drawing is not None:
                    try:
                        ready = drawing.sheets.count > 0
                    except AttributeError:
                        ready = True
                    except Exception:
                        pass
                if ready:
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    raise DrawingTimeout('Timed out waiting for the drawing to open')
                adsk.doEvents()
                time.sleep(POLL_SECONDS)
            settle = time.monotonic() + DRAWING_SETTLE_SECONDS
            while time.monotonic() < settle:
                if cancelled():
                    raise NotSaved('Drawing export canceled')
                adsk.doEvents()
                time.sleep(POLL_SECONDS)
            self.details = {'open_seconds': round(time.monotonic() - began, 3)}
            staging = self.stage()
            manager = drawing.exportManager
            for fmt in formats:
                create = getattr(manager, 'create%sExportOptions' % fmt.upper(), None)
                if create is None:
                    unavailable.append(fmt)
                    continue
                staged = staging.path('.' + fmt)
                for seconds in DRAWING_WRITE_WAITS:
                    options = create(fusion_path(staged))
                    if fmt == 'pdf':
                        options.openPDF = False
                    call('export', manager.execute, options)
                    state = wait_for_pdf(staged, seconds)
                    if state != 'missing':
                        break
                if state != 'ok':
                    raise NotSaved('Fusion did not write a complete drawing ' + fmt.upper())
                paths.append(staging.place(staged, str(stem) + '.' + fmt))
            self.details['unavailable_formats'] = unavailable
            if unavailable:
                self.details['format_note'] = 'Update Fusion to export drawings as DXF/DWG'
            self.begin('thumbnail')
            picture = save_thumbnail(future, str(stem) + '.png', staging)
            if picture:
                paths.append(picture)
            return paths
        finally:
            # Never saved. After a timeout Fusion must not be left on the stuck drawing: when it
            # will not close, drawing_stuck tells the run to stop asking it for drawings.
            if document is not None and opened:
                closed = self.close(document)
                if timed_out and not closed:
                    self.drawing_stuck = True
            self.close_opened(before)

    def export_electronics(self, data_file, stem, formats, cancelled=lambda: False):
        """Write an electronics file's exports (formats, in order: brd or sch or lbr first, then pdf and
        step) as <stem>.<format>; returns the paths. The first format is the file's own EAGLE export:
        when it fails, this raises. A later one that fails is recorded in details['format_errors'] and
        the rest go on. Raises ElectronicsUnavailable when this Fusion has no adsk.electron.
        The file is opened alone, never saved, closed, and Fusion is let settle before the next."""
        self.details = {}
        paths = []
        self.electronics_paths = paths
        self.electronics_stuck = False
        try:
            electron = importlib.import_module('adsk.electron')
        except ImportError:
            raise ElectronicsUnavailable(ELECTRONICS_OLD_FUSION)
        before = self.snapshot()
        document, opened = None, False
        began = time.monotonic()
        timed_out = False
        errors = {}
        try:
            document, opened = self.acquire(data_file, 'electronics file', NotSaved, OpenInFusion)
            deadline = began + ELECTRONICS_OPEN_TIMEOUT
            kind = ELECTRONICS_PRODUCTS[extension_of(data_file)]
            while True:
                if cancelled():
                    raise NotSaved('Electronics export canceled')
                product = electronics_product(document, electron, kind)
                if product is not None:
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    raise ElectronicsTimeout('Timed out waiting for the electronics file to open')
                adsk.doEvents()
                time.sleep(POLL_SECONDS)
            self.details['open_seconds'] = round(time.monotonic() - began, 3)
            staging = self.stage()
            for number, fmt in enumerate(formats):
                if cancelled():
                    raise NotSaved('Electronics export canceled')
                staged = staging.path('.' + fmt)
                try:
                    write_electronics(product, fmt, staged)
                    problems = wait_for_electronics(staged, fmt)
                    if problems:
                        raise NotSaved(problems)
                    paths.append(staging.place(staged, str(stem) + electronics_ending(extension_of(data_file), fmt)))
                except (AttributeError, RuntimeError, NotSaved, ValueError, TypeError) as error:
                    if number == 0:
                        raise NotSaved('Fusion could not export it as %s: %s' % (fmt.upper(), error_text(error)))
                    errors[fmt] = error_text(error)
            if errors:
                self.details['format_errors'] = errors
            return paths
        finally:
            product = None
            if document is not None and opened:
                closed = self.close(document)
                if timed_out and not closed:
                    self.electronics_stuck = True
            document = None
            self.close_opened(before)
            before = None
            self.settle_electronics()

    def settle_electronics(self):
        """Let Fusion finish with a closed electronics file before the next item is touched."""
        until = time.monotonic() + ELECTRONICS_SETTLE_SECONDS
        while time.monotonic() < until:
            adsk.doEvents()
            time.sleep(POLL_SECONDS)

    def export(self, data_file, stem):
        """Write <stem>.f3d and (when self.step) <stem>.step; returns their paths, plus <stem>.png
        when the design's thumbnail was ready by the time the files were written. A STEP Fusion
        would not write leaves the .f3d standing, with the reason in details['step_error']."""
        self.details = {}
        # Asked for first: Fusion fetches it while the design opens and exports; never waited for.
        self.begin('thumbnail')
        future = thumbnail_future(data_file)
        try:
            paths = self.export_design(data_file, stem)
            self.begin('thumbnail')
            picture = save_thumbnail(future, str(stem) + '.png', self.stage())
            self.lap('thumbnail')
        finally:
            future = None  # the picture Fusion fetched goes with it, whatever happened
        return paths + [picture] if picture else paths

    # While export_version runs: only the version asked for will do, and links are per version.
    exact_version = False

    def export_version(self, data_file, stem):
        """export() for an earlier version of a design (a DataFile from DataFile.versions): its .f3d
        and STEP, no picture."""
        self.details = {}
        self.exact_version = True
        try:
            return self.export_design(data_file, stem)
        finally:
            self.exact_version = False

    def begin(self, name):
        """Name the step before entering a blocking Fusion call: the dialog redraws (and handles
        Fusion's events) in its progress callback."""
        callback = getattr(self, 'begin_step', None)
        if callback is not None:
            callback(name)

    def lap(self, name):
        """Time since the last lap goes to name in the run's Phases (core.Phases), if any. Then
        Fusion handles its pending events once: each step of a design (open, .f3d, STEP...) is
        one blocking call, and yielding between them keeps Fusion from showing "Not Responding"
        for the whole design instead of for one step."""
        phases = getattr(self, 'phases', None)
        if phases is not None:
            phases.lap(name)
        try:
            adsk.doEvents()
        except Exception:
            pass

    def check_design_cancel(self):
        """Before each further step of a design: Cancel or STOP ends it here, with nothing placed.
        Never after its last step: work that is done is kept."""
        if getattr(self, 'design_cancelled', lambda: False)():
            raise DesignCanceled()

    def children(self, data_file):
        """The DataFiles data_file references (childReferences), read from the cloud once per
        run: the link walk before opening and the manifest's references both need them."""
        cache = getattr(self, 'child_cache', None)
        if cache is None:
            cache = self.child_cache = {}
        identity = str(data_file.id)
        if self.exact_version:  # an earlier version can link to other designs than the current one
            identity = (identity, int(data_file.versionNumber))
        if identity not in cache:
            cache[identity] = call('references', lambda: list(collection(data_file.childReferences)))
        return cache[identity]

    def stage(self):
        if self.staging is None:
            import tempfile
            self.staging = Staging(tempfile.gettempdir())
        return self.staging

    def export_design(self, data_file, stem):
        # Shown documents can also be opened by the person during the run. Only
        # known linked designs are candidates for cleanup of shown windows.
        self.begin('link_tree')
        pending, seen = [data_file], set()
        while pending:
            file = pending.pop()
            identity = str(file.id)
            if identity in seen:
                continue
            seen.add(identity)
            try:
                links = self.children(file)
                self.shown_links = getattr(self, 'shown_links', set())
                self.shown_links.update(str(link.id) for link in links)
                pending.extend(links)
            except Exception:
                pass  # Unknown links do not authorize closing shown documents.
        before = self.snapshot()
        self.lap('link_tree')
        document, opened = None, False
        try:
            self.begin('open')
            document, opened = self.acquire(data_file, 'design', RuntimeError, OpenInFusion)
            if self.exact_version and not same_version(document, data_file):
                # Never save one version under another's number.
                raise RuntimeError('Fusion opened another version of this design instead of version %d.'
                                   % int(data_file.versionNumber))
            self.lap('open')
            self.check_design_cancel()
            return self.write(document, data_file, stem, opened)
        finally:
            # Never raises: a document Fusion would not close does not undo a good export; it
            # is recorded (documents_left_open) and closed later when possible. Always without
            # saving (close(False)), also after its links were removed: nothing is ever saved.
            self.begin('close')
            if document is not None and opened:
                if not self.close(document) and self.details.get('links_broken'):
                    copy = self.details.setdefault('linked_copy', {})
                    copy['close_failed'] = True
            # Not held past this design (an exception's traceback keeps this frame alive).
            document = None
            # Also when opening or exporting failed: linked designs may be open by now.
            self.close_opened(before)
            before = None
            self.lap('close')

    def write(self, document, data_file, stem, opened=False):
        """Export an open document: <stem>.f3d and (when self.step) <stem>.step as the design is, then (only while the
        testing switch is on) for a design with linked components the experimental copy with its
        linked parts (linked_copy). When it raises, its
        variables (design, export manager) are dropped by the exporter (core.forget_frames) once
        the error is recorded."""
        design = adsk.fusion.Design.cast(read_products(document).itemByProductType('DesignProductType'))
        if not design:
            raise NonDesign('No Fusion Design product (drawing or CAM-only file)')
        fusion_document = adsk.fusion.FusionDocument.cast(document)
        if not fusion_document:
            raise NonDesign('Not a Fusion document')
        self.lap('open')  # reading the products finishes the open
        self.begin('inspect')
        self.observe(design, data_file)
        self.lap('inspect')
        # Fusion writes .f3d whatever extension is asked for (".f3z" becomes ".f3z.f3d").
        archive = str(stem) + '.f3d'
        step = str(stem) + '.step'
        manager = design.exportManager
        # Fusion hangs on long paths: it writes to short staging paths, then the files move.
        staging = self.stage()
        staged_archive, staged_step = staging.path('.f3d'), staging.path('.step')
        with_archive = self.archive or not self.step
        keep = getattr(self, 'keep_roles', set())
        if with_archive and 'archive' not in keep:
            self.begin('f3d')
            if not call('export', manager.execute, manager.createFusionArchiveExportOptions(fusion_path(staged_archive))):
                raise RuntimeError('Fusion archive export returned false')
            try:
                staged_archive = staging.ready(staged_archive)
            except OSError as error:
                if disk_full(error):
                    raise
                raise RuntimeError('Fusion reported a successful archive export but wrote no file')
        self.lap('f3d')
        if self.step or self.design_formats or self.readable_details:
            self.check_design_cancel()
        # The STEP is not wanted, or Fusion would not write it: the archive stands on its own (the
        # exporter records why; a STEP that failed is tried again on the next run). A full disk
        # still stops the run.
        problem = None
        if self.step and 'step' not in keep:
            self.begin('step')
            try:
                options = manager.createSTEPExportOptions(fusion_path(staged_step))
                self.include_hidden(options)
                if not call('export', manager.execute, options):
                    problem = 'STEP export returned false'
                else:
                    try:
                        staged_step = staging.ready(staged_step)
                    except OSError as error:
                        if disk_full(error):
                            raise
                        problem = 'Fusion reported a successful STEP export but wrote no file'
            except Exception as error:
                if disk_full(error):
                    raise
                problem = str(error) or type(error).__name__
        self.lap('step')
        if not with_archive and problem is not None:
            try:
                os.unlink(long_path(staged_step))
            except OSError:
                pass
            raise StepNotWritten('Fusion could not write the STEP file: ' + problem)  # nothing else was asked for
        written = []
        placements = []
        if with_archive and 'archive' not in keep:
            placements.append((staged_archive, archive, None))
        if self.step and problem is None and 'step' not in keep:
            placements.append((staged_step, step, None))
        elif problem is not None:
            self.details['step_error'] = problem
            try:
                os.unlink(long_path(staged_step))
            except OSError:
                pass
        self.details.update(format_errors={}, unavailable_formats=[])
        refused = getattr(self, 'refused_formats', None)
        if refused is None:
            refused = self.refused_formats = {}
        for fmt in self.design_formats:
            if fmt in keep:
                continue
            factory, extension = EXTRA_FORMATS[fmt]
            create = getattr(manager, 'create' + factory + 'ExportOptions', None)
            if create is None:
                self.details['unavailable_formats'].append(fmt)
                continue
            if fmt in refused:
                # Refused by this Fusion's license earlier in the run: not asked again per design.
                self.details['format_errors'][fmt] = refused[fmt]
                continue
            self.check_design_cancel()
            self.begin('formats')
            try:
                staged = staging.path(extension)
                # Mesh factories take geometry first; solid factories take the filename.
                options = (create(design.rootComponent, fusion_path(staged))
                           if fmt in ('stl', '3mf', 'obj') else create(fusion_path(staged)))
                if fmt == 'stl':
                    options.isOneFilePerBody = False
                    options.isBinaryFormat = True
                    options.meshRefinement = adsk.fusion.MeshRefinementSettings.MeshRefinementMedium
                if not call('export', manager.execute, options):
                    raise RuntimeError(WROTE_NOTHING % format_label(fmt))
                actual = staged
                if not os.path.isfile(long_path(actual)) and fmt == 'usd':
                    actual = staged + '.usdz'
                try:
                    actual = staging.ready(actual)
                except OSError as error:
                    if disk_full(error):
                        raise
                    raise RuntimeError(WROTE_NOTHING % format_label(fmt))
                if fmt == 'obj':
                    placements.append((actual, str(stem), fmt))
                else:
                    placements.append((actual, str(stem) + extension, fmt))
            except Exception as error:
                if disk_full(error):
                    raise
                reason = str(error) or type(error).__name__
                if license_refused(reason):
                    reason = LICENSE_REFUSED % format_label(fmt)
                    refused[fmt] = reason
                self.details['format_errors'][fmt] = reason
            self.lap('formats')
        # Read last, once Fusion has written the design's own files, so no error here costs them.
        if self.readable_details and not readable.DETAILS <= set(keep):
            self.check_design_cancel()
            self.begin('formats')
            try:
                details = readable.write(design, staging.path, os.path.basename(str(stem)),
                                         self.check_design_cancel)
                placements.extend((source, str(stem) + readable.SUFFIX[role], role)
                                  for role, source in details.items() if role not in keep)
            except DesignCanceled:
                raise
            except Exception as error:
                if disk_full(error):
                    raise
                self.details['format_errors'].update(dict.fromkeys(readable.SUFFIX, 'the details could not be written'))
            self.lap('formats')
        # Placed together, once no step is left to cancel: a canceled design leaves no files.
        for source, target, fmt in placements:
            try:
                if fmt == 'obj':
                    written.extend(place_obj(staging, source, target))
                else:
                    written.append(staging.place(source, target))
            except Exception as error:
                if fmt is None or disk_full(error):
                    raise
                self.details['format_errors'][fmt] = str(error) or type(error).__name__
        if not with_archive:
            return written  # (the experimental copy with linked parts is an archive too)
        # Only now, after the design's own files are written: from here on the document in memory
        # is no longer the design as it is in the account.
        return written + self.linked_copy(document, opened, design, stem)

    def include_hidden(self, options):
        """Ask the STEP export to include hidden bodies and hidden components too, when this
        Fusion offers it (isIncludingInvisibleBodies and isIncludingInvisibleComponents, seen on
        the export options of real Fusion; not in the API reference). Only the export options
        change: nothing in the design (no body or component is shown or hidden).
        details['step_includes_hidden']: True when both were set, False when this Fusion offers
        neither (the STEP holds the visible bodies only, as before), None when only one could be
        set or setting failed (step_hidden_error says why). Never raises."""
        missing = [name for name in HIDDEN_OPTIONS if not has_option(options, name)]
        if len(missing) == len(HIDDEN_OPTIONS):
            self.details['step_includes_hidden'] = False
            return
        problem = None
        for name in HIDDEN_OPTIONS:
            if name in missing:
                continue
            try:
                setattr(options, name, True)
            except Exception as error:
                problem = '%s: %s' % (name, str(error) or type(error).__name__)
        if problem is None and missing:
            problem = 'this Fusion has no ' + join_list(missing)
        self.details['step_includes_hidden'] = None if problem else True
        if problem:
            self.details['step_hidden_error'] = problem

    def linked_copy(self, document, opened, design, stem):
        """Records how many linked components (occurrences with isReferencedComponent) the design
        has. Then, only while the testing switch is on (self.linked_copies, a recipe): remove
        every link in memory (break_links with that recipe, at most LINK_PASSES passes; for the
        compute recipes then settle) and write the now self-contained design as
        "<stem> (with linked parts, experimental).f3d". Returns [its path], or [] (with the reason
        in details['linked_copy'] when the switch is on). Off, nothing else is done: no link is
        removed and the document is left as it opened.

        Safety: only on a hidden document this add-in opened for this export (opened, never one
        the user has open, which would be left modified); nothing is saved (the document is
        closed with close(False) by export_design, whatever happens here; links_broken tells the
        exporter to check that the account is unchanged). A failure here never undoes the
        design's own files: only a full disk is raised."""
        try:
            found = referenced_occurrences(design)
        except Exception:
            self.details['linked_occurrences'] = None
            if self.linked_copies:
                self.details['linked_copy'] = dict(status='skipped', reason=LINKS_UNKNOWN)
            return []
        self.details['linked_occurrences'] = len(found)
        if not found:
            return []
        found = None
        recipe = self.linked_copies
        if not recipe:
            return []
        if not opened or visible(document):
            # The user's open document: removing its links would leave it modified in front of them.
            self.details['linked_copy'] = dict(status='skipped', reason=OPEN_IN_FUSION, retry=True)
            return []
        copy = self.details['linked_copy'] = dict(status='skipped', reason=None, recipe=recipe)
        self.details['links_broken'] = True  # from the first breakLink on: the exporter checks the account
        identity = document_id(document)
        if identity is not None:
            self.broken.add(identity)
        began = self.clock()
        problem, passes, broken = break_links(design, recipe)
        if not problem and recipe in (RECIPE_COMPUTE, RECIPE_BOTH):
            copy['computed'] = settle(design)
        seconds = self.clock() - began
        copy.update(passes=passes, broken=broken, seconds=round(seconds, 1))
        if seconds > LINK_SLOW_SECONDS:
            copy['slow'] = True
        if problem:
            copy['reason'] = problem
            return []
        target = str(stem) + LINKED_SUFFIX
        staging = self.stage()
        staged = staging.path('.f3d')
        try:
            manager = design.exportManager
            if not call('export', manager.execute, manager.createFusionArchiveExportOptions(fusion_path(staged))):
                copy['reason'] = 'Fusion did not write the copy with linked parts (its export returned false)'
                return []
            try:
                staged = staging.ready(staged)
            except OSError as error:
                if disk_full(error):
                    raise
                copy['reason'] = 'Fusion reported the copy with linked parts written but wrote no file'
                return []
            staging.place(staged, target)
        except Exception as error:
            if disk_full(error):
                raise
            copy['reason'] = 'Fusion could not write the copy with linked parts: %s' % (str(error) or type(error).__name__)
            return []
        finally:
            if copy['reason'] is not None:
                try:
                    os.unlink(long_path(staged))
                except OSError:
                    pass
        copy.update(status='saved', reason=None)
        return [target]


# STEP export options that include hidden bodies and components (see FusionAdapter.include_hidden).
HIDDEN_OPTIONS = ('isIncludingInvisibleBodies', 'isIncludingInvisibleComponents')


def has_option(options, name):
    """Whether an export options object has the property name (reading it may raise)."""
    try:
        return hasattr(options, name)
    except Exception:
        # A getter can fail even though its setter works. Still try the setter.
        return True


def referenced_occurrences(design):
    """Every occurrence in the design, nested ones included (rootComponent.allOccurrences), that is
    a linked component (isReferencedComponent). On real Fusion the links of an assembly can all
    sit below local sub-components, so the top-level occurrences alone are not enough."""
    return [occurrence for occurrence in collection(design.rootComponent.allOccurrences)
            if getattr(occurrence, 'isReferencedComponent', False)]


def outermost(occurrences):
    """The linked occurrences with no linked occurrence above them (their assemblyContext
    chain): removing an outer link can change what is inside it, so the inner ones are left for
    the next pass, read afresh."""
    chosen = []
    for occurrence in occurrences:
        if not valid(occurrence):
            continue
        parent, inner = getattr(occurrence, 'assemblyContext', None), False
        while parent is not None:
            if getattr(parent, 'isReferencedComponent', False):
                inner = True
                break
            parent = getattr(parent, 'assemblyContext', None)
        if not inner:
            chosen.append(occurrence)
    return chosen


def depth(occurrence):
    """How many occurrences an occurrence sits in (its assemblyContext chain)."""
    count, parent = 0, getattr(occurrence, 'assemblyContext', None)
    while parent is not None:
        count += 1
        parent = getattr(parent, 'assemblyContext', None)
    return count


def innermost(occurrences):
    """The valid linked occurrences, deepest first (in listed order within one depth)."""
    return sorted((occurrence for occurrence in occurrences if valid(occurrence)), key=depth, reverse=True)


def break_links(design, recipe=RECIPE_BOTH, passes=None):
    """Remove every link of an open design in memory: (problem or None, passes made, links
    removed). Pass after pass until no linked occurrence is left, at most LINK_PASSES; a breakLink
    that raises or returns False ends it with the reason. Never raises. Nothing is saved: only
    the document in memory changes.

    recipe (core.LINK_RECIPES): RECIPE_INNERMOST and RECIPE_BOTH break the deepest linked
    occurrence first, with adsk.doEvents after each breakLink (an occurrence no longer valid by
    then waits for the next pass, read afresh); RECIPE_COMPUTE breaks the outermost ones
    (outermost) with adsk.doEvents after each pass. settle() is the caller's."""
    passes = LINK_PASSES if passes is None else passes
    inner_first = recipe in (RECIPE_INNERMOST, RECIPE_BOTH)
    removed = 0
    for number in range(1, passes + 1):
        try:
            found = referenced_occurrences(design)
            left = innermost(found) if inner_first else outermost(found)
            found = None
        except Exception as error:
            return 'Fusion could not list the linked components: %s' % (str(error) or type(error).__name__), \
                number - 1, removed
        if not left:
            return None, number - 1, removed
        for occurrence in left:
            if inner_first and not valid(occurrence):
                continue
            try:
                result = occurrence.breakLink()
            except Exception as error:
                return 'Fusion could not remove a link: %s' % (str(error) or type(error).__name__), number, removed
            if result is False:
                return 'Fusion did not remove a link (breakLink returned false)', number, removed
            removed += 1
            if inner_first:
                adsk.doEvents()
        left = None
        if not inner_first:
            adsk.doEvents()
    try:
        remaining = len(referenced_occurrences(design))
    except Exception as error:
        return 'Fusion could not list the linked components: %s' % (str(error) or type(error).__name__), \
            passes, removed
    if remaining:
        return '%d links were still there after %d passes' % (remaining, passes), passes, removed
    return None, passes, removed


def settle(design):
    """After the links are removed (compute recipes): design.computeAll(), when this Fusion has
    it and it works, then SETTLE_EVENTS adsk.doEvents. Returns True when computeAll ran, else the
    reason it did not. Never raises."""
    computed = True
    if not hasattr(design, 'computeAll'):
        computed = 'this Fusion has no design.computeAll'
    else:
        try:
            design.computeAll()
        except Exception as error:
            computed = 'design.computeAll failed: %s' % (str(error) or type(error).__name__)
    for _ in range(SETTLE_EVENTS):
        adsk.doEvents()
    return computed


def shown_solids(component):
    """Solid bodies of a component that are switched on (what a STEP holds when hidden bodies
    cannot be included)."""
    if not getattr(component, 'isBodiesFolderLightBulbOn', True):
        return 0
    return sum(1 for body in collection(component.bRepBodies) if body.isSolid and body.isLightBulbOn)


def occurrence_shown(occurrence):
    """Whether an occurrence is shown: visible itself, and every occurrence above it (its
    assemblyContext chain) has its light bulb on. Fusion's isVisible may already include the
    parents; checking them too costs little and is right either way."""
    if not occurrence.isVisible:
        return False
    parent = getattr(occurrence, 'assemblyContext', None)
    while parent is not None:
        if not getattr(parent, 'isLightBulbOn', True) or not getattr(parent, 'isVisible', True):
            return False
        parent = getattr(parent, 'assemblyContext', None)
    return True


def visible_counts(root):
    """What a STEP export can be expected to hold: visible_solid_bodies counts each shown
    occurrence of a component once (two instances of a part are two solids), plus the root's own
    bodies; visible_solid_bodies_distinct counts each shown component once (a STEP writer may
    write a part used several times only once)."""
    per_occurrence = shown_solids(root)
    components = {}
    for occurrence in collection(root.allOccurrences):
        if occurrence_shown(occurrence):
            component = occurrence.component
            solids = shown_solids(component)
            per_occurrence += solids
            components[getattr(component, 'id', id(component))] = solids
    return dict(visible_solid_bodies=per_occurrence,
                visible_solid_bodies_distinct=shown_solids(root) + sum(components.values()))


def read_products(document):
    """document.products. Reading it right after opening can fail ("InternalValidationError")
    while the document loads: tried PRODUCT_TRIES times, then the error."""
    for attempt in range(PRODUCT_TRIES):
        try:
            return document.products
        except Exception:
            if attempt == PRODUCT_TRIES - 1:
                raise
            adsk.doEvents()
            time.sleep(0.5)


def reason(extension, detail):
    """Why another file was not saved: for Fusion's own types, that the API cannot export them."""
    if extension in FUSION_NATIVE:
        return '%s (%s)' % (native_reason(extension).rstrip('.'), detail[0].lower() + detail[1:])
    return detail


def thumbnail_future(data_file):
    """DataFile.thumbnail (a DataObjectFuture: Fusion fetches the picture in the background),
    or None. Never raises."""
    try:
        return data_file.thumbnail
    except Exception:
        return None


def save_thumbnail(future, path, staging):
    """Write the thumbnail to path if it has arrived; the path, or None. Never waits and never
    raises except on a full disk: other thumbnail failures remain optional."""
    staged = None
    try:
        if future is None:
            return None
        finished = getattr(getattr(adsk.core, 'FutureStates', None), 'FinishedFutureState', None)
        if finished is not None and getattr(future, 'state', finished) != finished:
            return None  # still being fetched (or failed): skip, do not wait
        picture = future.dataObject
        if picture is None:
            return None
        staged = staging.path('.png')  # Fusion writes to a short path; the file then moves
        saved = False
        if hasattr(picture, 'saveToFile'):
            saved = picture.saveToFile(fusion_path(staged))
        elif hasattr(picture, 'getAsBase64String'):
            import base64
            with open(long_path(staged), 'wb') as stream:
                stream.write(base64.b64decode(picture.getAsBase64String()))
            saved = True
        if saved:
            return staging.place(staged, path)
    except Exception as error:
        if disk_full(error):
            raise
    # Only the staged file can be half-written; whatever is at path (an earlier thumbnail, or a
    # file the user put there) is never removed.
    try:
        if staged is not None and os.path.isfile(long_path(staged)):
            os.unlink(long_path(staged))
    except OSError:
        pass
    return None


def visible(document):
    """Whether a document is shown in Fusion (so the user may be working in it). Unknown counts
    as shown: such a document is never closed."""
    try:
        return bool(getattr(document, 'isVisible', True))
    except Exception:
        return True


def valid(document):
    """Whether a document object is still open in Fusion (isValid; missing counts as open, one that
    cannot be read as gone)."""
    try:
        return getattr(document, 'isValid', True) is not False
    except Exception:
        return False


def same_version(document, data_file):
    try:
        return int(document.dataFile.versionNumber) == int(data_file.versionNumber)
    except Exception:
        return False


SETTLE_DOCUMENTS = 3  # adsk.doEvents calls before the open documents are compared


def settle_documents():
    """Let Fusion finish what it does after a document opens or closes (it can open a linked
    design a moment later), so that a comparison of the open documents sees it. Never raises."""
    for _ in range(SETTLE_DOCUMENTS):
        try:
            adsk.doEvents()
        except Exception:
            return


class OpenDocuments:
    """The documents open at one moment, for telling later whether a document was among them.
    Kept: each one's key (document_key: cloud id and version, or a local document's name), the
    cloud ids, and the shown documents themselves. holds(document) is True when its key was
    there, when it is shown and its cloud id was there (the user's own document, saved
    meanwhile as a new version), or when it is the same object (is, or ==) as a shown one.
    A document that cannot be read always counts as held: it is never closed. Hidden documents
    are not kept as objects: nothing here keeps a document the add-in opens alive."""
    def __init__(self, documents):
        self.keys, self.ids, self.shown, self.count = set(), set(), [], 0
        self.unknown = documents is None  # the documents could not be listed: every one is held
        for document in documents or ():
            self.count += 1
            key = document_key(document)
            if key is not None:
                self.keys.add(key)
                if key[0] == 'cloud':
                    self.ids.add(key[1])
            if visible(document):
                self.shown.append(document)

    def holds(self, document):
        if self.unknown:
            return True
        key = document_key(document)
        if key is None or key in self.keys:
            return True
        if key[0] == 'cloud' and key[1] in self.ids and visible(document):
            return True
        return any(same_document(document, shown) for shown in self.shown)


def same_document(one, other):
    """Whether two document objects are the same document (is, or == where Fusion's objects
    compare their documents). Never raises."""
    if one is other:
        return True
    try:
        return bool(one == other)
    except Exception:
        return False


def document_key(document):
    """('cloud', id, version) of an open document with a cloud file, ('local', name) of one
    without (new, unsaved: Fusion names it "Untitled", "Untitled(1)"...), or None when it cannot
    be read (such a document is never closed)."""
    try:
        data_file = document.dataFile
        if data_file is not None:
            return ('cloud', str(data_file.id), int(data_file.versionNumber))
        name = getattr(document, 'name', None)
        return None if name is None else ('local', str(name))
    except Exception:
        return None


def is_cloud(document):
    return document_id(document) is not None


def modified(document):
    """Whether a document has unsaved changes (unknown counts as modified)."""
    try:
        return bool(document.isModified)
    except Exception:
        return True


def never_saved(document):
    """Whether a document has never been saved (no cloud file; isSaved False where readable)."""
    try:
        if document.dataFile is not None:
            return False
        return getattr(document, 'isSaved', False) is False
    except Exception:
        return False


EMPTY_PARTS = ('bRepBodies', 'allOccurrences', 'sketches', 'meshBodies', 'constructionPlanes')


def empty_design(document):
    """Whether a document holds an empty design: no bodies, components, sketches, meshes, or
    construction planes in its root component. Unknown counts as not empty. Never raises."""
    try:
        design = adsk.fusion.Design.cast(document.products.itemByProductType('DesignProductType'))
        if not design:
            return False
        root = design.rootComponent
        for name in EMPTY_PARTS:
            items = getattr(root, name, None)
            if items is not None and items.count:
                return False
        return True
    except Exception:
        return False


def document_id(document):
    """The cloud file id of an open document, or None (unsaved, or not readable)."""
    try:
        data_file = document.dataFile
        return None if data_file is None else str(data_file.id)
    except Exception:
        return None

# The optional design formats: name -> (the export manager's create<Factory>ExportOptions, suffix).
EXTRA_FORMATS = {'iges': ('IGES', '.igs'), 'sat': ('SAT', '.sat'), 'smt': ('SMT', '.smt'),
                 'stl': ('STL', '.stl'), '3mf': ('C3MF', '.3mf'), 'obj': ('OBJ', '.obj'),
                 'usd': ('USD', '.usdz')}
# Fusion's words when the signed-in license does not include an export (seen for IGES and SAT on
# Fusion Personal: "... as the user is restricted.").
LICENSE_REFUSED = "Your Fusion license doesn't include %s export."
# Fusion's export returned false, or reported success without writing the file (seen for USD).
WROTE_NOTHING = 'Fusion wrote no %s file'


def format_label(fmt):
    return fmt.upper()


def license_refused(text):
    return 'user is restricted' in str(text).lower()


def place_obj(staging, staged, stem):
    """Place an OBJ and the material file Fusion writes beside it (<name>.mtl, named in the OBJ's
    "mtllib" line): as <stem>.obj and <stem>.mtl, the OBJ's line pointing at the new name.

    stem is the final stem (already shortened and collision-suffixed by names.py), so its last
    part is the name written into "mtllib": the whole rest of the line including spaces and non-ASCII
    kept as they are (readers take everything after "mtllib " as the file name). A tab after
    "mtllib" and a line ending of either kind are handled. The material file goes first, so an
    OBJ is never left pointing at a file that was not placed."""
    staged_mtl = os.path.splitext(staged)[0] + '.mtl'
    if not os.path.isfile(long_path(staged_mtl)):
        return [staging.place(staged, stem + '.obj')]
    mtl_name = os.path.basename(stem) + '.mtl'
    with open(long_path(staged), 'rb') as stream:
        data = stream.read()
    old = os.path.basename(staged_mtl).encode('utf-8').lower()
    lines = data.split(b'\n')
    libraries = [index for index, line in enumerate(lines) if re.match(rb'\s*mtllib\s', line)]
    named = [index for index in libraries if lines[index].strip()[6:].strip().lower() == old]
    # Fusion names the file it just wrote; if the line names another, a lone line is still ours.
    for index in named or (libraries if len(libraries) == 1 else []):
        lines[index] = b'mtllib ' + mtl_name.encode('utf-8') + (b'\r' if lines[index].endswith(b'\r') else b'')
    with open(long_path(staged), 'wb') as stream:
        stream.write(b'\n'.join(lines))
    material = staging.place(staged_mtl, stem + '.mtl')
    return [staging.place(staged, stem + '.obj'), material]


def drawing_product(document):
    """The Drawing product of an opened drawing document, or None. Never reads productType (it
    raises "InternalValidationError" on a Drawing on real Fusion): each product is tried with
    adsk.drawing.Drawing.cast, then its class name, then whether it has a PDF export, each
    guarded. Reading products right after opening can fail once while the drawing loads: tried
    again."""
    try:
        products = list(collection(read_products(document)))
    except Exception:
        return None
    try:
        cast = importlib.import_module('adsk.drawing').Drawing.cast
    except Exception:
        cast = None
    for product in products:
        try:
            drawing = cast(product) if cast else None
        except Exception:
            drawing = None
        if drawing:
            return drawing
        try:
            if type(product).__name__ == 'Drawing':
                return product
            manager = getattr(product, 'exportManager', None)
            if manager is not None and hasattr(manager, 'createPDFExportOptions'):
                return product
        except Exception:
            continue
    return None


def electronics_product(document, electron, kind):
    """The Board, Schematic, or Library (kind) of an opened electronics document, or None while it
    has none yet. Each product is cast with adsk.electron.<kind>.cast, guarded: reading the
    products right after opening can fail once while the file loads. A missing class on this Fusion
    raises NotSaved."""
    cast = getattr(getattr(electron, kind, None), 'cast', None)
    if cast is None:
        raise NotSaved("This Fusion's electronics API has no %s." % kind)
    try:
        products = list(collection(read_products(document)))
    except Exception:
        return None
    for product in products:
        try:
            found = cast(product)
        except Exception:
            found = None
        if found:
            return found
    return None


def error_text(error):
    return str(error).strip() or type(error).__name__


def write_electronics(product, fmt, path):
    """Ask Fusion for one export of a Board, Schematic, or Library at path (a failed answer raises).
    The 3D PCB (step) comes from the board's own 3D design."""
    path = fusion_path(path)
    if fmt == 'step':
        design = product.get3dPcbDesign()
        if not design:
            raise NotSaved('Fusion made no 3D model of the board')
        manager = design.exportManager
        options = manager.createSTEPExportOptions(path)
    else:
        manager = product.exportManager
        create = {'brd': 'createEagleBrdExportOptions', 'sch': 'createEagleSchExportOptions',
                  'lbr': 'createEagleLbrExportOptions', 'pdf': 'createPdfExportOptions'}[fmt]
        options = getattr(manager, create)(path)
        if fmt == 'pdf':
            try:
                options.allSheets = True
            except Exception:
                pass  # a board has one sheet; the option is not offered everywhere
    if call('export', manager.execute, options) is False:
        raise NotSaved('Fusion did not export it')


def wait_for_electronics(path, fmt):
    """Wait (letting Fusion work) for the file of an export that returned, up to
    ELECTRONICS_WRITE_WAIT seconds, until it is there, has stopped growing and checks out
    (checks.electronics_facts). None when it is whole, else the plain problem."""
    looks = max(int(ELECTRONICS_WRITE_WAIT / POLL_SECONDS), 1)
    size, steady = -1, 0
    for _ in range(looks):
        try:
            now_size = os.path.getsize(long_path(path))
        except OSError:
            now_size = -1
        steady = steady + 1 if now_size == size and now_size > 0 else 0
        size = now_size
        if steady >= STABLE_POLLS - 1 and not checks.electronics_facts(path, fmt):
            return None
        adsk.doEvents()
        time.sleep(POLL_SECONDS)
    if size <= 0:
        return 'Fusion wrote no file'
    return (checks.electronics_facts(path, fmt) or [None])[0]


def pdf_complete(path):
    """Whether a file looks like a whole PDF: "%PDF-" at the start and "%%EOF" near the end."""
    try:
        with open(long_path(path), 'rb') as stream:
            head = stream.read(5)
            stream.seek(0, os.SEEK_END)
            stream.seek(max(stream.tell() - 1024, 0))
            tail = stream.read()
    except OSError:
        return False
    return head == b'%PDF-' and b'%%EOF' in tail


def wait_for_pdf(path, seconds):
    """Wait (letting Fusion work) for a PDF Fusion writes after its export returned: 'ok' once
    the file is a whole PDF whose size held for STABLE_POLLS looks; at the deadline, 'missing'
    (no file) or 'incomplete'. Counted in looks, not clock time."""
    looks = max(int(seconds / POLL_SECONDS), 1)
    size, steady = -1, 0
    for _ in range(looks):
        try:
            now_size = os.path.getsize(long_path(path))
        except OSError:
            now_size = -1
        steady = steady + 1 if now_size == size and now_size > 0 else 0
        size = now_size
        if steady >= STABLE_POLLS - 1 and drawing_complete(path):
            return 'ok'
        adsk.doEvents()
        time.sleep(POLL_SECONDS)
    if size <= 0:
        return 'missing'
    return 'ok' if drawing_complete(path) else 'incomplete'



def drawing_complete(path):
    if str(path).lower().endswith('.pdf'):
        return pdf_complete(path)
    try:
        data = Path(long_path(path)).read_bytes()
    except OSError:
        return False
    if str(path).lower().endswith('.dxf'):
        return data.rstrip().endswith(b'EOF')
    return len(data) > 6 and data.startswith(b'AC10')
