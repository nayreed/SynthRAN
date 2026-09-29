#!/usr/bin/env python3
"""Reject reintroduction of retired campaign imports, entrypoints and assets."""
from pathlib import Path
import ast
import subprocess

ROOT = Path(__file__).resolve().parents[1]
RETIRED = ('Experiments/', 'experiment.sh', 'synthran/experiments.py',
           'synthran/experiment_runtime/', 'synthran/experiment_environment.py')
HISTORY = {
    'docs/roadmap/experiment-retirement-gate0.md',
    'docs/roadmap/experiment-retirement-gate0-inventory.yml',
    'docs/roadmap/experiment-retirement-function-audit.md',
    'docs/roadmap/experiment-retirement.md',
}


def check(root=ROOT):
    failures=[]
    for relative in RETIRED:
        if (root/relative).exists(): failures.append('retired product exists: '+relative)
    files = subprocess.run(['git','ls-files','--cached','--others','--exclude-standard'],cwd=root,
                           text=True,capture_output=True,check=True).stdout.splitlines()
    for relative in set(files):
        source=root/relative
        if not source.is_file() or relative in HISTORY or relative=='tools/check_retirement.py': continue
        if source.suffix not in {'.py','.yml','.yaml','.toml','.md','.sh','.cff'}: continue
        text=source.read_text()
        forbidden=(*RETIRED,'synthran.experiments','synthran.experiment_runtime','synthran.experiment_environment','from Experiments','import Experiments')
        for marker in forbidden:
            if marker in text: failures.append(f'{relative}: retired dependency {marker}')
    if failures: raise ValueError('\n'.join(failures))
    print('Retired campaign surface: zero active reachability')


if __name__=='__main__': check()
