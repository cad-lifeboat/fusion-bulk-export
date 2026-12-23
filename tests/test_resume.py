"""Carrying on by itself after Fusion crashed or was closed (resume.py and the add-in's window)."""
import json
import os
from pathlib import Path
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import LinkedTemporaryDirectory
from tests.test_ui import Event, UIBase

from fusion_bulk_export import jobs, resume

GONE = 2 ** 22 + 12345  # no process has this id


class Notes(unittest.TestCase):
    """The notes and check() on plain files."""
    def setUp(self):
        temp, home = LinkedTemporaryDirectory(prefix='out-'), LinkedTemporaryDirectory(prefix='data-')
        self.addCleanup(temp.cleanup)
        self.addCleanup(home.cleanup)
        self.output = Path(temp.name)
        self.data = Path(home.name) / resume.DATA
        self.manifest(0)

    def manifest(self, saved, started=('2026-01-01T10:00:00+00:00',)):
        entries = [dict(key='k%d' % n, version=1, status='done', kind='design', files=[{}]) for n in range(saved)]
        (self.output / 'manifest.json').write_text(json.dumps(dict(
            entries=entries, runs=[dict(started=when) for when in started])), encoding='utf-8')

    def crashed(self, **options):
        note = resume.Running(self.output, None, options, path=self.data, pid=GONE)
        note.start('2026-01-01T10:00:00+00:00')
        return note

    def check(self):
        return resume.check(self.data)

    def test_crash_finds_the_export_with_what_was_asked_for(self):
        self.crashed(step=False).total(900)
        self.manifest(412)
        found = self.check()
        self.assertEqual((found['saved'], found['total'], found['auto']), (412, 900, True))
        self.assertEqual(found['note']['options'], dict(step=False))
        self.assertEqual(resume.message(found), ('The last export did not finish: 412 of 900 designs saved.',
                                                 'It goes on in 60 seconds.'))

    def test_the_same_running_fusion_is_left_alone(self):
        note = resume.Running(self.output, None, {}, path=self.data)
        note.start('2026-01-01T10:00:00+00:00')
        self.assertIsNone(self.check())

    def test_finished_or_stopped_leaves_nothing(self):
        note = self.crashed()
        note.forget()
        note.start('2026-01-01T11:00:00+00:00')  # nothing is written again after a stop
        self.assertFalse(self.data.exists())
        self.assertFalse((self.output / resume.NOTE).exists())
        self.assertIsNone(self.check())

    def test_folder_gone_or_emptied(self):
        self.crashed()
        away = self.output.with_name('away')
        os.rename(str(self.output), str(away))
        self.assertIsNone(self.check())
        self.output.mkdir()  # an empty folder in its place
        self.assertIsNone(self.check())
        self.output.rmdir()
        os.rename(str(away), str(self.output))
        self.assertIsNotNone(self.check())

    def test_a_later_export_into_the_folder_counts_instead(self):
        self.crashed()
        self.manifest(1, started=('2026-01-01T10:00:00+00:00', '2026-01-02T10:00:00+00:00'))
        self.assertIsNone(self.check())
        self.assertFalse(self.data.exists())

    def test_another_export_holding_the_folder(self):
        self.crashed()
        (self.output / 'export.lock').write_text(json.dumps(dict(pid=1, host='elsewhere', started=9e12)))
        self.assertIsNone(self.check())

    def test_three_useless_starts(self):
        self.crashed()
        for _ in range(resume.USELESS_STARTS):
            found = self.check()
            self.assertTrue(found['auto'])
            self.assertTrue(resume.going(found, self.data))
        found = self.check()
        self.assertFalse(found['auto'])
        self.assertIn('nothing new was saved in the last 3 starts', resume.message(found)[1])
        self.assertIn('data-seconds="0"', resume.page(found))
        self.assertFalse(self.check()['auto'])  # "Not now": nothing is counted again
        resume.going(found, self.data)
        self.manifest(1)
        self.assertTrue(self.check()['auto'])

    def test_a_start_that_saved_something_starts_the_count_again(self):
        self.crashed()
        for saved in range(1, 6):
            found = self.check()
            resume.going(found, self.data)
            self.manifest(saved)
            self.assertTrue(found['auto'])

    def test_damaged_notes(self):
        self.crashed()
        good = self.data.read_text()
        for bad in (b'', b'{', b'[]', b'\xff\xfe', good.replace('"options": {}', '"options": {"x": 1}').encode(),
                    good.replace('"projects": null', '"projects": 7').encode()):
            self.data.write_bytes(bad)
            self.assertIsNone(self.check(), bad)
        self.data.write_text(good)
        (self.output / resume.NOTE).write_text('{')
        self.assertIsNone(self.check())

    def test_damaged_manifest(self):
        self.crashed()
        (self.output / 'manifest.json').write_text('{')
        self.assertIsNone(self.check())

    def test_page_escapes(self):
        self.crashed()
        found = self.check()
        found['note']['output'] = '<b>&'
        self.assertIn('&lt;b&gt;&amp;', resume.page(found))


class Jobs(unittest.TestCase):
    def test_pending(self):
        temp = LinkedTemporaryDirectory(prefix='home-')
        self.addCleanup(temp.cleanup)
        service = jobs.Service('1', None, home=temp.name)
        service.setup()
        self.assertFalse(service.pending())
        service.job_path('a').write_text('{}')
        self.assertTrue(service.pending())  # not claimed yet
        for state, pid, expected in (('queued', os.getpid(), True), ('running', GONE, False), ('done', os.getpid(), False)):
            service.status_path('a').write_text(json.dumps(dict(state=state, agent_pid=pid)))
            self.assertEqual(service.pending(), expected, state)


class Palettes:
    def __init__(self):
        self.shown = None

    def add(self, identity, name, url, visible, *rest):
        self.shown = NS(isVisible=visible, url=url, incomingFromHTML=Event(), id=identity)
        self.shown.deleteMe = lambda: setattr(self, 'shown', None)
        return self.shown

    def itemById(self, identity):
        return self.shown


class AddIn(UIBase):
    def setUp(self):
        super().setUp()
        self.palettes = self.ui.palettes = Palettes()
        self.output = Path(self.temp.name)
        self.data = resume.data_path()

    def tick(self):
        self.module.Watcher().poll()
        self.custom.pump()

    def click(self, what):
        self.palettes.shown.incomingFromHTML.handlers[0].notify(NS(action=what, data='{}'))
        self.custom.pump()

    def crash(self):
        """An export from the button that Fusion does not survive, then a new Fusion."""
        class Gone(BaseException):
            pass

        def gone(*args):
            raise Gone()
        command = self.open_dialog()
        with patch.object(type(self.file), 'download', gone), patch.object(self.adsk, 'doEvents', lambda: None), \
                patch('fusion_bulk_export.core.Exporter.export_one', gone):
            with self.assertRaises(Gone):
                command.execute.handlers[0].notify(None)
        self.module.stop(None)
        for path in (self.data, self.output / resume.NOTE):
            note = json.loads(path.read_text())
            note['fusion'] = dict(pid=GONE, identity=None)
            path.write_text(json.dumps(note))
        self.module.run(None)

    def saved(self):
        return resume.designs_saved(resume.manifest_of(self.output))

    def notes(self):
        return [path for path in (self.data, self.output / resume.NOTE) if path.exists()]

    def test_finished_export_leaves_no_note(self):
        self.export()
        self.assertEqual(self.saved(), 1)
        self.assertEqual(self.notes(), [])

    def test_canceled_export_leaves_no_note(self):
        self.progress.wasCancelled = True
        self.export()
        self.assertEqual(self.notes(), [])

    def test_stop_at_the_trouble_question_leaves_no_note(self):
        def full(*args):
            raise OSError(28, 'No space left on device')
        with patch('fusion_bulk_export.core.Exporter.export_one', full):
            self.export()
        self.assertEqual(len(self.troubles), 1)
        self.assertEqual(self.notes(), [])

    def test_crash_then_goes_on_after_the_countdown(self):
        self.crash()
        self.assertEqual(len(self.notes()), 2)
        self.assertIsNone(self.palettes.shown)  # not while Fusion starts
        self.tick()
        self.assertIsNotNone(self.palettes.shown)
        self.now[0] += 59
        self.tick()
        self.assertEqual(self.saved(), 0)
        self.now[0] += 1
        self.tick()
        self.assertEqual(self.saved(), 1)
        self.assertIsNone(self.palettes.shown)
        self.assertEqual(self.notes(), [])
        self.assertEqual(self.errors, [])

    def test_a_carried_on_export_tells_other_programs_how_far_it_is(self):
        self.crash()
        self.tick()
        seen = []
        hooks = NS(progress=lambda state: seen.append(self.module._busy['by']))
        with patch.object(self.module, 'begin_run', lambda: hooks), \
                patch.object(self.module, 'end_run', lambda: seen.append('end')):
            self.now[0] += 60
            self.tick()
        self.assertEqual(self.saved(), 1)
        self.assertEqual(set(seen[:-1]), {'button'})
        self.assertEqual(seen[-1], 'end')

    def test_another_account_never_goes_on(self):
        self.crash()
        mine, self.app.currentUser = self.app.currentUser, NS(userId='somebody-else')
        self.tick()
        self.assertIsNone(self.palettes.shown)
        self.assertEqual((self.saved(), len(self.notes())), (0, 2))
        # Signed out and in again as somebody else during the countdown.
        self.module._resume['pending'] = True
        self.app.currentUser = mine
        self.tick()
        self.assertIsNotNone(self.palettes.shown)
        self.app.currentUser = NS(userId='somebody-else')
        self.now[0] += 60
        self.tick()
        self.assertEqual((self.saved(), len(self.notes())), (0, 2))

    def test_an_account_not_known_yet_is_waited_for(self):
        self.crash()
        mine, self.app.currentUser = self.app.currentUser, None
        self.tick()
        self.assertIsNone(self.palettes.shown)
        self.app.currentUser = mine
        self.tick()
        self.assertIsNotNone(self.palettes.shown)

    def test_an_export_that_ended_with_an_error_does_not_go_on(self):
        with patch('fusion_bulk_export.core.Exporter.export_one', side_effect=RuntimeError('broken')), \
                patch('fusion_bulk_export.core.Exporter.run', autospec=True, side_effect=self.locked_then_broken):
            self.open_dialog().execute.handlers[0].notify(None)
        self.assertEqual(self.notes(), [])
        self.assertTrue(self.errors or self.details)

    def locked_then_broken(self, exporter, *args, **kwargs):
        exporter.run_info = dict(started='2026-01-01T00:00:00Z')
        exporter.on_locked()
        self.assertEqual(len(self.notes()), 2)
        raise RuntimeError('broken')

    def test_a_folder_that_does_not_answer_does_not_hold_fusion_up(self):
        self.crash()
        answer = threading.Event()
        self.addCleanup(answer.set)
        with patch.object(self.module.os.path, 'isdir', lambda folder: answer.wait(10)):
            self.tick()
        self.assertIsNone(self.palettes.shown)
        answer.set()
        self.module._resume['looking'].join(10)
        self.tick()
        self.assertIsNotNone(self.palettes.shown)

    def test_go_on_now_and_not_now(self):
        self.crash()
        self.tick()
        self.click('later')
        self.now[0] += 100
        self.tick()
        self.assertEqual((self.saved(), len(self.notes()), self.palettes.shown), (0, 2, None))
        self.module.stop(None)
        self.module.run(None)
        self.tick()
        self.click('go')
        self.assertEqual(self.saved(), 1)

    def test_closing_the_window_or_opening_the_dialog_is_not_now(self):
        for act in (lambda: self.palettes.shown.deleteMe(), self.open_dialog):
            self.crash()
            self.tick()
            act()
            self.now[0] += 100
            self.tick()
            self.tick()
            self.assertEqual(self.saved(), 0)
            self.module.stop(None)
            self.module.run(None)

    def test_a_job_waits_and_nothing_goes_on_meanwhile(self):
        self.crash()
        self.tick()
        (self.addin / 'autorun.json').write_text('{}')
        self.now[0] += 100
        with patch.object(self.module.AutorunEvent, 'notify', lambda *args: None):
            self.module.resume_tick()
        self.assertEqual((self.saved(), self.palettes.shown), (0, None))
        (self.addin / 'autorun.json').unlink()
        self.tick()
        self.assertIsNotNone(self.palettes.shown)  # asked again, with a new countdown
        self.assertEqual(self.saved(), 0)
        self.module._busy['by'] = 'job'
        self.now[0] += 100
        self.module.resume_tick()
        self.assertEqual(self.saved(), 0)

    def test_memory_stop_keeps_the_note_and_cancel_drops_it_at_once(self):
        def stopped(exporter, *args, **kwargs):
            exporter.on_locked()
            exporter.run_info.update(stopped_code='memory', stopped_reason='memory')
            return dict.fromkeys(('exported', 'failed'), 0)
        with patch('fusion_bulk_export.core.Exporter.run', stopped), \
                patch('fusion_bulk_export.report.write', side_effect=OSError), \
                patch('fusion_bulk_export.report.summary', return_value={}), \
                patch('fusion_bulk_export.report.text_of', return_value=''), \
                patch.object(self.module, 'show_results', lambda data: None):
            self.export()
        self.assertEqual(len(self.notes()), 2)

        def cancelled_then_closed(exporter, data, cancelled, *args, **kwargs):
            exporter.on_locked()
            self.progress.wasCancelled = True
            self.assertTrue(cancelled())
            raise RuntimeError('Fusion closes before the run ends')
        with patch('fusion_bulk_export.core.Exporter.run', cancelled_then_closed):
            command = self.open_dialog()
            command.execute.handlers[0].notify(None)
        self.assertEqual(self.notes(), [])

    def test_no_note_shows_nothing(self):
        self.crash()
        os.unlink(str(self.output / resume.NOTE))
        self.tick()
        self.assertIsNone(self.palettes.shown)

    def test_without_a_window_nothing_goes_on_unasked(self):
        self.crash()
        del self.ui.palettes
        self.tick()  # the question is answered Cancel
        self.assertEqual((self.saved(), len(self.troubles)), (0, 1))
        self.module.stop(None)
        self.module.run(None)
        self.trouble_answer = self.adsk.core.DialogResults.DialogOK
        self.tick()
        self.assertEqual(self.saved(), 1)


if __name__ == '__main__':
    unittest.main()
