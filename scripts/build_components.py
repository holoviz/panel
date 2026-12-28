"""
Builds the bundles of the ESM components Panel ships, e.g. GridStack and Vizzu.

Without names it builds all of ESM_COMPONENTS in panel/compiler.py. With
--watch it rebuilds a bundle whenever its JavaScript or CSS source changes.
"""
import argparse
import sys
import tempfile

from collections import defaultdict
from contextlib import suppress
from pathlib import Path

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).parent.parent))

from panel.command.compile import run_compile
from panel.compiler import ESM_COMPONENTS


def find_bundles(names):
    bundles = defaultdict(list)
    for component in ESM_COMPONENTS:
        bundles[component._bundle].append(component)
    available = {path.name.split('.')[0]: path for path in bundles}
    if unknown := set(names) - set(available):
        raise SystemExit(f"Unknown component {', '.join(sorted(unknown))}, choose from {', '.join(sorted(available))}.")
    return {available[name]: bundles[available[name]] for name in names or available}


def watch_bundles(bundles, build_root):
    from watchfiles import watch

    # Components in the same folder may share files, but not their own source
    sources = {
        component._esm_path(compiled='compiling'): path
        for path, components in bundles.items() for component in components
    }
    folders = {source.parent for source in sources}
    others = {component._esm_path(compiled='compiling') for component in ESM_COMPONENTS} - set(sources)

    def is_source(change, path):
        return path.endswith(('.js', '.jsx', '.ts', '.tsx', '.css')) and Path(path) not in others

    print('Watching for changes, press Ctrl+C to stop.', flush=True)  # noqa: T201
    for changes in watch(*folders, watch_filter=is_source):
        stale = set()
        for _, file in changes:
            file = Path(file)
            stale |= {sources[file]} if file in sources else {
                path for source, path in sources.items() if file.is_relative_to(source.parent)
            }
        for path in stale:
            failed = build(path, bundles[path], build_root)
            print(f"{'Failed to rebuild' if failed else 'Rebuilt'} {path.name}", flush=True)  # noqa: T201


def build(path, components, build_root=None):
    # A folder per bundle keeps their npm packages apart
    build_dir = Path(build_root) / path.name.split('.')[0] if build_root else None
    try:
        return run_compile(
            {path: components}, build_dir=build_dir, file_loaders=['woff', 'woff2'],
            unminified=build_dir is not None,
            skip_npm=build_dir is not None and (build_dir / 'node_modules').is_dir(),
        )
    except RuntimeError as exc:
        print(f'{path.name}: {exc}', file=sys.stderr)
        return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('names', nargs='*', help='Bundles to build, e.g. gridstack')
    parser.add_argument('--watch', action='store_true', help='Rebuild when the sources change, without minifying')
    args = parser.parse_args()

    bundles = find_bundles(args.names)
    if not args.watch:
        return sum(build(path, components) for path, components in bundles.items())
    with tempfile.TemporaryDirectory() as build_root, suppress(KeyboardInterrupt):
        for path, components in bundles.items():
            build(path, components, build_root)
        watch_bundles(bundles, build_root)
    return 0


if __name__ == '__main__':
    sys.exit(main())
