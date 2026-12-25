"""The button's export: progress dialog, report, summary. Lives in the package (not the
entry file) so a reinstall takes effect at the next dialog without restarting the add-in."""

import time

import adsk
import adsk.core

from . import errors, report, resume
from .core import VERSION, Exporter, cloud_versions_choice, older_versions_choice
from .fusion import FusionAdapter
from .words import plural, live_step, slow_progress, uploads_waiting


def open_exporter(output, adapter):
    """The Exporter for output, or a UserError saying why that folder cannot be used."""
    try:
        return Exporter(output, adapter)
    except Exception as error:
        known = errors.output_folder(error, output)
        if known is None:
            raise
        raise known from error


def has_hubs(app):
    try:
        return app.data.dataHubs.count > 0
    except Exception:
        return False


STEPS = 1000  # bar resolution within one project


class DialogProgress:
    """Limit redraws without limiting Fusion's event handling."""

    def __init__(self, dialog, clock=time.monotonic):
        self.dialog = dialog
        self.clock = clock
        self.last_time = None
        self.last_item = None
        self.state = None

    def update(self, state, force=False):
        self.state = state
        item = (state.get('phase'), state.get('project'), tuple(state.get('path') or []),
                state.get('id'), state.get('design'), state.get('name'), state.get('kind'), state.get('step'))
        try:
            now = self.clock()
            if force or self.last_time is None or item != self.last_item or now - self.last_time >= 0.25:
                self.dialog.maximumValue, self.dialog.progressValue = bar(state)
                self.dialog.message = describe(dict(state, design_elapsed=max(0, now - state.get('design_started', now)),
                                                    step_elapsed=max(0, now - state['step_started']))
                                               if state.get('step_started') is not None else state)
                self.last_time, self.last_item = now, item
        finally:
            adsk.doEvents()

    def finish(self):
        if self.state is not None:
            self.update(self.state, force=True)

    def cancelled(self):
        if self.state is not None:
            self.update(self.state)
        else:
            adsk.doEvents()
        return self.dialog.wasCancelled


def duration(seconds):
    seconds = int(seconds or 0)
    if seconds < 60:
        return '%d s' % seconds
    if seconds < 3600:
        return '%d min' % (seconds // 60)
    return '%d h %02d min' % (seconds // 3600, seconds % 3600 // 60)


def describe(state):
    if state.get('kind') == 'drawing':
        return 'Opening the drawing: this can take minutes.'
    if state.get('kind') == 'electronics':
        return 'Opening the electronics file: this can take a minute.'
    """Progress text: where it is, what it is doing, and time, rate, and failures so far."""
    if state['phase'] == 'tool_libraries':  # at the start of the run, before any design
        where = ' / '.join([state.get('location') or ''] + list(state['path']))
        return ('Tool library %d: %s\n%s' % (state['design'], state['name'], where)).replace('%', '%%')
    if state['phase'] == 'f3z':  # at the end of the run: the .f3z beside each assembly (f3z.py)
        return ('Building .f3z %d of %d: %s\n%s' % (state['design'], state.get('designs') or 0, state['name'] or '',
                                                     ' / '.join(state['path']))).replace('%', '%%')
    where = ' / '.join([state['project_name'] or ''] + list(state['path']))
    head = 'Project %d of %d' % (state['project'], state['projects'])
    if state['phase'] == 'listing':
        text = '%s, listing: %s\n%s so far' % (head, where, plural(state['design'], 'item'))
        if state.get('uploading'):
            text += '\n' + uploads_waiting(state['uploading'])
        if state.get('listing_first'):
            text += '\nThe export starts once everything is listed.'
    elif state.get('kind') == VERSION:  # after every current version: how far through those designs
        text = 'Earlier versions, design %d of %d: %s\n%s' % (
            state['design'], state.get('designs') or 0, state['name'], where)
    elif state.get('newest_first'):
        design = state.get('kind') != 'file'
        text = '%s %d of %d: %s\n%s' % ('Newest first, design' if design else 'File', state['design'],
                                        state['designs_listed' if design else 'items_listed'], state['name'], where)
    else:
        what = 'file' if state.get('kind') == 'file' else 'design'
        text = '%s, %s %d: %s\n%s' % (head, what, state['design'], state['name'], where)

    step = live_step(state.get('step'), state.get('step_elapsed', 0))
    if step:
        text += '\n' + step
        text += '\n' + (slow_progress(state) or
                         'Large designs can take minutes. If Fusion shows Not Responding, it is still working.')
    facts = [duration(state.get('elapsed'))]
    if state.get('seconds_per_design') is not None:
        facts.append('%.1f s/design' % state['seconds_per_design'])
    if state.get('time_left'):
        facts.append(state['time_left'])
    facts.append('%d failed' % (state.get('counts') or {}).get('failed', 0))
    text += '\n' + ' · '.join(facts)
    return text.replace('%', '%%')  # % starts a placeholder in Fusion's progress text


def bar(state):
    """(maximum, value) of the progress bar. Each project is one slice; within it the bar
    moves through the current folder when its file count is known, so a single-project
    export moves too."""
    if state['phase'] == 'f3z' or state.get('kind') == VERSION:
        return max(state.get('designs') or 1, 1), max(state['design'] - 1, 0)
    if state.get('newest_first'):  # projects take turns: the place among all listed items instead
        return max(state['items_listed'], 1), max(state['design'] - 1, 0)
    projects = max(state['projects'], 1)
    done = 0.0
    files = state.get('folder_files')
    if state['phase'] in ('design', 'step') and files:
        done = min(max(state.get('folder_item', 1) - 1, 0) / float(files), 1.0)
    value = max(state['project'] - 1, 0) * STEPS + int(done * STEPS)
    return projects * STEPS, min(value, projects * STEPS)


def ask(ui, text, buttons, icon):
    """messageBox with buttons (a MessageBoxButtonTypes member: OKCancel, YesNo, YesNoCancel) and,
    where this Fusion offers it, an icon. Only results that exist (DialogOK, DialogCancel,
    DialogYes, DialogNo) are relied on."""
    core = adsk.core
    shown = getattr(getattr(core, 'MessageBoxIconTypes', None), icon, None)
    kind = getattr(core.MessageBoxButtonTypes, buttons)
    if shown is None:
        return ui.messageBox(text, 'Fusion Bulk Export', kind)
    return ui.messageBox(text, 'Fusion Bulk Export', kind, shown)


def trouble_text(reason, last_error):
    return ('The export has paused: %s\nLast error: %s\n\nEverything exported so far is kept. Try again now?'
            % (reason, last_error or 'none'))


def ask_trouble(ui, reason, last_error):
    """The run cannot go on (disk full, folder gone, designs failing in a row): try again or stop.
    Asked during the export, so only a message box will do. OK / Cancel under a question, not
    Retry / Cancel: Fusion's DialogResults has no Retry result to compare with."""
    answer = ask(ui, trouble_text(reason, last_error), 'OKCancelButtonType', 'WarningIconType')
    return 'retry' if answer == adsk.core.DialogResults.DialogOK else 'stop'


def show_results(ui, data):
    """Without a results dialog (a caller that passes none): the summary in a message box."""
    from . import results
    results.fallback(ui, data)


def export(app, selection, output, show=None, other_files=True, drawings=None, linked_copies=None, step=None,
           older_versions=None, tool_libraries=None, f3z_bundles=None, retry_drawings=False, design_formats=None, details=None,
           electronics=None, retry_electronics=False, recent_first=False, cloud_versions=None, resumable=False,
           resumed=None, hooks=None):
    """Export into output with progress, then write the report and hand the summary to show
    (report.summary() data plus its plain "text"; the add-in shows it in the results dialog).
    other_files: also save the files that are not designs (the dialog's checkbox). step: also
    save each design's STEP (the dialog's STEP box); None takes the remembered choice (an entry
    file loaded before an update does not pass it). older_versions: what happens to the files of
    each design's older versions once its newest is saved, "move" (the default), "keep" or "delete"
    (the dialog's choice); None takes the remembered choice, as for step. tool_libraries: also save
    the CAM tool libraries first (the dialog's box); None takes the remembered choice (on unless
    switched off), as for step. f3z_bundles: at the end, build an .f3z beside each assembly's .f3d
    (the dialog's "Also build .f3z for assemblies", f3z.py); None takes the remembered choice (off
    unless switched on). drawings (off by default) enables DXF, DWG, and PDF drawing export.
    electronics (off by default) enables the export of boards, schematics, and libraries.
    recent_first (off by default) lists everything first, then exports the designs changed most recently first.
    cloud_versions: also export earlier versions of each design from the account, after everything
    else: how many of the newest before the current one, or "all" (the dialog's "Earlier versions
    in your account"); None takes the remembered choice (off unless switched on), as for step.
    resumable: note what was asked for while the export runs, so that a Fusion that starts after a
    crash carries it on (resume.py); resumed: the note of the export this one carries on.
    hooks: its progress(state) also gets every report of the exporter (jobs.RunHooks, for the agent
    file; it never raises); None reports nowhere else.
    linked_copies is ignored: the copies with linked parts are
    a testing-only experiment switched on in Fusion's environment (core.LINKED_COPIES_ENV), never
    from the dialog (both are still accepted from an entry file loaded before an update, until
    Fusion restarts the add-in)."""
    ui = app.userInterface
    if details is None or design_formats is None or step is None or older_versions is None or tool_libraries is None or f3z_bundles is None or cloud_versions is None:
        from . import settings
        remembered = settings.load()
        if details is None:
            details = remembered.get('details') is True
        if design_formats is None:
            design_formats = remembered.get('design_formats', [])
        if step is None:
            step = remembered.get('step') is not False
        if tool_libraries is None:
            tool_libraries = remembered.get('tool_libraries') is not False
        if f3z_bundles is None:
            f3z_bundles = remembered.get('f3z_bundles') is True
        if older_versions is None:
            older_versions = remembered.get('older_versions')
        if cloud_versions is None:
            cloud_versions = remembered.get('cloud_versions')
    cloud_versions = cloud_versions_choice(cloud_versions)
    older_versions = older_versions_choice(older_versions)
    if not has_hubs(app):
        raise errors.no_hubs()
    exporter = open_exporter(output, FusionAdapter(app))
    progress = ui.createProgressDialog()
    progress.isCancelButtonShown = True
    progress.show('Fusion Bulk Export', 'Starting…', 0, 1, 0)
    updates = DialogProgress(progress)
    note = None
    if resumable:
        options = dict(other_files=bool(other_files), step=bool(step), drawings=drawings is True,
                       details=bool(details), electronics=electronics is True, design_formats=list(design_formats or []),
                       older_versions=older_versions, tool_libraries=bool(tool_libraries),
                       f3z_bundles=bool(f3z_bundles), recent_first=recent_first is True,
                       cloud_versions=cloud_versions)
        note = resume.Running(exporter.root, selection.projects, options, previous=resumed, log=exporter.log,
                              account=resume.account_mark(app))
        exporter.on_locked = lambda: note.start(exporter.run_info['started'])

    def cancelled():
        stop = updates.cancelled()
        if stop and note is not None:
            note.forget()  # at once: Fusion may close before the run has ended
        return stop

    def show_progress(state):
        if note is not None:
            note.total(state.get('designs_listed') or exporter.designs_expected)
        if hooks is not None:
            hooks.progress(state)
        updates.update(state)

    try:
        def trouble(reason, last_error):
            progress.hide()
            answer = ask_trouble(ui, reason, last_error)
            if answer == 'retry':
                progress.show('Fusion Bulk Export', 'Carrying on…', 0, 1, 0)
            elif note is not None:
                note.forget()
            return answer

        exporter.retry_drawings = retry_drawings
        exporter.drawings = drawings is True
        exporter.retry_electronics = retry_electronics
        exporter.electronics = electronics is True
        exporter.recent_first = recent_first is True
        try:
            counts = exporter.run(app.data, cancelled, show_progress, selection=selection, on_trouble=trouble,
                                  other_files=other_files, step=step, details=details, design_formats=design_formats or [], older_versions=older_versions,
                                  tool_libraries=bool(tool_libraries), f3z_bundles=bool(f3z_bundles),
                                  cloud_versions=cloud_versions)
        except Exception as error:
            if note is not None:
                note.forget()  # the person sees the error; only a crash or a closed Fusion goes on by itself
            known = errors.friendly(error)
            if known is None:
                raise
            raise known from error
        # A stop nobody chose (Fusion's memory, say) keeps the note: the next start carries on.
        if note is not None and (exporter.run_info.get('cancelled')
                                 or exporter.run_info.get('stopped_code') in (None, 'account_changed')):
            note.forget()
    finally:
        try:
            updates.finish()
        finally:
            progress.hide()
    try:
        page = report.write(exporter, counts)[0]
    except OSError as error:
        exporter.log('could not write the report: ' + str(error))
        page = None
    # The folder as the export used it (absolute, never resolved), so "Folder:", "Report:" and
    # Open folder name the same path however the remembered folder was written.
    data = report.summary(counts, exporter.run_info, exporter.manifest, exporter.root, page)
    data['text'] = report.text_of(data)
    (show or (lambda summary: show_results(ui, summary)))(data)
    return counts
