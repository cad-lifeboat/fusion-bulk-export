# Contributing

Run the tests before sending a change: `python3 -m unittest discover -s tests` (Python 3.9 or newer;
a simulated Fusion API, no Fusion needed) and `node tests/tree_logic_test.js`. CI runs them on macOS,
Windows and Linux. Build the release zip with `python3 scripts/package.py`, install a checkout into
Fusion with `python3 scripts/install.py`.

**Privacy:** never put real hub, project, design or user names in issues, pull requests, tests,
screenshots or commit messages. Use made-up names, and replace your user name in paths with `X`. The
maintainer also runs a privacy scan before every push (`.githooks/pre-push`, on with
`git config core.hooksPath .githooks`; by hand: `python3 scripts/privacy_scan.py`), with a word list
kept on their own computer, never in the repository.
