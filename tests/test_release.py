"""scripts/release.py prepare: bump, changelog, tests, zip, printed (not run) publish commands.
Runs against a temporary copy of the repository files it changes."""
import importlib.util
import json
from unittest import mock
from pathlib import Path
import shutil
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('release', ROOT / 'scripts' / 'release.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

MANIFEST = '''{
  "autodeskProduct": "Fusion360",
  "type": "addin",
  "version": "0.2.3",
  "runOnStartup": false
}
'''
CHANGELOG = '''# Changelog

## Unreleased

- New thing.
- Fixed thing.

## 0.2.3

- Older thing.
'''


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'repo'
        shutil.copytree(str(ROOT / 'FusionBulkExport'), str(self.root / 'FusionBulkExport'),
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        shutil.copytree(str(ROOT / 'packaging'), str(self.root / 'packaging'))
        shutil.copy(str(ROOT / 'LICENSE'), str(self.root / 'LICENSE'))
        self.manifest = self.root / 'FusionBulkExport' / 'FusionBulkExport.manifest'
        self.manifest.write_text(MANIFEST, encoding='utf-8')
        self.changelog = self.root / 'CHANGELOG.md'
        self.changelog.write_text(CHANGELOG, encoding='utf-8')
        self.lines = []
        self.tested = []

    def tearDown(self):
        self.temp.cleanup()

    def prepare(self, version, passes=True):
        def tests(root):
            self.tested.append(root)
            return passes
        return release.prepare(version, self.root, tests=tests, echo=self.lines.append)

    def test_prepare_bumps_moves_changelog_tests_and_builds(self):
        target = self.prepare('0.3.0')
        self.assertEqual(self.tested, [self.root.resolve()])
        self.assertEqual(self.manifest.read_text(encoding='utf-8'), MANIFEST.replace('0.2.3', '0.3.0', 1))
        self.assertEqual(self.changelog.read_text(encoding='utf-8'),
                         CHANGELOG.replace('## Unreleased', '## Unreleased\n\n## 0.3.0'))
        self.assertEqual(target, self.root.resolve() / 'dist' / 'FusionBulkExport-0.3.0.zip')
        with zipfile.ZipFile(str(target)) as archive:
            self.assertIn('FusionBulkExport-0.3.0/README.txt', archive.namelist())
        notes = (self.root / 'dist' / 'release-notes-0.3.0.md').read_text(encoding='utf-8')
        self.assertEqual(notes, '- New thing.\n- Fixed thing.\n')

    def fragment(self, name, data):
        path = self.root / 'changes' / 'unreleased' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_collects_fragments_in_filename_order_and_removes_them(self):
        z = self.fragment('z.md', b'- Last note.\n')
        a = self.fragment('a.md', b'- First note.\n')
        keep = self.fragment('keep.txt', b'Leave this alone.')
        target = self.prepare('0.3.0')
        with zipfile.ZipFile(target) as archive:
            manifest = json.loads(archive.read('FusionBulkExport-0.3.0/FusionBulkExport/FusionBulkExport.manifest'))
            self.assertEqual(manifest['version'], '0.3.0')
        info = json.loads((target.parent / 'FusionBulkExport-release.json').read_text())
        self.assertEqual(info['sha256'], release.sha256_of(target))
        notes = (self.root / 'dist' / 'release-notes-0.3.0.md').read_text()
        self.assertEqual(notes, '- New thing.\n- Fixed thing.\n- First note.\n- Last note.\n')
        self.assertIn(notes, self.changelog.read_text())
        self.assertFalse(a.exists())
        self.assertFalse(z.exists())
        self.assertTrue(keep.exists())
        self.assertIn('CHANGELOG.md changes/unreleased', '\n'.join(self.lines))

    def test_fragments_allow_an_empty_unreleased_section(self):
        self.changelog.write_text(CHANGELOG.replace('- New thing.\n- Fixed thing.\n', ''))
        self.fragment('only.md', b'- Only note.\n')
        self.prepare('0.3.0')
        self.assertIn('## Unreleased\n\n## 0.3.0\n\n- Only note.', self.changelog.read_text())

    def test_next_release_collects_only_new_fragments(self):
        self.fragment('first.md', b'- First release note.\n')
        self.prepare('0.3.0')
        self.fragment('next.md', b'- Next release note.\n')
        self.prepare('0.3.1')
        notes = (self.root / 'dist' / 'release-notes-0.3.1.md').read_text()
        self.assertEqual(notes, '- Next release note.\n')
        self.assertIn('## 0.3.0\n\n- New thing.', self.changelog.read_text())

    def test_failure_preserves_fragments_and_original_files(self):
        data = b'- Keep exactly.\r\n'
        path = self.fragment('keep.md', data)
        for failure in ('tests', 'build'):
            with self.subTest(failure=failure):
                with mock.patch.object(release.package, 'build', side_effect=OSError('build failed')):
                    with self.assertRaises((release.ReleaseError, OSError)):
                        self.prepare('0.3.0', passes=failure != 'tests')
                self.assertEqual(path.read_bytes(), data)
                self.assertEqual(self.changelog.read_text(), CHANGELOG)
                self.assertEqual(self.manifest.read_text(), MANIFEST)

    def test_rejects_malformed_fragments_before_changing_files(self):
        for data in (b'', b'- ', b'Plain text.\n', b'- One.\n- Two.\n', b'- One.\n\n'):
            with self.subTest(data=data):
                path = self.fragment('bad.md', data)
                with self.assertRaises(release.ReleaseError):
                    self.prepare('0.3.0')
                self.assertEqual(path.read_bytes(), data)
                self.assertEqual(self.changelog.read_text(), CHANGELOG)
                self.assertEqual(self.manifest.read_text(), MANIFEST)

    def test_writes_checksum_and_release_json_beside_the_zip(self):
        import hashlib
        import json
        target = self.prepare('0.3.0')
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        dist = self.root.resolve() / 'dist'
        # sha256sum format: hash, two spaces, the file name, a newline (no CR, any platform).
        self.assertEqual((dist / 'FusionBulkExport-0.3.0.zip.sha256').read_bytes(),
                         ('%s  FusionBulkExport-0.3.0.zip\n' % digest).encode('ascii'))
        info = json.loads((dist / 'FusionBulkExport-release.json').read_bytes().decode('utf-8'))
        self.assertEqual(info, dict(
            version='0.3.0', sha256=digest, protocol=1,
            zip_url='https://github.com/cad-lifeboat/fusion-bulk-export/releases/download/v0.3.0/'
                    'FusionBulkExport-0.3.0.zip'))
        self.assertEqual(info['protocol'], release.protocol(ROOT))

    def test_release_assets_are_reproducible(self):
        target = self.prepare('0.3.0')
        paths = [target, target.with_name(target.name + '.sha256'),
                 target.with_name(release.RELEASE_JSON)]
        before = [path.read_bytes() for path in paths]
        release.package.build(target.parent, self.root)
        release.release_assets('0.3.0', target, self.root)
        self.assertEqual([path.read_bytes() for path in paths], before)

    def test_missing_protocol_line_is_an_error(self):
        (self.root / 'FusionBulkExport' / 'fusion_bulk_export' / 'jobs.py').write_text('X = 1\n', encoding='utf-8')
        with self.assertRaises(release.ReleaseError):
            self.prepare('0.3.0')
        self.assertEqual(self.manifest.read_text(encoding='utf-8'), MANIFEST)  # restored

    def test_prints_publish_commands_without_running_them(self):
        self.prepare('0.3.0')
        printed = '\n'.join(self.lines)
        self.assertIn('git tag -a v0.3.0', printed)
        self.assertIn('git push origin HEAD v0.3.0', printed)
        self.assertIn('gh release create v0.3.0 "dist/FusionBulkExport-0.3.0.zip" '
                      '"dist/FusionBulkExport-0.3.0.zip.sha256" "dist/FusionBulkExport-release.json"', printed)
        self.assertIn('--notes-file "dist/release-notes-0.3.0.md"', printed)
        self.assertFalse((self.root / '.git').exists())

    def test_failed_tests_restore_both_files_and_build_nothing(self):
        with self.assertRaises(release.ReleaseError):
            self.prepare('0.3.0', passes=False)
        self.assertEqual(self.manifest.read_text(encoding='utf-8'), MANIFEST)
        self.assertEqual(self.changelog.read_text(encoding='utf-8'), CHANGELOG)
        self.assertFalse((self.root / 'dist').exists())

    def test_refuses_bad_old_or_duplicate_versions_and_empty_changelog(self):
        for version in ('0.3', 'v0.3.0', '0.2.3', '0.1.9'):
            with self.assertRaises(release.ReleaseError, msg=version):
                self.prepare(version)
        self.changelog.write_text(CHANGELOG.replace('- New thing.\n- Fixed thing.\n', ''), encoding='utf-8')
        with self.assertRaises(release.ReleaseError):
            self.prepare('0.3.0')
        self.changelog.write_text('# Changelog\n\n## 0.2.3\n\n- Older thing.\n', encoding='utf-8')
        with self.assertRaises(release.ReleaseError):
            self.prepare('0.3.0')
        self.assertEqual(self.manifest.read_text(encoding='utf-8'), MANIFEST)
        self.assertEqual(self.tested, [])

    def test_unreleased_as_the_last_section(self):
        text, notes = release.move_unreleased('# Changelog\n\n## Unreleased\n\n- Only thing.\n', '1.0.0')
        self.assertEqual(text, '# Changelog\n\n## Unreleased\n\n## 1.0.0\n\n- Only thing.\n')
        self.assertEqual(notes, '- Only thing.')

    def published(self):
        self.manifest.write_text(MANIFEST, encoding='utf-8')
        self.changelog.write_text(CHANGELOG, encoding='utf-8')
        target = self.prepare('0.3.0')
        paths = [target, target.with_name(target.name + '.sha256'),
                 target.with_name(release.RELEASE_JSON)]
        self.payloads = {path.name: path.read_bytes() for path in paths}
        self.listing = dict(tag_name='v0.3.0', draft=False,
                            assets=[dict(name=path.name) for path in paths])
        self.requests = []

    def download(self, url):
        self.requests.append(url)
        if '/releases/tags/' in url:
            return json.dumps(self.listing).encode()
        return self.payloads[url.rsplit('/', 1)[1]]

    def verify(self):
        self.lines = []
        return release.check('v0.3.0', download=self.download, echo=self.lines.append)

    def test_check_published_package(self):
        self.published()
        before = dict(self.payloads)
        self.assertTrue(self.verify())
        self.assertEqual(len(self.lines), 7)
        self.assertTrue(all(line.startswith('OK:') for line in self.lines))
        self.assertEqual(len(self.requests), 4)
        self.assertEqual(before, self.payloads)

    def test_check_missing_assets_and_unpublished_release(self):
        self.published()
        for name in self.payloads:
            with self.subTest(asset=name):
                self.listing['assets'] = [dict(name=n) for n in self.payloads if n != name]
                self.assertFalse(self.verify())
                self.assertIn('FAIL: asset ' + name, '\n'.join(self.lines))
        self.listing['draft'] = True
        self.assertFalse(self.verify())

    def test_check_bad_checksum_and_metadata(self):
        self.published()
        sha = 'FusionBulkExport-0.3.0.zip.sha256'
        self.payloads[sha] = b'wrong'
        self.assertFalse(self.verify())
        self.assertIn('FAIL: zip checksum', '\n'.join(self.lines))
        self.published()
        original = json.loads(self.payloads[release.RELEASE_JSON])
        for key in ('version', 'sha256', 'zip_url'):
            with self.subTest(field=key):
                info = dict(original, **{key: 'wrong'})
                self.payloads[release.RELEASE_JSON] = json.dumps(info).encode()
                self.assertFalse(self.verify())
                self.assertIn('FAIL: release JSON', '\n'.join(self.lines))

    def test_check_wrong_manifest_layout_and_damaged_zip(self):
        import io
        self.published()
        name = 'FusionBulkExport-0.3.0.zip'
        for member, content in (
                ('FusionBulkExport-0.3.0/FusionBulkExport/FusionBulkExport.manifest',
                 b'{"version": "0.2.3"}'),
                ('elsewhere/FusionBulkExport/FusionBulkExport.manifest', b'{"version": "0.3.0"}'),
                ('FusionBulkExport-0.3.0/../escape', b'bad')):
            with self.subTest(member=member):
                buffer = io.BytesIO()
                with zipfile.ZipFile(buffer, 'w') as archive:
                    archive.writestr(member, content)
                self.payloads[name] = buffer.getvalue()
                self.assertFalse(self.verify())
                self.assertIn('FAIL: zip layout', '\n'.join(self.lines))
        self.payloads[name] = b'not a zip'
        self.assertFalse(self.verify())

    def test_check_network_and_json_errors(self):
        self.published()
        with mock.patch.object(self, 'download', side_effect=OSError('offline')):
            self.assertFalse(self.verify())
        self.payloads[release.RELEASE_JSON] = b'not JSON'
        self.assertFalse(self.verify())

    def test_check_cli_exit_codes_and_invalid_tag(self):
        for passed, expected in ((True, 0), (False, 1)):
            with mock.patch.object(release, 'check', return_value=passed) as check:
                self.assertEqual(release.main(['review', 'v0.3.0']), expected)
                check.assert_called_once_with('v0.3.0')
        with self.assertRaises(release.ReleaseError):
            release.check('0.3.0', download=lambda url: self.fail('unexpected download'))

    def test_main_without_a_command_prints_help(self):
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(release.main([]), 2)


if __name__ == '__main__':
    unittest.main()
