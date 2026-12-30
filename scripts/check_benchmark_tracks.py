import math
import sys

from asv.commands.compare import unroll_result
from asv.results import iter_results


def tracks(result):
    values = {}
    for key in result.get_all_result_keys():
        if '.track_' not in key:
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


if __name__ == '__main__':
    results = {r.commit_hash: tracks(r) for r in iter_results('.asv/results')}
    base, head = (results[sha] for sha in sys.argv[1:])
    if not base or not head:
        sys.exit('No track benchmarks found')
    changes = list(changed_tracks(base, head))
    if changes:
        print('### Changed track benchmarks\n')
        for change in changes:
            print(f'- `{change}`')
        sys.exit(1)
