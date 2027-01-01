import argparse
import math
import sys

from asv.commands.compare import unroll_result
from asv.results import iter_results


def tracks(result):
    values = {}
    for key in result.get_all_result_keys():
        if not key.rsplit('.', 1)[-1].startswith('track_'):
            continue
        params = result.get_result_params(key)
        values.update(unroll_result(key, params, result.get_result_value(key, params)))
    return values


def changed_tracks(base, head):
    for name in sorted(base.keys() | head.keys()):
        before, after = base.get(name), head.get(name)
        if before is not None and after is not None:
            if before == after or (math.isnan(before) and math.isnan(after)):
                continue
        yield f'{name}: {before} -> {after}'


def main(argv):
    parser = argparse.ArgumentParser(description='Compare tracked ASV values for two full commit hashes.')
    parser.add_argument('base')
    parser.add_argument('head')
    parser.add_argument('--machine')
    parser.add_argument('--env')
    args = parser.parse_args(argv)

    results = {args.base: {}, args.head: {}}
    for result in iter_results('.asv/results'):
        if result.commit_hash not in results:
            continue
        machine, env = result.params['machine'], result.env_name
        if (args.machine and machine != args.machine) or (args.env and env != args.env):
            continue
        if values := tracks(result):
            results[result.commit_hash][machine, env] = values

    for sha, runs in results.items():
        if not runs:
            parser.error(f'No track benchmarks found for {sha}')
    base, head = results[args.base], results[args.head]
    pairs = base.keys() & head.keys()
    if not pairs:
        parser.error('No matching machine and environment for both commits')
    if len(pairs) > 1:
        parser.error(f'Multiple matching runs: {sorted(pairs)}. Select one with --machine or --env')
    pair = pairs.pop()
    changes = list(changed_tracks(base[pair], head[pair]))
    if changes:
        print('### Changed track benchmarks\n')
        for change in changes:
            print(f'- `{change}`')
        sys.exit(1)


if __name__ == '__main__':
    main(sys.argv[1:])
