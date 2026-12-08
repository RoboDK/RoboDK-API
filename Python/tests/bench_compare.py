"""Compare two result files of bench_api.py and print a Markdown table.

    python bench_api.py --label before --package <old package folder>
    python bench_api.py --label after
    python bench_compare.py bench_before.json bench_after.json

Use it the same way to compare two RoboDK builds with one package:

    python bench_api.py --label v623 --robodk <path to 6.2.3>
    python bench_api.py --label v624 --robodk <path to 6.2.4>
    python bench_compare.py bench_v623.json bench_v624.json

A case that only one side has (a function that did not exist yet) is listed on its own below the
table rather than compared.
"""
import argparse
import json

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument('before')
parser.add_argument('after')
parser.add_argument('--names', nargs=2, default=None, help='column headings (default: the labels)')
parser.add_argument('--noise', type=float, default=1.10,
                    help='a ratio closer to 1 than this is reported as noise (default 1.10)')
args = parser.parse_args()

with open(args.before) as f:
    before = json.load(f)
with open(args.after) as f:
    after = json.load(f)

name_a, name_b = args.names or (before.get('label', 'before'), after.get('label', 'after'))
groups = dict(after.get('groups', {}))
groups.update(before.get('groups', {}))

shared = [k for k in after['results'] if k in before['results']]
only_after = [k for k in after['results'] if k not in before['results']]
only_before = [k for k in before['results'] if k not in after['results']]


def speedup(a, b):
    if b <= 0:
        return '-'
    ratio = a / b
    if 1.0 / args.noise < ratio < args.noise:
        return 'same'
    return ('%.2fx faster' % ratio) if ratio > 1 else ('%.2fx slower' % (1.0 / ratio))


print('| Call | %s (us) | %s (us) | Change |' % (name_a, name_b))
print('|---|---:|---:|---|')
last_group = None
for key in sorted(shared, key=lambda k: (groups.get(k, ''), k)):
    group = groups.get(key, '')
    if group != last_group:
        print('| **%s** | | | |' % group)
        last_group = group
    a, b = before['results'][key], after['results'][key]
    print('| `%s` | %.1f | %.1f | %s |' % (key.strip(), a, b, speedup(a, b)))

for title, keys, src in (('Only in ' + name_b, only_after, after), ('Only in ' + name_a, only_before, before)):
    if keys:
        print()
        print('%s:' % title)
        for key in sorted(keys):
            print('- `%s`: %.1f us' % (key.strip(), src['results'][key]))
