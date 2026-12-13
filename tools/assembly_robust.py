"""Comparer les réglages d’un assemblage face aux écarts de fabrication."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import sys


ENTRY = Path(__file__).resolve()
ENTRY_SHA = hashlib.sha256(ENTRY.read_bytes()).hexdigest()


def _parser():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest='operation', required=True)

    def command(name, help_text, *required):
        item = commands.add_parser(name, help=help_text, allow_abbrev=False)
        item.add_argument('--text', action='store_true', help='Afficher la synthèse en français')
        for field in required:
            item.add_argument('--' + field, required=True)
        return item

    prepare = command('prepare', 'Vérifier et préparer les variantes',
                      'config', 'assembly', 'request', 'tolerances', 'search')
    prepare.add_argument('--selected-dir')
    prepare.add_argument('--output-dir')
    prepare.add_argument('--dry-run', action='store_true')
    command('check', 'Reconstituer la campagne avant calcul', 'prepared')
    run = command('run', 'Examiner les variantes dans l’ordre déclaré', 'prepared', 'output-dir')
    run.add_argument('--limit', type=int, help='Nombre maximal de nouveaux candidats')
    run.add_argument('--resume', action='store_true', help='Reprendre après les audits confirmés')
    command('report', 'Comparer les preuves de fabrication', 'prepared', 'result-dir')
    command('export', 'Figer une variante admissible sur la grille passive',
            'prepared', 'result-dir', 'candidate', 'output-dir')
    verify = command('verify', 'Reconstituer l’export et relire un contrôle supplémentaire',
                     'prepared', 'result-dir', 'candidate', 'export-dir')
    verify.add_argument('--audit-prepared')
    verify.add_argument('--audit-result-dir')
    return parser


def main(argv=None):
    args = vars(_parser().parse_args(argv))
    operation = args.pop('operation')
    text = args.pop('text')
    try:
        if __name__ == '__main__' and 'numpy' not in sys.modules:
            for name in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
                os.environ[name] = '1'
        from didgeridoo_optimizer.pipeline import assembly_robust as robust

        if (ENTRY != robust._ROOT / 'tools/assembly_robust.py'
                or hashlib.sha256(ENTRY.read_bytes()).hexdigest() != ENTRY_SHA):
            raise ValueError('Point d’entrée copié ou modifié')
        if __name__ != '__main__':
            raise ValueError('Processus dédié requis via python -m tools.assembly_robust')
        robust.audit.child_limits()
        # run() uses the native public wall timer for each supervised worker.
        if operation != 'run':
            signal.alarm(175)
        result = getattr(robust, operation)(**args)
        print(robust.render(result) if text else json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0 if result['ok'] else 1
    except (Exception, KeyboardInterrupt) as exc:
        error = str(exc)[:1500] or type(exc).__name__
        print('Refus — ' + error if text else json.dumps(
            dict(ok=False, status='refused', error=error), ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
