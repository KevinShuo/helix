"""Embed completion fixtures in a longer source file.

The existing fixtures are a few hundred characters long, so they never exercise
the configured prefix/suffix window. This writes a derived fixture file in which
every case sits between unrelated definitions from ai-completion-filler.{py,cpp}.
Ids, reference insertions and executable checks are unchanged, so the result is
scored by ai-completion-eval.py exactly like its source.
"""
import argparse
import json
from pathlib import Path
import re

HERE = Path(__file__).parent
parser = argparse.ArgumentParser()
parser.add_argument('--fixtures', action='append', required=True, help='may be repeated')
parser.add_argument('--output', required=True)
parser.add_argument('--side', choices=['both', 'before', 'after'], default='both',
                    help='where to add unrelated definitions, to tell the two effects apart')
parser.add_argument('--python-before-chars', type=int,
                    help='keep only the nearest whole Python definitions above the fixture, up to this size')
args = parser.parse_args()

fillers = {}
for language, name in [('python', 'ai-completion-filler.py'), ('cpp', 'ai-completion-filler.cpp')]:
    before, marker, after = (HERE / name).read_text(encoding='utf-8').partition('# SPLIT\n' if language == 'python' else '// SPLIT\n')
    if not marker:
        parser.error(f'{name} has no SPLIT marker')
    fillers[language] = (before.rstrip() + '\n', after.strip() + '\n')
if args.python_before_chars is not None:
    kept = []
    for block in reversed(fillers['python'][0].split('\n\n\n')):
        if sum(map(len, kept)) + len(block) > args.python_before_chars:
            break
        kept.insert(0, block)
    fillers['python'] = ('\n\n\n'.join(kept).rstrip() + '\n', fillers['python'][1])

DEFINITION = re.compile(r'^(?:def|class)\s+(\w+)', re.MULTILINE)
python_names = set(DEFINITION.findall(''.join(fillers['python'])))
derived = []
seen = set()
for source in args.fixtures:
    for fixture in json.loads(Path(source).read_text(encoding='utf-8')):
        if fixture['id'] in seen:
            parser.error(f'Duplicate fixture id {fixture["id"]}')
        seen.add(fixture['id'])
        before, after = fillers[fixture['language']]
        if fixture['language'] == 'python':
            clash = python_names.intersection(DEFINITION.findall(fixture['code']))
            if clash:
                parser.error(f'{fixture["id"]} redefines filler names: {sorted(clash)}')
        gap = '\n\n' if fixture['language'] == 'python' else '\n'
        code = fixture['code'].rstrip() + '\n'
        if args.side != 'after':
            code = f'{before}{gap}{code}'
        if args.side != 'before':
            code = f'{code}{gap}{after}'
        if args.side == 'after' and fixture['language'] == 'cpp':
            # The definitions below the marker use headers included above it.
            code = ''.join(line + '\n' for line in before.splitlines() if line.startswith('#include')) + code
        if code.count('<CURSOR>') != 1:
            parser.error(f'{fixture["id"]} must contain exactly one cursor')
        derived.append({**fixture, 'code': code})

Path(args.output).parent.mkdir(parents=True, exist_ok=True)
Path(args.output).write_text(json.dumps(derived, ensure_ascii=False, indent=2), encoding='utf-8')
prefix = [len(f['code'].split('<CURSOR>')[0]) for f in derived]
suffix = [len(f['code'].split('<CURSOR>')[1]) for f in derived]
print(json.dumps(dict(fixtures=len(derived), prefix_chars=[min(prefix), max(prefix)], suffix_chars=[min(suffix), max(suffix)])))
