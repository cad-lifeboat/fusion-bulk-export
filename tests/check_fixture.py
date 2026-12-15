"""Synthetic exports for checker tests and repeatable timing (no Fusion data)."""
import hashlib
import json
from pathlib import Path
import zipfile


def build(root, count=2000):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    entries = []
    step = (b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n"
            + b"/* synthetic padding */\n" * 3000
            + b"#1=MANIFOLD_SOLID_BREP('',#2);\nENDSEC;\nEND-ISO-10303-21;\n")
    for number in range(count):
        archive = root / ('%d.f3d' % number)
        with zipfile.ZipFile(archive, 'w') as out:
            out.writestr('Manifest.dat', b'x')
            out.writestr('FusionAssetName[Active]/data', b'x' * 65536)
        path = root / ('%d.step' % number)
        path.write_bytes(step)
        files = [dict(path=p.name, bytes=p.stat().st_size,
                      sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in (archive, path)]
        entries.append(dict(id=str(number), status='done', visible_solid_bodies=1, files=files))
    (root / 'manifest.json').write_text(json.dumps(dict(entries=entries)), encoding='utf-8')
    return root


def benchmark():
    """Time the original serial checks and the pool on the same warm-cache export."""
    import statistics
    import sys
    import time
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts import autorun
    checks = autorun.package_checks()
    root = build(Path('.lane/synthetic-check'))
    for workers in (1, 8):
        times = []
        for _ in range(3):
            start = time.perf_counter()
            totals = checks.check_folder(root, workers=workers)
            times.append(time.perf_counter() - start)
        print('workers=%d median=%.3f s samples=%s failed=%d' %
              (workers, statistics.median(times), times, totals['failed_checks']), flush=True)


if __name__ == '__main__':
    benchmark()
