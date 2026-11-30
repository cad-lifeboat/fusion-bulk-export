"""scripts/privacy_scan.py: clean repositories pass, a banned word in a file or a commit message fails."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('privacy_scan', ROOT / 'scripts' / 'privacy_scan.py')
scan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scan)

# The real word list is not in the repository (see privacy_scan.py); these tests use their own.
# Built from pieces, so that this file passes a scan with the test list too.
TEST_WORDS = 'zorb' + 'quix|blue ?gr' + 'ommet'
BANNED = 'Zorb' + 'quix'
SPACED = 'Blue' + ' Gro' + 'mmet'


def use_test_words(test):
    patcher = mock.patch.dict(os.environ, {scan.WORDS_ENV: TEST_WORDS})
    patcher.start()
    test.addCleanup(patcher.stop)


@unittest.skipIf(shutil.which('git') is None, 'needs git')
class PrivacyScanTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.git('init', '-q')
        use_test_words(self)

    def git(self, *args):
        env = dict(os.environ, GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@example.com', GIT_COMMITTER_NAME='t',
                   GIT_COMMITTER_EMAIL='t@example.com')
        subprocess.run(['git', '-C', str(self.repo), '-c', 'commit.gpgsign=false'] + list(args), check=True,
                       env=env, stdout=subprocess.DEVNULL)
        return subprocess.run(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL).stdout.decode().strip()

    def commit(self, name, text, message):
        (self.repo / name).write_bytes(text.encode('utf-8'))
        self.git('add', name)
        return self.git('commit', '-q', '-m', message)

    def run_scan(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = scan.main([str(self.repo)])
        return status, out.getvalue().splitlines()

    def test_the_pattern_finds_the_pieces_in_any_case(self):
        self.assertTrue(scan.re.search(scan.load_pattern(), BANNED.lower()))
        self.assertTrue(scan.re.search(scan.load_pattern(), SPACED, scan.re.IGNORECASE))
        self.assertFalse(scan.re.search(scan.load_pattern(), 'Fusion Bulk Export', scan.re.IGNORECASE))

    def test_an_empty_repository_is_clean(self):
        self.assertEqual(self.run_scan()[0], 0)

    def test_a_clean_history_passes(self):
        # The last commit of the walk matches nothing: the shell loop this replaces then failed.
        for number in range(3):
            self.commit('f%d.txt' % number, 'plain text %d\n' % number, 'Plain change %d' % number)
        status, lines = self.run_scan()
        self.assertEqual(status, 0)
        self.assertEqual(lines, ['Privacy scan: no banned word in the tracked files or the commit messages.'])

    def test_a_file_with_a_banned_word_is_listed(self):
        self.commit('ok.txt', 'fine\n', 'First')
        self.commit('notes.md', 'Tested on the %s today\n' % BANNED, 'Second')
        status, lines = self.run_scan()
        self.assertEqual(status, 1)
        self.assertEqual(lines[0], 'notes.md')
        self.assertIn('The file listed above contains a banned word', lines[1])
        self.assertNotIn(BANNED.lower(), '\n'.join(lines).lower())  # the word itself is never printed

    def test_a_commit_message_with_a_banned_word_is_listed_by_id(self):
        first = self.commit('a.txt', 'a\n', 'Fix from the %s run' % SPACED.lower())
        self.commit('b.txt', 'b\n', 'Plain follow-up')
        status, lines = self.run_scan()
        self.assertEqual(status, 1)
        self.assertEqual(lines, [first, 'error: The commit listed above has a banned word in its message.'])

    def test_a_banned_word_in_the_body_of_a_message_counts(self):
        bad = self.commit('a.txt', 'a\n', 'Subject\n\nBody naming %s.' % BANNED)
        self.assertEqual(scan.bad_commits(self.repo), [bad])

    def test_git_failing_is_status_2(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = scan.main([str(self.repo / 'no-such-folder')])
        self.assertEqual(status, 2)
        self.assertIn('could not run', out.getvalue())



class AssetScanTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        use_test_words(self)

    def write(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding='utf-8')
        return path

    def run_assets(self, *paths):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = scan.main(['--assets'] + [str(path) for path in paths])
        return status, out.getvalue()

    def test_clean_release_files_pass(self):
        status, out = self.run_assets(self.write('release.json', '{"version": "1.0.0"}\n'),
                                      self.write('notes.md', '- Fixed a thing.\n'))
        self.assertEqual(status, 0)
        self.assertIn('2 release files', out)

    def test_a_banned_word_in_a_generated_file_fails(self):
        dirty = self.write('release.json', '{"min_%s": "1.0.0"}\n' % BANNED.lower())
        status, out = self.run_assets(self.write('notes.md', 'ok\n'), dirty)
        self.assertEqual(status, 1)
        self.assertIn(str(dirty), out)
        self.assertNotIn('notes.md\n', out)

    def test_a_banned_word_inside_a_zip_member_fails(self):
        import zipfile
        archive = self.dir / 'addin.zip'
        with zipfile.ZipFile(str(archive), 'w', zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr('A/clean.txt', 'clean\n')
            bundle.writestr('A/README.txt', 'made for %s\n' % SPACED)
        status, out = self.run_assets(archive)
        self.assertEqual(status, 1)
        self.assertIn('addin.zip!A/README.txt', out)
        self.assertNotIn('clean.txt', out)

    def test_a_banned_zip_member_name_fails(self):
        import zipfile
        archive = self.dir / 'addin.zip'
        with zipfile.ZipFile(str(archive), 'w') as bundle:
            bundle.writestr('A/%s.txt' % BANNED, 'x\n')
        self.assertEqual(self.run_assets(archive)[0], 1)

    def test_a_missing_file_or_no_file_is_an_error(self):
        self.assertEqual(self.run_assets(self.dir / 'missing.json')[0], 2)
        self.assertEqual(self.run_assets()[0], 2)


@unittest.skipIf(shutil.which('git') is None, 'needs git')
class PrePushTests(PrivacyScanTests):
    """The pre-push hook checks what is being pushed: each pushed commit's files and messages."""

    def pre_push(self, *revs):
        lines = ['refs/heads/main %s refs/heads/main %s' % (rev, '0' * 40) for rev in revs]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = scan.main_pre_push(lines, str(self.repo))
        return status, out.getvalue().splitlines()

    def test_a_clean_push_passes(self):
        head = self.commit('a.txt', 'plain text', 'Add a')
        self.assertEqual(self.pre_push(head)[0], 0)

    def test_a_banned_word_in_a_pushed_file_refuses_the_push(self):
        head = self.commit('a.txt', 'made by %s' % BANNED, 'Add a')
        status, lines = self.pre_push(head)
        self.assertEqual(status, 1)
        self.assertIn('a.txt', lines)
        self.assertEqual(lines[-1], 'error: Push refused by the privacy scan.')

    def test_the_pushed_commit_is_checked_not_the_working_tree(self):
        head = self.commit('a.txt', 'made by %s' % BANNED, 'Add a')
        (self.repo / 'a.txt').write_text('clean now', encoding='utf-8')  # not committed
        self.assertEqual(self.pre_push(head)[0], 1)

    def test_an_earlier_commit_message_refuses_the_push(self):
        self.commit('a.txt', 'one', 'For %s' % SPACED.lower())
        head = self.commit('b.txt', 'two', 'Add b')
        self.assertEqual(self.pre_push(head)[0], 1)

    def test_deleting_a_remote_branch_checks_nothing(self):
        self.commit('a.txt', 'made by %s' % BANNED, 'Add a')
        line = '(delete) %s refs/heads/old %s' % ('0' * 40, '1' * 40)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(scan.main_pre_push([line], str(self.repo)), 0)

    @unittest.skipIf(shutil.which('sh') is None or os.name == 'nt', 'needs sh')
    def test_the_hook_refuses_a_push_to_a_remote(self):
        hooks = self.repo / '.githooks'
        hooks.mkdir()
        shutil.copy(str(ROOT / '.githooks' / 'pre-push'), str(hooks / 'pre-push'))
        (self.repo / 'scripts').mkdir()
        shutil.copy(str(ROOT / 'scripts' / 'privacy_scan.py'), str(self.repo / 'scripts' / 'privacy_scan.py'))
        remote = self.repo / 'remote.git'
        subprocess.run(['git', 'init', '-q', '--bare', str(remote)], check=True)
        self.git('config', 'core.hooksPath', '.githooks')
        self.git('add', '.githooks', 'scripts')
        self.commit('a.txt', 'clean', 'Add the hook')
        ok = subprocess.run(['git', '-C', str(self.repo), 'push', '-q', str(remote), 'HEAD:refs/heads/main'],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(ok.returncode, 0, ok.stdout)
        self.commit('b.txt', 'made by %s' % BANNED, 'Add b')
        bad = subprocess.run(['git', '-C', str(self.repo), 'push', '-q', str(remote), 'HEAD:refs/heads/main'],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn(b'Push refused by the privacy scan', bad.stdout)


class MissingWordListTests(unittest.TestCase):
    """Without a word list the scan refuses to run, so a missing list never passes as clean."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        for patcher in (mock.patch.dict(os.environ, {scan.WORDS_ENV: ''}),
                        mock.patch.object(scan, 'WORDS_FILE', self.dir / 'no-such-file')):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = scan.main(argv)
        return status, out.getvalue()

    def test_repository_scan_is_status_2(self):
        status, out = self.run_main([str(self.dir)])
        self.assertEqual(status, 2)
        self.assertIn('no word list', out)

    def test_asset_scan_is_status_2(self):
        path = self.dir / 'notes.md'
        path.write_text('clean', encoding='utf-8')
        status, out = self.run_main(['--assets', str(path)])
        self.assertEqual(status, 2)
        self.assertIn('no word list', out)

    def test_the_file_is_used_when_the_variable_is_empty(self):
        words = self.dir / 'words'
        words.write_text(TEST_WORDS + '\n', encoding='ascii')
        with mock.patch.object(scan, 'WORDS_FILE', words):
            self.assertEqual(scan.load_pattern(), TEST_WORDS)

    def test_release_files_cannot_be_checked_without_it(self):
        with self.assertRaises(scan.MissingWords):
            scan.bad_assets([])


if __name__ == '__main__':
    unittest.main()
