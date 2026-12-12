# POSITION-INTERVALS-01 — intervalles joués entre positions

Une coulisse donne 70 Hz puis 104,5 Hz. Les deux notes sont à moins de 1 Hz
de leurs cibles (70 et 105 Hz), mais leur quinte est trop basse d’environ
8,26 cents. La carte des positions est conforme ; ajouter une quinte
obligatoire à 5 cents près la fait échouer.

Depuis la racine, avec une demande et ses ancrages de confiance
[CONFIGURATION-EVIDENCE-01](CONFIGURATION_EVIDENCE_01.md) :

```sh
python -B -m tools.position_intervals --request demande.json --anchors ancrages.json --reuse-sources --position longue --position courte --target courte ton 105Hz 1Hz --target courte aigu 2/1@d 5c --interval quinte longue courte ton 3/2 5c hard --interval tierce longue courte aigu 6/5 0.01r optional
```

Pour chercher les positions qui satisfont les notes, les toots et les
intervalles demandés, voir [POSITION-SEARCH-01](POSITION_SEARCH_01.md).

## Saisir une relation

Les options et obligations de [POSITION-TARGETS-01](POSITION_TARGETS_01.md)
(T17) restent applicables, y compris les cibles héritées, le consentement
`--reuse-sources` et le diapason `--a4-hz` si une note est saisie. Ajouter au
moins un `--interval ID DEPART ARRIVEE EXIGENCE CIBLE TOLERANCE PRIORITE`.

- Départ et arrivée sont deux positions distinctes du plan. Identifiants
  exacts, casse comprise. Un ID d’intervalle ou un triplet orienté
  (départ, arrivée, exigence) ne peut apparaître qu’une fois. L’aller et
  le retour sont deux relations distinctes.
- L’exigence commune est un `requirement_id` de type `played_frequency` ou
  `frequency_ratio`. Elle conserve registre, modèle, protocole, politique
  et niveau de preuve. Une relation `hard` exige une ligne elle-même
  obligatoire. `optional` reste visible, sans effet sur le verdict.
- Cible : fraction positive d’entiers (`3/2`, `2/3` pour descendre) ou
  cents non négatifs (`700c`, `0c` pour l’unisson), sans `@fenêtre`.
  La tolérance est non négative, en cents (`5c`) ou en écart absolu de
  rapport (`0.01r`). Les conversions utilisent la grammaire numérique de
  [MUSICAL-REQUEST-01](MUSICAL_REQUEST_01.md) (T15).

## Lire le verdict

Une seule évaluation T17 lit les sources ancrées. Chaque extrémité exige
une ligne `pass` avec affectation unique. La fréquence en Hz provient
exclusivement de `position_report.observations[selected.observation].value`.
Pour un toot relatif, c’est donc le **toot joué** et non sa cible, son
drone ou son rapport au drone local. Aucun choix dans les autres options.

Pour un même candidat ou assemblage et un même scénario, soit
**R = fréquence d’arrivée / fréquence de départ**, sans réduction à l’octave.
On compare directement R aux bornes inclusives, sans epsilon ni arrondi de
décision. Si T est la cible convertie en rapport et d la tolérance :

| Saisie | Borne basse | Borne haute |
| --- | --- | --- |
| Tolérance en rapport | T − d | T + d |
| Fraction et tolérance en cents | T × 2^(−d/1200) | T × 2^(d/1200) |
| Cible C et tolérance en cents | 2^((C−d)/1200) | 2^((C+d)/1200) |

Écart signé : R − T ou 1200 log₂(R/T) en cents. Marge : d moins la valeur
absolue de l’écart. À la cible, l’écart est nul. Ailleurs, sur une borne
représentable, la marge vaut zéro ; en cas de perte de précision près d’une
borne, la distance à celle-ci donne le signe de la marge. Une borne supérieure
dépassant la plage des flottants est représentée par `null` : toutes les
fréquences admises par T13 donnent alors des rapports inférieurs.

- Deux extrémités établies et sans conflit donnent `pass` ou `fail`.
  Sinon la relation est `unresolved` : extrémité non établie, y compris
  une ligne hors tolérance, ou supports qui se chevauchent sur un même
  signal entre positions, références drone sélectionnées comprises.
  Deux supports adjacents sont disjoints.
- Toutes les positions T17 et toutes les relations obligatoires doivent
  être conformes dans **tous** les scénarios du même candidat. Une violation
  obligatoire suffit pour `fail`, même si une autre obligation reste
  inconnue. Sinon, toute obligation non établie donne `unresolved`.
  Les positions ou scénarios ne se compensent pas. Une seule position
  sur un instrument fixe ne permet pas de définir une relation.
- Le verdict global est `pass` si un candidat convient, `fail` si tous
  échouent et `unresolved` sinon. Sélection unique seulement si un seul
  candidat convient et **tous les autres échouent** : un concurrent
  indéterminé interdit la sélection. Aucun classement.
- Les positions sont discrètes : aucune déduction sur la continuité, les
  transitions, l’accès au jeu ou le timbre. Aucun calcul acoustique.

## Exemple complet sur données synthétiques

Bloc Python autonome à copier depuis la racine du dépôt. Toutes les pièces
sont fictives et temporaires ; aucune nouvelle mesure n’est nécessaire.

```python
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from tools.configuration_evidence import digest
from tools.musical_request import prepare

request = prepare(
    design="adjustable", candidates=[("A", "longue", "courte")],
    scenarios=["s"], quantifier="shared", policy="p", model="m", protocol="pr",
    level="declared", base_sha="1"*40, base_tree="2"*40,
    targets=[("ton", "drone", "d", "70Hz", "1Hz", "hard"),
             ("aigu", "toot", "t", "5/2@d", "5c", "hard")],
)["request"]
prefix = "dcalc.configuration_evidence."

def point(config, register, window, start, hz):
    return dict(kind="played_frequency", unit="Hz", value=hz, status="observed",
                provenance="inferred", register_id=register, window_or_path_id=window,
                signal_id=digest(["signal fictif", config]), start=start, stop=start+100,
                artifact_sha256=digest([config, window, hz]))

with TemporaryDirectory() as folder:
    root = Path(folder).resolve()
    sources = []
    for config, drone, toot in [("longue", 70, 175), ("courte", 104.5, 209)]:
        scope = dict(candidate_or_assembly_id="A", configuration_id=config, scenario_id="s",
                     control_policy_id="p", model_id="m", protocol_id="pr", evidence_level="declared")
        table = dict(schema=prefix+"table.v1", producer_sha="3"*40, scope=scope,
                     observations=[point(config, "drone", "d", 0, drone),
                                   point(config, "toot", "t", 100, toot)])
        path = root / (config+".json")
        raw = json.dumps(table).encode()
        path.write_bytes(raw)
        sources.append(dict(kind="table", scope=scope, producer_sha=table["producer_sha"],
                            path=str(path), sha256=sha256(raw).hexdigest()))
    anchors = dict(schema=prefix+"anchors.v1", request_sha256=digest(request), sources=sources)
    (root/"demande.json").write_text(json.dumps(request), encoding="utf8")
    (root/"ancrages.json").write_text(json.dumps(anchors), encoding="utf8")
    command = [sys.executable, "-B", "-m", "tools.position_intervals",
               "--request", str(root/"demande.json"), "--anchors", str(root/"ancrages.json"),
               "--reuse-sources", "--position", "longue", "--position", "courte",
               "--target", "courte", "ton", "105Hz", "1Hz",
               "--target", "courte", "aigu", "2/1@d", "5c",
               "--interval", "quinte", "longue", "courte", "ton", "3/2", "5c", "hard",
               "--interval", "tierce", "longue", "courte", "aigu", "6/5", "0.01r", "optional"]
    subprocess.run(command, check=True)
    result = json.loads(subprocess.check_output([*command, "--json"]))
    assert result["position_report"]["status"] == "pass"
    assert result["status"] == "fail" and result["selection"] is None
    quinte, tierce = result["candidates"][0]["scenarios"][0]["intervals"]
    assert quinte["status"] == "fail" and tierce["status"] == "pass"
```

Le toot passe de 175 à 209 Hz. L’écart à 6/5 vaut environ −0,00571 en
rapport : cette tierce facultative est conforme. Elle ne compense pas la
quinte obligatoire hors tolérance. Dans les deux positions, les rapports
locaux des toots aux drones valent exactement 5/2 et 2.

## API et rapport JSON v1

```python
from tools.position_intervals import evaluate_intervals, render_intervals

# Avec la demande, les ancrages et les sources accessibles :
result = evaluate_intervals(
    request, anchors, positions=["longue", "courte"], reuse_sources=True,
    targets=[("courte", "ton", "105Hz", "1Hz"), ("courte", "aigu", "2/1@d", "5c")],
    intervals=[("quinte", "longue", "courte", "ton", "3/2", "5c", "hard"),
               ("tierce", "longue", "courte", "aigu", "6/5", "0.01r", "optional")],
)
print(render_intervals(result))
```

Python standard. Listes ou tuples ; `targets=()`, `a4_hz=None` par défaut.
`reuse_sources` doit être le booléen `True`. Aucun rapport préétabli en
entrée. Un refus lève `ValueError`, dont `EvidenceError` pour les ancrages
ou preuves. Rendu français sans relecture par défaut ou avec `--text`.

`--json` donne `dcalc.position_intervals.report.v1` :

- `position_report` est le rapport T17 intégral, avec ses propres décisions
  et ses empreintes ; `position_report_sha256` est son `digest` canonique
  T13. Aucun chemin d’archive ou reçu natif n’est ajouté.
- `plan` contient `position_plan_sha256` (empreinte du plan T17) et la liste
  ordonnée `intervals` avec identifiants, sens, exigence, priorité, saisie,
  conversion et bornes. `plan_sha256` est le `digest` T13 de `plan`.
- Chaque élément de `candidates` donne `position_status` (positions seules),
  `status` (verdict combiné) et `scenarios` avec ces deux états et les
  `intervals`. Chaque relation donne les deux extrémités (`departure`,
  `arrival` : position, statut, motif, indices d’observation et de référence
  à partir de zéro, fréquence en Hz), `status`, `reason`, `ratio`, `error`,
  `margin` et leur unité `margin_unit` (`cent` ou `1`). Le rapport observé,
  l’écart et la marge sont nuls au sens JSON (`null`) si le motif est
  `endpoint_not_established` ou `overlap`.
- À la racine, `status`, `unknown_competitors` et `selection` sont recalculés
  sur le verdict combiné.

## Budgets et codes de sortie

2 à 32 positions, jusqu’à 64 remplacements et 1 à 64 relations (sept
textes de 512 caractères maximum chacune). Les limites T13 et T17 restent
applicables. 4 096 lignes cumulées au maximum : lignes de la référence et
de la carte, positions manquantes incluses, plus candidats × scénarios ×
relations, facultatives comprises. 1 Mio par fichier de demande ou
d’ancrages et par document canonique d’entrée ; rapport JSON canonique
et sortie demandée strictement inférieurs à 8 Mio chacun, saut de ligne compris.

Code 0 : rapport complet, y compris pour un échec ou un verdict indéterminé.
Code 2 : syntaxe, demande, plan, conversion ou quota de lignes ou de sortie
refusés. Code 3 : lecture JSON, ancrages ou preuves refusés.
Aucune sortie partielle en cas de refus.
