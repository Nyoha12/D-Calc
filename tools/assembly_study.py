"""Contrôler le jeu par registre et les tolérances sur un assemblage préparé."""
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

    command('check', 'Vérifier hauteurs et dispersions avant calcul', 'prepared', 'study')
    report = command('report', 'Relire les preuves et les répétitions', 'prepared', 'study', 'result-dir')
    report.add_argument('--tolerance-prepared')
    report.add_argument('--tolerance-result-dir')
    command('attempts', 'Diagnostiquer une tentative incomplète', 'prepared', 'result-dir')
    prepare = command('tolerances', 'Préparer un audit de fabrication',
                      'config', 'assembly', 'request', 'tolerances')
    prepare.add_argument('--selected-dir')
    prepare.add_argument('--output-dir')
    prepare.add_argument('--dry-run', action='store_true')
    command('check-tolerances', 'Reconstituer la préparation de fabrication', 'prepared')
    command('sensitivity', 'Relire un audit de fabrication', 'prepared', 'result-dir')
    return parser


def main(argv=None):
    args = vars(_parser().parse_args(argv))
    operation = args.pop('operation')
    text = args.pop('text')
    try:
        if __name__ == '__main__' and 'numpy' not in sys.modules:
            for name in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
                os.environ[name] = '1'
        from didgeridoo_optimizer.pipeline import assembly_study as study

        if (ENTRY != study.played_search.ROOT / 'tools/assembly_study.py'
                or hashlib.sha256(ENTRY.read_bytes()).hexdigest() != ENTRY_SHA):
            raise ValueError('Point d’entrée copié ou modifié')
        if operation in ('report', 'attempts', 'sensitivity'):
            if __name__ != '__main__':
                raise ValueError('Lecture scientifique via python -m tools.assembly_study')
            study.played_search._limits()
            signal.alarm(175)
        if operation in ('tolerances', 'check-tolerances'):
            from didgeridoo_optimizer.pipeline import assembly_tolerances as tolerances

            action = tolerances.prepare_tolerance if operation == 'tolerances' else tolerances.check_tolerance
            render = tolerances.render_tolerance
        elif operation == 'attempts':
            from didgeridoo_optimizer.reporting.assembly_attempts import render_attempts

            action, render = study.read_attempted_program, render_attempts
        elif operation == 'sensitivity':
            from didgeridoo_optimizer.reporting.assembly_sensitivity import render_sensitivity

            action, render = study.read_audit, render_sensitivity
        else:
            action = study.read_study if operation == 'report' else study.check_study
            render = study.render_study
        result = action(**args)
        print(render(result) if text else json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0 if result['ok'] else 1
    except (Exception, KeyboardInterrupt) as exc:
        error = str(exc)[:1500] or type(exc).__name__
        print('Refus — ' + error if text else json.dumps(
            dict(ok=False, status='refused', error=error), ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
