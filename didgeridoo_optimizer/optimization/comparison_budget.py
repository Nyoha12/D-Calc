"""Coûts prescrits de programmes de jeu identiques sur assemblages figés.

Les plans proviennent de played_search.load_inputs. Le pilote de comparaison
vérifie les sources de chaque plan, les exports passifs et les déclarations
extérieures au JOB (dont les liaisons et l'étude en mode sans arrêt guidé).
Aucune lecture de résultat ou exécution de programme ici.
"""
from __future__ import annotations

from itertools import islice

from ..nonlinear.passive_resonator import digest
from .design_contract import identifier
from .played_budget import estimate_played_budget
from .played_search import validate_job


_MAX = 16
_COUNTS = ('candidates', 'scenarios', 'fits_no_cache', 'trajectories', 'steps')


def _protocol(plan):
    job, native = plan['job'], plan['native_plan']
    request = native['parent_request']
    context = native['calculation_context']
    alternatives = request.get('catalogue', [{'id': 'nominal', 'values': {}}])
    if (plan['schema'] != 'dcalc.played_search.plan.v1' or plan['kind'] != 'assembly'
            or job['input']['kind'] != 'assembly' or plan['unsupported'] != [] or validate_job(job)
            or 'starts' in plan or 'coupled_directions' in plan
            or plan['variables'] != [] or plan['initial'] != []
            or request['variables'] != [] or request.get('derived', []) != []
            or native['degrees_of_freedom'] != 0 or native['derived_count'] != 0
            or context['variables'] != [] or context['derived'] != []
            or len(alternatives) != 1 or alternatives[0]['values'] or alternatives[0].get('orientations')
            or plan['alternatives'] != [alternatives[0]['id']]
            or native['alternatives'] != plan['alternatives']):
        raise ValueError('Un assemblage figé sans changement de cote par JOB est requis')
    stock = digest(native['assembly'])
    if (digest({k: v for k, v in plan.items() if k != 'context_sha256'}) != plan['context_sha256']
            or digest(request) != native['parent_sha256'] or digest(context['request']) != digest(request)
            or any(digest(other) != stock for other in (native['lock_mask'], context['assembly'], context['lock_mask']))
            or plan['configurations'] != list(native['assembly']['configurations'])
            or {s['configuration'] for s in plan['scenarios']} != set(plan['configurations'])):
        raise ValueError('Plan de jeu ou déclarations incohérents')

    # Stock, mesh bounds and local paths vary. The manifest also identifies
    # the stock. Keep the actual stopping policy, the content of each compiled
    # template, the complete static request and the effective model options.
    settings = {k: job[k] for k in ('schema', 'fit', 'search', 'scope', 'budgets')}
    policy = {k: v for k, v in job.get('metadata', {}).items() if k != 'assembly_play_sha256'}
    inputs = {k: source['sha256'] for k, source in plan['inputs'].items()
              if k not in ('assembly', 'assembly_links', 'job')}
    scenarios = []
    for declared, scenario in zip(job['scenarios'], plan['scenarios'], strict=True):
        expected = {k: v for k, v in declared.items() if k != 'template'}
        details = {k: v for k, v in scenario.items() if k not in ('template', 'source', 'validation_context')}
        if (digest(details) != digest(expected)
                or inputs['template_' + declared['id']] != scenario['source']['sha256']):
            raise ValueError('Scénario de jeu différent de sa déclaration')
        scenarios.append(dict(details, template=scenario['template']))
    static = {k: native[k] for k in ('criteria', 'budgets', 'coverage', 'effective_models')}
    environment = {k: context[k] for k in ('config', 'materials', 'effective_models', 'criteria', 'versions')}
    protocol = dict(settings=settings, policy=policy, inputs=inputs, scenarios=scenarios,
                    configurations=plan['configurations'], fit_effective=plan['fit_effective'],
                    request=request, static=static, environment=environment)
    return digest(protocol), stock


def _estimate(plans, examined):
    if not isinstance(plans, dict) or not 1 <= len(plans) <= _MAX:
        raise ValueError('De 1 à 16 variantes sont requises')
    if isinstance(examined, (str, bytes)):
        raise ValueError('Liste d’identifiants examinés requise')
    ids = list(islice(examined, _MAX + 1))
    if (len(ids) > len(plans) or any(type(i) is not str or i not in plans for i in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError('Variante examinée inconnue ou répétée')
    per_candidate, seen = {}, set()
    protocol = None
    for key, plan in plans.items():
        identifier(key, 'variante')
        current, stock = _protocol(plan)
        if protocol is not None and current != protocol:
            raise ValueError(f'Protocole de jeu différent pour {key}')
        if stock in seen:
            raise ValueError('Même assemblage figé sous plusieurs identifiants')
        seen.add(stock)
        protocol = current
        per_candidate[key] = estimate_played_budget(plan)

    def totals(keys):
        return {k: sum(per_candidate[i]['at_maximum'][k] for i in keys) for k in _COUNTS}

    # Wall and output limits apply independently to each job. Never add
    # per-child wall ceilings or memory limits across serial jobs.
    limits = next(iter(per_candidate.values()))['limits']

    def ceilings(keys):
        return {k: limits[k] * len(keys) for k in ('seconds', 'output_mib')}

    pending = [i for i in plans if i not in ids]
    return dict(protocol_sha256=protocol, per_candidate=per_candidate,
                examined=[i for i in plans if i in ids], pending=pending,
                at_maximum=totals(plans), remaining=totals(pending),
                insufficient_for_one={i: list(v['insufficient_for_one']) for i, v in per_candidate.items()
                                      if v['insufficient_for_one']},
                limits_per_job=dict(limits), totals_of_limits=ceilings(plans), remaining_limits=ceilings(pending),
                assumptions=[
                    'Passages complets prescrits au nominal, sans cache ni rejet statique préalable.',
                    'Les scénarios sont comptés par variante et les trajectoires en appels.',
                    'Chaque JOB conserve ses propres plafonds. Aucun transfert de quota entre variantes.',
                    'Les sommes de plafonds ne prédisent ni la durée ni le stockage effectif.',
                    'Les coûts restants concernent les variantes sans résultat relu, sans déduire de consommation réelle.',
                ])


def estimate(plans, *, examined=()):
    """Comparer des plans natifs admis et compter les passages restant à examiner."""
    try:
        return _estimate(plans, examined)
    except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError, RecursionError) as exc:
        raise ValueError('Plan ou inventaire de comparaison incomplet') from exc


def render_budget(value):
    """Séparer le travail prescrit des limites indépendantes de chaque calcul."""
    def counts(row):
        return (f"{row['scenarios']} scénario(s) · {row['fits_no_cache']} ajustement(s) sans cache · "
                f"{row['trajectories']} appel(s) de trajectoire · {row['steps']} pas prescrits")

    lines = ['Budget de jeu au nominal']
    labels = {'fits': 'ajustements', 'trajectories': 'appels de trajectoire', 'steps': 'pas'}
    for key, item in value['per_candidate'].items():
        status = 'résultat relu' if key in value['examined'] else 'à examiner'
        lines.append(f"{key} · {status} · {counts(item['at_maximum'])}")
        missing = value['insufficient_for_one'].get(key)
        if missing:
            lines.append('  Quotas insuffisants pour un passage complet sans cache — '
                         + ', '.join(labels[k] for k in missing))
    limits = value['limits_per_job']
    lines.append(f"Plafonds par JOB · {limits['seconds']} s · {limits['output_mib']} Mio de sortie · "
                 f"{limits['memory_mib']} Mio de mémoire · {limits['child_seconds']} s par processus enfant")
    for title, key, sums in (('Ensemble', 'at_maximum', 'totals_of_limits'),
                             ('Reste à examiner', 'remaining', 'remaining_limits')):
        row, cap = value[key], value[sums]
        lines.append(f"{title} · {row['candidates']} variante(s) · {counts(row)}")
        lines.append(f"  Somme des plafonds · {cap['seconds']} s · {cap['output_mib']} Mio de sortie")
    lines.extend(value['assumptions'])
    return '\n'.join(lines)
