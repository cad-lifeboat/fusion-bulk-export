Synthetic exports generated with the code and tests.fake_adsk from each named git tag:
v0.4.0, v0.5.0, v0.6.0, v0.7.0, and v0.7.1.

Each tag's Exporter and FusionAdapter exported two version-3 designs (one nested)
and one uploaded PDF, using default settings. The ZIP contains the actual manifest,
recorded payloads, and thumbnails. Only run history and unreferenced logs were
omitted. Historical file metadata is retained; extracting a fixture changes its
filesystem identity, exercising the current reader's hash fallback as well.

All account objects and file contents are synthetic. The local generation script
is intentionally not part of the repository. tests/test_old_exports.py exercises
the fixtures without requiring git tags or loading old code in CI.
