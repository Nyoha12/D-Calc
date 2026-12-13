"""Comparer le jeu aux cotes nominales et sous écarts de fabrication, sans lancer de calcul."""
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


CAPS = {'points': 'points', 'fits': 'ajustements sans cache',
        'trajectories': 'appels de trajectoire', 'steps': 'pas'}


def _parser():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--comparison', action='append', help='Comparaison préparée')
    source.add_argument('--inventory', action='append', help='Inventaire JSON ou YAML des dossiers')
    parser.add_argument('--grid', dest='grids', action='append', nargs=2, default=[],
                        metavar=('VARIANTE', 'GRILLE'), help='Répéter pour chaque grille préparée')
    parser.add_argument('--result', dest='results', action='append', nargs=3, default=[],
                        metavar=('VARIANTE', 'POINT', 'DOSSIER'), help='Répéter pour chaque calcul terminé')
    parser.add_argument('--attempt', dest='attempts', action='append', nargs=3, default=[],
                        metavar=('VARIANTE', 'POINT', 'DOSSIER'),
                        help='Dossier partiel clôturé à comptabiliser sans verdict de jeu')
    parser.add_argument('--retry-attempts', dest='retry_attempts', action='append_const', const=True,
                        help='Reproposer les points déjà tentés qui restent à examiner, sans effacer leur coût')
    parser.add_argument('--policy', choices=('complete', 'stop_on_violation'), action='append',
                        help='Tout prévoir ou différer les points restants en cas de violation obligatoire')
    parser.add_argument('--order', choices=('interleaved', 'grouped', 'focus'), action='append',
                        help='Alterner, terminer par variante ou prioriser après un tour nominal')
    for key, label in CAPS.items():
        parser.add_argument('--max-' + key, dest=key, action='append', type=int, metavar='N',
                            help=f"Plafond cumulé de {label}, dossiers relus inclus")
    parser.add_argument('--text', action='store_true', help='Afficher la synthèse en français')
    return parser


def main(argv=None):
    args = vars(_parser().parse_args(argv))
    text = args.pop('text')
    try:
        for field in ('comparison', 'inventory', 'policy', 'order', 'retry_attempts', *CAPS):
            if args[field] is None:
                del args[field]
            elif len(args[field]) == 1:
                args[field] = args[field][0]
            else:
                raise ValueError('Option répétée · ' + field.replace('_', '-'))
        caps = {k: args.pop(k) for k in CAPS if k in args}
        if caps:
            args['caps'] = caps
        if __name__ == '__main__' and 'numpy' not in sys.modules:
            for name in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
                os.environ[name] = '1'
        from didgeridoo_optimizer.pipeline import assembly_campaign as flow

        if (ENTRY != flow._ROOT / 'tools/assembly_campaign.py'
                or hashlib.sha256(ENTRY.read_bytes()).hexdigest() != ENTRY_SHA):
            raise ValueError('Point d’entrée copié ou modifié')
        if __name__ != '__main__':
            raise ValueError('Processus dédié requis via python -m tools.assembly_campaign')
        flow.played_search._limits()
        signal.alarm(175)
        result = flow.report(**args)
        print(flow.render(result) if text else json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0 if result['ok'] else 1
    except (Exception, KeyboardInterrupt) as exc:
        error = str(exc)[:1500] or type(exc).__name__
        print('Refus — ' + error if text else json.dumps(
            dict(ok=False, status='refused', error=error), ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
