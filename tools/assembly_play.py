"""Préparer, vérifier ou relire un programme de jeu sur une géométrie commune."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import sys
from pathlib import Path


ENTRY = Path(__file__).resolve()
ENTRY_SHA = hashlib.sha256(ENTRY.read_bytes()).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='operation', required=True)
    prepare = commands.add_parser('prepare', help='Compiler et contrôler le programme')
    check = commands.add_parser('check', help='Reconstruire et contrôler les déclarations')
    run = commands.add_parser('run', help='Contrôler puis lancer explicitement le calcul natif')
    run.add_argument('--output-dir', required=True)
    report = commands.add_parser('report', help='Relire le résultat scientifique et les intervalles')
    for command in (prepare, check, run, report):
        command.add_argument('--text', action='store_true', help='Afficher la synthèse en français')
    for name in ('config', 'assembly', 'request', 'program'):
        prepare.add_argument('--' + name, required=True)
    prepare.add_argument('--selected-dir')
    prepare.add_argument('--output-dir')
    prepare.add_argument('--dry-run', action='store_true')
    for command in (check, run, report):
        command.add_argument('--prepared', required=True)
    report.add_argument('--result-dir', required=True)
    args = vars(parser.parse_args(argv))
    operation = args.pop('operation')
    text = args.pop('text')
    try:
        if __name__ == '__main__' and 'numpy' not in sys.modules:
            for name in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
                os.environ[name] = '1'
        from didgeridoo_optimizer.pipeline import assembly_play

        if (ENTRY != assembly_play.played_search.ROOT / 'tools/assembly_play.py'
                or hashlib.sha256(ENTRY.read_bytes()).hexdigest() != ENTRY_SHA):
            raise ValueError('Point d’entrée copié ou modifié')
        if operation == 'prepare':
            result = assembly_play.prepare(**args)
        elif operation == 'check':
            result = assembly_play.check(**args)
        elif operation == 'run':
            result = assembly_play.execute(**args)
        else:
            if __name__ != '__main__':
                raise ValueError('Relire depuis python -m tools.assembly_play report')
            from didgeridoo_optimizer.pipeline.played_search import _limits

            _limits()
            signal.alarm(175)
            result = assembly_play.read_program(**args)
        print(assembly_play.render(result) if text else json.dumps(
            result, ensure_ascii=False, allow_nan=False))
        return 0 if result['ok'] else 1
    except (Exception, KeyboardInterrupt) as exc:
        error = str(exc)[:1500] or type(exc).__name__
        print('Refus — ' + error if text else json.dumps(
            dict(ok=False, status='refused', error=error), ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
