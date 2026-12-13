"""Préparer et comparer le jeu sur une sélection vérifiée de fabrication."""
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

    prepare = command('prepare', 'Préparer toutes les variantes admises sans simuler le jeu',
                      'passive-prepared', 'passive-results', 'program', 'study')
    prepare.add_argument('--output-dir')
    prepare.add_argument('--dry-run', action='store_true')
    command('check', 'Reconstituer la comparaison et son budget', 'prepared')
    command('run', 'Lancer le calcul de jeu sur une seule variante', 'prepared', 'candidate', 'output-dir')
    report = command('report', 'Relire les calculs de jeu disponibles et comparer les variantes', 'prepared')
    report.add_argument('--result', dest='results', action='append', nargs=2, default=[],
                        metavar=('VARIANTE', 'DOSSIER'), help='Répéter pour chaque calcul terminé')
    return parser


def main(argv=None):
    args = vars(_parser().parse_args(argv))
    operation = args.pop('operation')
    text = args.pop('text')
    try:
        if __name__ == '__main__' and 'numpy' not in sys.modules:
            for name in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
                os.environ[name] = '1'
        from didgeridoo_optimizer.pipeline import assembly_comparison as flow

        if (ENTRY != flow._ROOT / 'tools/assembly_comparison.py'
                or hashlib.sha256(ENTRY.read_bytes()).hexdigest() != ENTRY_SHA):
            raise ValueError('Point d’entrée copié ou modifié')
        if __name__ != '__main__':
            raise ValueError('Processus dédié requis via python -m tools.assembly_comparison')
        if operation != 'run':
            flow.played_search._limits()
            signal.alarm(175)
        result = getattr(flow, operation)(**args)
        print(flow.render(result) if text else json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0 if result['ok'] else 1
    except (Exception, KeyboardInterrupt) as exc:
        error = str(exc)[:1500] or type(exc).__name__
        print('Refus — ' + error if text else json.dumps(
            dict(ok=False, status='refused', error=error), ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
