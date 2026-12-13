"""Cross verified manufacturing grids with nominal, single-candidate studies.

The caller authenticates each export and result directory and checks their
association with the stock. This view receives those native returns in memory.
Its witnesses have two explicit scopes, never a claim about playing perturbed
instruments. A missing study is not a failed study.
"""
from __future__ import annotations

from fractions import Fraction
import math
import re

from ..nonlinear.passive_resonator import digest, json_copy
from ..optimization import assembly_repeats, assembly_robustness, played_intervals
from . import assembly_registers, study_progress


def _require(ok, reason):
    if not ok:
        raise ValueError('Comparaison incohérente · ' + reason)


def _same(actual, expected, reason):
    _require(digest(actual) == digest(expected), reason)


def _hash(value):
    return isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value)


def _margin(row, prefix):
    """Use the limiting native scalars. Rounded displays could introduce a false tie."""
    events = row[prefix + '_limiting']
    ratios = []
    for event in events:
        m, t = event['margin'], event['tolerance']
        _require(event['status'] == 'satisfied' and m >= 0 and t > 0
                 and all(type(v) in (float, int) and math.isfinite(v) for v in (m, t)), 'marge passive')
        ratio = Fraction(m) / Fraction(t)
        _same(float(ratio), event['normalized_margin'], 'limite passive')
        ratios.append(ratio)
    _require(len(set(ratios)) == 1, 'limite passive absente ou incohérente')
    _same(float(ratios[0]), row[prefix + '_margin'], 'marge de fabrication')
    return ratios[0]


def _grid(decision):
    rows = decision['candidates']
    _require(decision['schema'] == 'dcalc.assembly_robustness.v1' and _hash(decision['comparison_sha256'])
             and decision['execution_complete'] is True and decision['physical_validation'] is False
             and decision['continuous_robustness_certified'] is False and decision['global_optimum_proven'] is False
             and type(rows) is list and 1 <= len(rows) <= 16, 'campagne de fabrication complète requise')
    ids = [r['id'] for r in rows]
    _require(all(type(i) is str and i.strip() for i in ids) and len(ids) == len(set(ids)), 'identifiants')
    obligations = decision['obligations']
    _require(len({(o['projection'], o['criterion']) for o in obligations}) == len(obligations)
             and all(o['criterion'] == o['request']['id'] and o['request']['role'] == 'hard'
                     and type(o['passive_scope']) is bool for o in obligations), 'obligations de fabrication')
    unsupported = [o for o in obligations if not o['passive_scope']]
    nominal, worst = {}, {}
    for row in rows:
        status = row['passive_status']
        _require(_hash(row['manifest_sha256']) and _hash(row['plan_sha256'])
                 and status in ('satisfied', 'violated', 'unresolved')
                 and row['nominal_status'] in ('satisfied', 'violated', 'unresolved')
                 and (status == 'violated') == bool(row['counterexamples']), 'bilan de fabrication')
        expected = 'unresolved' if unsupported and status == 'satisfied' else status
        _require(row['status'] == expected, 'couverture des obligations sur grille')
        key = row['id']
        if row['nominal_status'] == 'satisfied':
            nominal[key] = _margin(row, 'nominal')
        if status == 'satisfied':
            worst[key] = _margin(row, 'worst')
            _require(key in nominal and not row['unresolved'] and worst[key] <= nominal[key],
                     'marges de fabrication')
    admitted = list(worst)
    _same(decision['nominal_best'], assembly_robustness._best(nominal), 'classement nominal')
    _same(decision['passive_best'], assembly_robustness._best(worst), 'classement sur grille')
    # Check every dominance relation on the exact native ratios, including ties.
    front = [b for b in admitted if not any(
        nominal[a] >= nominal[b] and worst[a] >= worst[b]
        and (nominal[a] > nominal[b] or worst[a] > worst[b]) for a in admitted)]
    _same(decision['pareto'], front, 'front passif')
    _same(decision['witnesses'], [r['id'] for r in rows if r['status'] == 'satisfied'], 'témoins de grille')
    return admitted, unsupported


def _point(item):
    return dict(binding=item['binding'], window=item['window'])


def _relations(study, row, groups):
    """Reuse the native in-memory checks, including a partial spread already too large."""
    links, definitions = assembly_repeats.repeat_declarations(
        study['repeats'], study['registers'], row['bindings'])
    values = played_intervals._frequencies(row, links)
    for spec, result in zip(definitions, groups, strict=True):
        points = result['points']
        _same([_point(p) for p in points], spec['points'], 'fenêtres de tenue')
        compiled = dict(spec, basis=result['basis'], points=[
            dict(_point(p), history=p['history'], start_step=p['start_step'], stop_step=p['stop_step'])
            for p in points])
        expected = assembly_repeats._evaluate(compiled, links, values, row['verified_scenarios'], row['units_complete'])
        _same(result, expected, 'tenue ou marge différente des fréquences')
    specs = [dict(id=r['id'], role=r['role'], ratio=r['target_fraction'], tolerance_cents=r['tolerance_cents'],
                  **{side: _point(r[side]) for side in ('from', 'to')}) for r in row['comparisons']]
    _same(row['comparisons'], played_intervals.compare_intervals(specs, row['bindings'], row),
          'intervalle ou marge différents des fréquences')
    return specs


def _pitches(study, row, reg):
    """No missing binding, change of register or reassignment across configurations."""
    labels = {item['binding']: item['register'] for item in study['registers']}
    remaining = {item['id']: item for item in row['bindings']}
    pitches = []
    for cid, config in reg['configurations'].items():
        _same(config['geometry'], row['configurations'].get(cid), 'géométrie du registre')
        for label, group in config['registers'].items():
            for proof in group['bindings']:
                key = proof['binding']
                link = remaining.pop(key)
                _same([cid, label, [w['window'] for w in proof['windows']], [w['row_index'] for w in proof['windows']]],
                      [link['configuration'], labels[key], link['windows'], link['row_indices']], 'liaison de jeu')
                # The native reader already checked the full template. Reuse its
                # window evaluator on this binding to check every displayed value.
                declared = {k: v for k, v in link.items()
                            if k not in ('row_indices', 'verified', 'status', 'blocking')}
                criterion = {k: declared[k] for k in ('id', 'windows', 'role', 'target', 'tolerance')}
                template = dict(criteria=[dict(criterion, observable='played_frequency')])
                expected = assembly_registers._binding(row, declared, link, dict(template=template), link['row_indices'])
                _same(proof, expected, 'preuve de registre ou fenêtre différente')
                pitches.append(dict(proof, configuration=cid, register=label))
    _require(not remaining, 'liaison absente des registres')
    return pitches


def _study(result, obligations):
    program, registers, repeats = result['program'], result['registers'], result['repeats']
    _require(result['schema'] == 'dcalc.assembly_study.report.v1'
             and result['study']['schema'] == 'dcalc.assembly_study.v1'
             and all(r['ok'] is True and r['status'] == 'complete' for r in (result, program))
             and all(r['physical_validation'] is False for r in (result, program, registers, repeats))
             and result['continuous_robustness_certified'] is False and 'manufacturing' not in result
             and registers['accessibility'] is None and repeats['independence_established'] is False
             and _hash(result['study_sha256']) and _hash(result['context_sha256'])
             and result['context_sha256'] == program['context_sha256'] == registers['context_sha256'],
             'étude nominale complète requise')
    _require(program['mode'] == 'search' and program['selection'] is None
             and program['termination'] in ('poll_exhausted', 'evaluation_only', 'candidate_budget',
                                            'descriptive_initials_only', 'feasible_witness_found',
                                            'assembly_witness_found'), 'programme nominal')
    row, = program['candidates']
    reg, = registers['candidates']
    rep, = repeats['candidates']
    decision, = result['decisions']
    snapshot, = result['progress']['candidates']
    _same([row['alternative'], row['variables_si'], result['progress']['costs']['at_maximum']['candidates']],
          ['nominal', [], 1], 'géométrie figée requise')
    static = [r for r in row['criteria'] if r['kind'] == 'static']
    if row['configurations']:
        _same([(pid, r['configuration'], r['id'], r['observable'])
               for pid, r in zip(row['static_projections'], static, strict=True) if r['role'] == 'hard'],
              [(o['projection'], o['configuration'], o['criterion'], o['request']['observable'])
               for o in obligations if o['request']['observable'] != 'played_frequency'], 'obligations statiques')
    else:
        _require(not row['units_complete'] and row['static_projections'] == [None] and len(static) == 1
                 and static[0]['id'] == 'native_geometry' and static[0]['status'] == 'violated', 'rejet mécanique')
    # A passive resonance is never a substitute for a requested played pitch.
    hard = {(o['projection'], o['criterion']): (o['configuration'], o['request']['target'], o['request']['tolerance'])
            for o in obligations if o['request']['observable'] == 'played_frequency'}
    links = [{k: b[k] for k in ('id', 'configuration', 'projection', 'criterion', 'scenario',
                                'role', 'target', 'tolerance', 'windows')} for b in row['bindings']]
    matched = [b for b in links if b['role'] == 'hard']
    _require(len(matched) == len(hard), 'nombre de hauteurs obligatoires')
    for b in matched:
        _same(hard.pop((b['projection'], b['criterion'])), (b['configuration'], b['target'], b['tolerance']),
              'cible de hauteur obligatoire')
    study = result['study']
    comparisons = _relations(study, row, rep['groups'])
    checks = study_progress._candidate(1, row, reg, rep, decision, program, registers['scenarios'],
                                       [(g['id'], g['role']) for g in study['repeats']],
                                       [(c['id'], c['role']) for c in comparisons])
    _same(checks, snapshot, 'bilan des obligations de jeu')
    native = row['conforming']
    passed = row['program_conforming']
    complete = decision['status'] == 'satisfied'
    _same([program['witness'], program['conforming'], program['program_witnesses'], program['program_conforming'],
           result['study_witnesses'], result['study_conforming'], result['progress']['first_native'],
           result['progress']['first_complete']],
          [1 if native else None, native, [1] if passed else [], passed, [1] if complete else [], complete,
           1 if native else None, 1 if complete else None], 'témoins du jeu nominal')
    policy = program.get('witness_policy')
    _require(policy in (None, 'program', 'study'), 'condition d’arrêt')
    if program['termination'] == 'feasible_witness_found':
        _require(policy is None and native, 'arrêt sans témoin natif')
    if policy == 'study':
        mandatory = {g['id']: g['status'] for g in rep['groups'] if g['role'] == 'hard'}
        _require(mandatory and row['mandatory_repeats'] == mandatory, 'tenues déterminant l’arrêt')
        _same([program['study_sha256'], program['study_witnesses'], program['study_conforming']],
              [result['study_sha256'], result['study_witnesses'], complete], 'étude liée à la recherche')
    should_stop = complete if policy == 'study' else passed if policy == 'program' else False
    _require((program['termination'] == 'assembly_witness_found') == should_stop, 'arrêt de l’étude')

    protocol = digest([result['study_sha256'], study, registers['scenarios'], links, comparisons,
                       program['intervals'], policy])
    ratios = [r for r in row['criteria'] if r['kind'] == 'played' and r['observable'] == 'frequency_ratio']
    mandatory = any(r['kind'] == 'played' and r['role'] == 'hard' for r in row['criteria']) or any(
        r['role'] == 'hard' for r in (*row['comparisons'], *rep['groups']))
    return protocol, dict(checks, mandatory_play=mandatory,
                          context_sha256=result['context_sha256'], study_sha256=result['study_sha256'],
                          pitches=_pitches(study, row, reg), repeats=rep['groups'],
                          comparisons=row['comparisons'], ratios=ratios)


def _compare(decision, studies):
    admitted, unsupported = _grid(decision)
    _require(type(studies) is dict and studies.keys() <= set(admitted), 'étude sans candidat admissible')
    rows, examined, witnesses = [], [], []
    contexts = set()
    reference = None
    for candidate in decision['candidates']:
        key = candidate['id']
        status = 'unexamined' if key in admitted else 'not_admitted'
        game = None
        if key in studies:
            protocol, game = _study(studies[key], decision['obligations'])
            if reference is None:
                reference = protocol
            _require(protocol == reference, 'protocoles de jeu différents')
            _require(game['context_sha256'] not in contexts, 'contexte de jeu réutilisé')
            contexts.add(game['context_sha256'])
            examined.append(key)
            status = game['status']
            if status == 'satisfied' and not game['mandatory_play']:
                status = 'descriptive'
            if status == 'satisfied':
                witnesses.append(key)
        rows.append(dict(id=key, status=status, fabrication=candidate, nominal_play=game,
                         play_on_grid='unresolved'))
    return dict(schema='dcalc.assembly_comparison.v1', comparison_sha256=decision['comparison_sha256'],
                candidates=rows, admitted=admitted, examined=examined, pending=[k for k in admitted if k not in studies],
                nominal_best=decision['nominal_best'], passive_best=decision['passive_best'], pareto=decision['pareto'],
                witnesses_nominal_play_and_passive_grid=witnesses, untested_on_grid=unsupported,
                uncovered=decision['uncovered'], physical_validation=False,
                continuous_robustness_certified=False, global_optimum_proven=False)


def compare(decision, studies):
    """Combine the direct returns of decide() and read_study() keyed by stock ID."""
    try:
        return json_copy(_compare(decision, studies))
    except (AttributeError, KeyError, TypeError, IndexError, ArithmeticError, RecursionError) as exc:
        raise ValueError('Grille de fabrication ou étude nominale incohérente') from exc


_LABEL = dict(satisfied='respecté', violated='en échec', unresolved='indéterminé',
              not_admitted='non admis', unexamined='non examiné', unsupported='non pris en charge',
              not_evaluated='non évalué', out_of_domain='hors domaine',
              conforming='conforme', descriptive='descriptif', fail='en échec', **{'pass': 'respecté'})


def _margins(game):
    for pitch in game['pitches']:
        detail = []
        for point in pitch['windows']:
            hz = f"{point['hz']:.8g} Hz" if point['hz'] is not None else 'indisponible'
            detail.append(f"{point['window']} {hz}")
        yield (f"  Hauteur simulée · {pitch['configuration']}/{pitch['register']} · cible "
               f"{pitch['target_hz']:.8g} Hz · " + ' · '.join(detail))
    for key, label in [('comparisons', 'Intervalle entre montages'), ('repeats', 'Tenue')]:
        for item in game[key]:
            margin = item['margin_cents']
            role = 'obligation' if item['role'] == 'hard' else 'observation'
            shown = f'{margin:+.6g} cents' if margin is not None else 'indéterminée'
            yield f"  {label} {item['id']} ({role}) · {_LABEL[item['status']]} · marge {shown}"
    for item in game['ratios']:
        margin = item['margin']
        shown = f"{margin:+.6g} {item['margin_unit']}" if margin is not None else 'indéterminée'
        yield f"  Rapport {item['scenario']}/{item['id']} · {_LABEL[item['status']]} · marge {shown}"


def render_comparison(value):
    """Read off the two scopes, including unexamined variants and inconclusive evidence."""
    def names(ids):
        return ', '.join(ids) or 'aucun'

    lines = ['Fabrication sur grille finie et jeu aux dimensions nominales',
             'Meilleur nominal passif · ' + names(value['nominal_best']),
             'Meilleure marge passive sur grille · ' + names(value['passive_best']),
             'Front non dominé passif · ' + names(value['pareto'])]
    for row in value['candidates']:
        grid, game = row['fabrication'], row['nominal_play']
        lines.append(f"{row['id']} · nominal passif {_LABEL[grid['nominal_status']]} "
                     f"· contrôle sur grille {_LABEL[grid['passive_status']]} · jeu nominal {_LABEL[row['status']]}")
        for event in grid['worst_limiting']:
            lines.append(f"  Marge passive limitante · {event['projection']}/{event['criterion']} "
                         f"· scénario {event['scenario']} · {event['margin']:+.9g} {event['margin_unit']}")
        for event in grid['counterexamples'] + grid['unresolved']:
            title = 'Contre-exemple' if event['status'] in ('violated', 'geometry_violated') else 'Indéterminé'
            detail = ''
            if event['status'] == 'violated':
                detail = (f" · valeur {event['value_si']:.9g} {event['unit_si']}"
                          f" · marge {event['margin']:+.9g} {event['margin_unit']}"
                          f" · tolérance {event['tolerance']:.9g} {event['margin_unit']}")
            elif event['reason']:
                detail = f" · {event['reason']}"
            lines.append(f"  {title} · {event['projection']}/{event['criterion'] or 'géométrie'} "
                         f"· scénario {event['scenario']}{detail}")
        if game is None:
            continue
        programme = 'conforme' if game['program_conforming'] else 'conformité non établie'
        lines.append(f"  Natif {_LABEL[game['native_status']]} · programme avec intervalles {programme}")
        if not game['mandatory_play']:
            lines.append('  Jeu en observation seule · aucun témoin de jeu ne peut être retenu.')
        lines.extend(_margins(game))
        for key, label in [('violations', 'Échecs'), ('unresolved', 'Inconnues'), ('observations', 'Observations')]:
            if game[key]:
                lines.append('  ' + label + ' · ' + ' · '.join(map(study_progress._describe, game[key])))
    successes = value['witnesses_nominal_play_and_passive_grid']
    rejected = [r['id'] for r in value['candidates'] if r['id'] in value['passive_best'] and r['status'] == 'violated']
    if rejected and successes:
        lines.append('En tête sur la grille passive mais en échec au jeu nominal · ' + names(rejected))
    lines.append('Témoins limités à la grille passive et au jeu nominal · ' + names(successes))
    lines.append('Admissibles restant à examiner au jeu nominal · ' + names(value['pending']))
    for item in value['untested_on_grid']:
        lines.append(f"Obligation non vérifiée sur grille · {item['projection']}/{item['criterion']} "
                     f"· {item['request']['observable']}")
    lines.extend('Portée non couverte · ' + name for name in value['uncovered'])
    lines.append('Le jeu sous écarts de fabrication reste inconnu. Aucune garantie entre les points, '
                 'aucune validation physique ni preuve d’accès au toot.')
    return '\n'.join(lines)
