"""Benchmark check_folder on synthetic data; no Fusion or account data needed.

Run from the repository root. The synthetic export is deleted at the end.
Peak RSS includes the Python interpreter, its imports, and the manifest, but not generation.
RSS measurement requires Linux or macOS. Timings use the warm filesystem cache.
"""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def build(root, count, size_mib):
    """Write one valid native archive and STEP per design, with recorded hashes."""
    size = int(size_mib * 1024 * 1024)
    head = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n/*"
    tail = b"*/\n#1=MANIFOLD_SOLID_BREP('',#2);\nENDSEC;\nEND-ISO-10303-21;\n"
    step = head + b' ' * max(0, size - len(head) - len(tail)) + tail
    entries = []
    for number in range(count):
        archive = root / ('%d.f3d' % number)
        with zipfile.ZipFile(archive, 'w') as output:
            output.writestr('Manifest.dat', b'synthetic')
            output.writestr('FusionAssetName[Active]/data', b'x' * size)
        path = root / ('%d.step' % number)
        path.write_bytes(step)
        files = [dict(path=p.name, bytes=p.stat().st_size,
                      sha256=hashlib.sha256(p.read_bytes()).hexdigest())
                 for p in (archive, path)]
        entries.append(dict(id=str(number), status='done', visible_solid_bodies=1, files=files))
    (root / 'manifest.json').write_text(json.dumps(dict(entries=entries)), encoding='utf-8')


def sample(root, workers):
    """Run in a fresh process so peak memory is independent for each sample."""
    import resource
    from scripts import autorun
    checks = autorun.package_checks()
    start = time.perf_counter()
    totals = checks.check_folder(root, workers=workers)
    seconds = time.perf_counter() - start
    if totals['failed_checks']:
        raise RuntimeError('Synthetic export failed validation')
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    mib = rss / (1024 * 1024 if sys.platform == 'darwin' else 1024)
    print(json.dumps(dict(seconds=seconds, peak_mib=mib, totals=totals)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--designs', type=int, default=2000)
    parser.add_argument('--size-mib', type=float, default=0.0625,
                        help='payload MiB per format per design (default: 0.0625)')
    parser.add_argument('--parallel-workers', type=int,
                        help='also measure an explicit thread count to reproduce earlier defaults')
    parser.add_argument('--sample', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--workers', type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.sample:
        sample(args.sample, args.workers)
        return
    if args.designs < 1 or not 0 < args.size_mib <= 1024:
        parser.error('designs must be positive and size-mib must be in (0, 1024]')
    with tempfile.TemporaryDirectory(prefix='bench-check-') as folder:
        measure(Path(folder), parser, args)


def measure(root, parser, args):
    build(root, args.designs, args.size_mib)
    print('designs=%d payload MiB per format=%.4f; warm cache; 3 fresh processes per mode'
          % (args.designs, args.size_mib), flush=True)
    results = {1: [], None: []}
    if args.parallel_workers is not None:
        if args.parallel_workers < 2:
            parser.error('parallel-workers must be at least 2')
        results[args.parallel_workers] = []
    expected = None
    for _ in range(3):
        for workers in results:
            command = [sys.executable, '-B', str(Path(__file__).resolve()), '--sample', str(root)]
            if workers is not None:
                command += ['--workers', str(workers)]
            try:
                result = json.loads(subprocess.check_output(command, text=True, timeout=3600))
            except subprocess.TimeoutExpired:
                raise SystemExit('One benchmark sample took over an hour. Try fewer designs or a smaller size.') from None
            if expected is not None and result['totals'] != expected:
                raise RuntimeError('Serial and default totals differ')
            expected = result['totals']
            results[workers].append(result)
    medians = {}
    for workers, samples in results.items():
        medians[workers] = statistics.median(s['seconds'] for s in samples)
        print('workers=%s median=%.4f s peak RSS=%.2f MiB samples=%s'
              % (workers if workers is not None else 'default', medians[workers],
                 max(s['peak_mib'] for s in samples),
                 ' '.join('%.4f' % s['seconds'] for s in samples)), flush=True)
    print('speedup=%.3fx' % (medians[1] / medians[None]), flush=True)


if __name__ == '__main__':
    main()
