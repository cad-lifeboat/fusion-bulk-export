#!/usr/bin/env python3
"""Check an export folder: every finished item is there unchanged (size and SHA-256), every
archive opens with every member readable, every STEP is complete, and every drawing and extra
format file (DXF, DWG, PDF, STL, 3MF, OBJ with its .mtl, IGES, SAT, SMT) looks whole.

Usage: verify-export.py OUTPUT_FOLDER [--names] [--strict]

This is `autorun.py check OUTPUT_FOLDER [--names] [--strict]`, nothing else: both run the same
code (fusion_bulk_export/checks.py, which needs no Fusion) and print the same problems and
the same exit status for the same folder. Run it from a checkout of the repository.

A STEP missing bodies is a NOTE (--strict makes it a problem); hidden bodies a STEP left out
because Fusion could not include them are a NOTE only; a design with no solid bodies at all is not
flagged. Prints counts only, unless --names is given (manifests hold private design names).
Exit status 0 means every check passed, 1 means a problem (or no readable manifest).
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autorun  # noqa: E402  (the script beside this one)


def main(argv):
    autorun._installer().configure_console()
    flags = [a for a in argv if a.startswith('-')]
    folders = [a for a in argv if not a.startswith('-')]
    if len(folders) != 1 or set(flags) - {'--names', '--strict'}:
        raise SystemExit(__doc__)
    return autorun.check(autorun.check_output(folders[0]), '--names' in flags, '--strict' in flags)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
