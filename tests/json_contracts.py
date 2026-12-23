"""Collect actual serialized fixture output, without retaining private fixture text."""
import contextlib
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def collect():
    from tests import fake_adsk
    fake_adsk.install()
    from fusion_bulk_export import core, jobs, autorun
    from tests.test_launcher import launcher
    samples = {name: [] for name in ('manifest', 'agent', 'job-status', 'autorun-result', 'status')}

    def writer(original):
        def write(path, value, *args, **kwargs):
            name = Path(path).name
            kind = ('manifest' if name == 'manifest.json' else
                    'autorun-result' if name == 'autorun-result.json' else
                    'job-status' if name.endswith('.status.json') else
                    'agent' if name == 'fusion-bulk-export.json' else None)
            if kind and (kind != 'job-status' or value.get('protocol') == 1):
                samples[kind].append(json.loads(json.dumps(value)))
            return original(path, value, *args, **kwargs)
        return write

    original_main = launcher.main

    def main(argv=None):
        if argv and 'status' in argv and '--json' in argv:
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                result = original_main(argv)
            text = stream.getvalue()
            if result == 0:
                samples['status'].append(json.loads(text))
            print(text, end='')
            return result
        return original_main(argv)

    from tests.test_timing import launcher as timing_launcher
    original_summary = timing_launcher.summary

    def summary(output, facts=None):
        facts = {} if facts is None else facts
        lines = original_summary(output, facts)
        samples['status'].append(json.loads(json.dumps(facts)))
        return lines

    modules = ('tests.test_autorun', 'tests.test_jobs', 'tests.test_launcher',
               'tests.test_manifest_schema', 'tests.test_export.ExportTests.test_schema_1_folder_resumes_without_re_exporting', 'tests.test_timing',
               'tests.test_stalls',
               'tests.test_button_progress.ServiceTests.test_start_progress_and_end',
               'tests.test_earlier_gaps.ResultTests.test_the_result_counts_them_apart',
               'tests.test_stuck_runs.EarlierVersionTests.test_status_json_and_a_finished_job_say_that_versions_are_missing',
               # Cover library writer fields with small workflows. The 500-library
               # stress case runs in discovery; replaying it adds no contract fields.
               'tests.test_tool_libraries.ToolLibraryTests.test_every_library_of_the_users_own_locations_with_their_folders',
               'tests.test_tool_libraries.ToolLibraryTests.test_a_changed_library_with_keep_keeps_its_previous_copy_beside_it',
               'tests.test_tool_libraries.ToolLibraryTests.test_one_library_that_will_not_hand_out_its_contents_fails_alone',
               'tests.test_tool_libraries.ToolLibraryTests.test_cancel_keeps_saved_libraries_and_reports_how_to_finish')
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(m) for m in modules)
    with contextlib.ExitStack() as stack:
        for module, name in ((core, 'atomic_write'), (autorun, 'atomic_write'),
                             (jobs, 'write_json'), (jobs, 'claim_json')):
            stack.enter_context(patch.object(module, name, writer(getattr(module, name))))
        stack.enter_context(patch.object(launcher, 'main', main))
        stack.enter_context(patch.object(timing_launcher, 'summary', summary))
        result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
    assert result.wasSuccessful(), 'Contract fixture tests failed: %d failures, %d errors' % (len(result.failures), len(result.errors))
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        manifest = next(v for v in samples['manifest'] if v.get('tool_libraries'))
        (root / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        main(['status', str(root), '--json'])
    return samples
