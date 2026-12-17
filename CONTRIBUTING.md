# Contributing

Run the tests before sending a change: `python3 -m unittest discover -s tests` (Python 3.9 or newer;
a simulated Fusion API, no Fusion needed) and `node tests/tree_logic_test.js`. On Linux, `TMPDIR=/dev/shm`
in front of it keeps the temporary files in memory, which is much faster on a busy disk. CI runs them on macOS,
Windows and Linux. Build the release zip with `python3 scripts/package.py`, install a checkout into
Fusion with `python3 scripts/install.py`.

**Privacy:** never put real hub, project, design, or user names in issues, pull requests, tests,
screenshots or commit messages. Use made-up names, and replace your user name in paths with `X`.

Run `python3 scripts/check_code.py` for lexical code checks (standard library only); CI checks the add-in, scripts, and tests, excluding the simulated API.

For each user-visible change, add `changes/unreleased/<topic>.md` with a unique topic name.
The file must contain exactly one bullet line starting with `- ` and plain, short English.
Use serial commas in lists of three or more. Include no private names, account identifiers,
or local paths; the privacy rule above applies to fragments too. Keep `CHANGELOG.md` Unreleased
empty; add a fragment instead. Separate fragment files let parallel changes merge without sharing a line.

At release time, `python3 scripts/release.py prepare X.Y.Z` gathers the fragments in filename
order, creates the version section, and leaves an empty
Unreleased section for the next release. It removes the gathered fragments after the tests
and build succeed; on failure it restores the manifest, changelog, and fragments. Review and
commit the fragment deletions with the manifest and changelog before publishing.
