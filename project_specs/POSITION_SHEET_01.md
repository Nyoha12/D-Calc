# POSITION-SHEET-01 — lire les réglages de chaque instrument

Quelle position choisir pour chaque rôle ? Le toot est-il juste par
rapport au bourdon local ? Combien reste-t-il de marge sur le réglage
retenu ? La fiche présente les résultats de [la recherche](POSITION_SEARCH_01.md)
et du [classement](POSITION_PRIORITIES_01.md) pour chaque instrument fixe,
coulisse ou assemblage de kit, dans les scénarios demandés.

Pour la lecture courte et les cotes à tracer, ajouter `--workshop` :
[repères d’atelier](POSITION_MARKS_01.md).

Depuis la racine du dépôt, avec une demande T13 et ses ancrages :

```sh
python -B -m tools.position_sheet --request demande.json --anchors ancrages.json --reuse-sources --slot bas --slot haut --lock haut r --target haut ton Ré2 1Hz --a4-hz 440 --interval pas bas haut aigu 37/35 0c optional --prefer 0 bas ton --prefer-interval 1 pas
```

Ici, on impose la position `r` pour le rôle haut. Le bourdon visé en haut
devient Ré2 (A4 = 440 Hz). Dans les affectations conformes, on privilégie
la justesse du bourdon du bas, puis celle de l’intervalle entre toots.
Toutes les options de T20 sont disponibles. Le texte en français est la
sortie par défaut (`--text`) ; choisir `--json` pour les détails complets.

## Du verdict au réglage

1. Lire la **faisabilité**, puis le **classement**. Une solution peut
   respecter toutes les obligations sans être la meilleure. Seul un
   candidat seul en tête d’un classement démontré est recommandé.
   Plusieurs affectations peuvent être optimales pour ce candidat.
2. Repérer le candidat en tête, puis l’affectation par visite. Avec
   `shared`, garder ensemble tous les rôles d’une même visite, valable
   partout. Avec `per_scenario`, choisir un exemple complet par scénario
   du **même candidat**. Un aperçu donne le premier exemple de chaque
   scénario avant les détails. Les nombres d’ex æquo locaux se multiplient ;
   les exemples ne matérialisent pas leurs combinaisons.
3. Vérifier la position et le verrou de chaque rôle, les écarts et les
   marges. Un écart positif indique une valeur au-dessus de la cible.
   Une marge négative est un dépassement de la tolérance. Un objectif
   facultatif peut échouer sans invalider la visite.

| Situation | Lecture de la fiche |
| --- | --- |
| Classement démontré | Meilleures visites observées de chaque candidat classable, avec le nombre exact de solutions à ce niveau. L’ordre déclaré départage seulement la présentation. |
| Classement indéterminé | Les meilleurs observés sont provisoires. Vérifier le budget, les affectations ou concurrents indéterminés et les préférences non calculables. |
| Sans préférence ou sans score complet pour un candidat conforme | Témoins de faisabilité de T19 pour tous ses scénarios, sans y mêler de minima locaux. |
| Candidat non conforme ou de faisabilité indéterminée | Motif d’absence de témoin complet, sans carte partielle. |

Chaque groupe montre au plus deux exemples. Les rangs les plus petits
passent d’abord ; les écarts absolus en cents sont comparés du pire au
meilleur scénario, sans compensation. La fiche conserve le premier rang
qui départage les deux premiers groupes de candidats, s’il existe.
Le budget limite les visites de [T19](POSITION_SEARCH_01.md) ; les
meilleurs réglages peuvent apparaître après ses deux premiers témoins.

### Lire une ligne

- Le rôle porte sa propre exigence **effective**. Une saisie musicale
  remplacée est rappelée avec sa tolérance. La demande T13 héritée
  conserve ses valeurs numériques ; aucun nom de note n’est deviné.
- Une fréquence jouée se lit en Hz. Pour un toot relatif, lire la
  fréquence jouée du toot et celle du bourdon, puis leur rapport.
  L’[intervalle](POSITION_INTERVALS_01.md) dirigé entre deux positions
  divise les **Hz joués à l’arrivée** par les **Hz joués au départ**,
  même si les deux exigences locales sont des rapports.
- Écart et marge sont exprimés dans l’unité de tolérance. Pour une
  exigence locale, écart = valeur − cible, ou 1 200 × log₂(valeur / cible)
  en cents ; la marge provient de [T13](CONFIGURATION_EVIDENCE_01.md).
  Pour un intervalle, les bornes inclusives, l’écart et la marge sont
  ceux de T18. Le signe ≈ indique un arrondi d’affichage à huit chiffres
  significatifs ; les nombres du rapport ne sont pas arrondis.
- Une observation non établie n’a pas de valeur retenue. Une violation
  facultative documentée conserve ses chiffres. Les indices d’observation
  et de source commencent à zéro. Les autres axes (fabrication,
  accessibilité, timbre…) gardent chacun leur unité et leurs preuves.

Ces positions sont discrètes. La hauteur jouée ne suffit pas à démontrer
une transition, la continuité d’une coulisse, l’accès au toot ou le timbre.

## Exemple public autonome

Lancer ce bloc Python depuis la racine du dépôt. Les données,
empreintes de base et sources sont fictives. Les quatre positions
d’une coulisse donnent les fréquences suivantes en Hz :

| Position | Bourdon | Toot |
| --- | ---: | ---: |
| x | 69 | 174 |
| y | 71 | 175 |
| z | 70 | 175 |
| r | 74 | 185 |

Le verrou réserve r au haut. En bas, x et y sont déjà conformes,
mais z est seul exactement à 70 Hz. La troisième visite donne donc le
choix démontré : **bas → z ; haut → r**. Les deux rapports locaux sont
égaux à 2,5. L’intervalle entre toots vaut 185/175 = 37/35.

```python
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from tools.configuration_evidence import digest
from tools.musical_request import prepare
from tools.position_sheet import build_sheet, render_sheet

request = prepare(
    design="adjustable", candidates=[("A", "x", "y", "z", "r")],
    scenarios=["s"], quantifier="shared", policy="p", model="m",
    protocol="pr", level="declared", base_sha="1"*40, base_tree="2"*40,
    targets=[("ton", "drone", "d", "70Hz", "1Hz", "hard"),
             ("aigu", "toot", "t", "5/2@d", "0.1r", "hard")],
)["request"]
prefix = "dcalc.configuration_evidence."

def point(scope, register, window, start, hz):
    return dict(kind="played_frequency", unit="Hz", value=hz, status="observed",
                provenance="inferred", register_id=register, window_or_path_id=window,
                signal_id=digest(["signal fictif", scope]), start=start, stop=start+100,
                artifact_sha256=digest([scope, window, hz]))

with TemporaryDirectory() as folder:
    root = Path(folder).resolve()
    sources = []
    for config, drone, toot in [("x", 69, 174), ("y", 71, 175), ("z", 70, 175), ("r", 74, 185)]:
        scope = dict(candidate_or_assembly_id="A", configuration_id=config, scenario_id="s",
                     control_policy_id="p", model_id="m", protocol_id="pr", evidence_level="declared")
        table = dict(schema=prefix+"table.v1", producer_sha="3"*40, scope=scope,
                     observations=[point(scope, "drone", "d", 0, drone),
                                   point(scope, "toot", "t", 100, toot)])
        path = root / (config+".json")
        raw = json.dumps(table).encode()
        path.write_bytes(raw)
        sources.append(dict(kind="table", scope=scope, producer_sha=table["producer_sha"],
                            path=str(path), sha256=sha256(raw).hexdigest()))
    anchors = dict(schema=prefix+"anchors.v1", request_sha256=digest(request), sources=sources)
    change = ("haut", "ton", "Ré2", "1Hz")
    interval = ("pas", "bas", "haut", "aigu", "37/35", "0c", "optional")
    report = build_sheet(
        request, anchors, slots=["bas", "haut"], reuse_sources=True, locks=[("haut", "r")],
        targets=[change], a4_hz="440", intervals=[interval],
        preferences=[(0, "bas", "ton")], interval_preferences=[(1, "pas")],
    )
    assert report["priorities"]["ranking"]["selection"] == "A"
    example = report["candidates"][0]["groups"][0]["examples"][0]
    assert example["visit"] == 3 and example["assignment"] == {"bas": "z", "haut": "r"}
    scenario, = example["scenarios"]
    assert [s["rows"][1]["selected"]["value"] for s in scenario["slots"]] == [2.5, 2.5]
    assert scenario["intervals"][0]["ratio"] == 185/175
    (root/"demande.json").write_text(json.dumps(request), encoding="utf8")
    (root/"ancrages.json").write_text(json.dumps(anchors), encoding="utf8")
    cli = [sys.executable, "-B", "-m", "tools.position_sheet",
           "--request", str(root/"demande.json"), "--anchors", str(root/"ancrages.json"),
           "--reuse-sources", "--slot", "bas", "--slot", "haut", "--lock", "haut", "r",
           "--target", *change, "--a4-hz", "440", "--interval", *interval,
           "--prefer", "0", "bas", "ton", "--prefer-interval", "1", "pas"]
    assert report == json.loads(subprocess.check_output([*cli, "--json"]))
    limited = json.loads(subprocess.check_output([*cli, "--budget", "2", "--json"]))
    assert limited["priorities"]["ranking"]["status"] == "unresolved"

print(render_sheet(report))
```

## API, structure et limites

`build_sheet` reprend la signature de `rank_positions`. Entrées : demande
T13 et ancrages de confiance, jamais un rapport externe. Une seule
admission des archives par T20. Pour les visites retenues uniquement,
reconstituer les cellules T13 à partir des observations admises, puis
les intervalles T18, et confirmer la conformité de chaque scénario.
`render_sheet(report)` affiche le résultat en français sans accès aux
archives. Bibliothèque standard uniquement.

Le schéma `dcalc.position_sheet.report.v1` contient :

- `priorities` : rapport T20 complet. Pour la recommandation lire
  `priorities.ranking.selection`, et pour l’unicité de la solution
  `priorities.ranking.unique_assignment`. La sélection de faisabilité
  ne suffit pas à recommander un candidat.
- `candidates` : fiches dans l’ordre du catalogue (en texte : groupes
  classés d’abord). Pour chaque candidat : `status`, `reason`, `limits`
  du classement, `kind` (`best_observed` au meilleur niveau de ce
  candidat, `witness` ou `none`), `tie_count` des meilleurs observés
  (zéro sans classement complet) et `groups`.
- Chaque groupe (`scenario_id` nul si commun) donne `tie_count` et
  `examples` : `visit` à partir de 1, `assignment` et `scenarios`. Chaque
  scénario contient les rôles `slots` (position `configuration_id`,
  verrou `locked`, exigences `rows`) et les `intervals`. Les extrémités
  T18 `departure` et `arrival` sont reliées aux rôles `departure_slot` et
  `arrival_slot`. Le rang `rank` est nul sans préférence correspondante.
- `selected` est nul sans valeur retenue. Sinon : valeur, écart signé
  `error`, marge, indices `observation` et `reference` dans
  `priorities.feasibility.observations`, preuves résumées `proof` et
  `reference_proof`. Les indices examinés (`evidence_indices`) ne sont
  pas tous des preuves retenues.
- `rows` à la racine compte les lignes d’exigences et d’intervalles
  affichées dans les exemples, plafonnées à 4 096 en plus des quotas
  T19 et T20. Aucune nouvelle recherche de positions.

Entrées de 1 Mio maximum chacune. Rapport JSON canonique et sortie
demandée strictement inférieurs à 8 Mio chacun, saut de ligne compris.
Code 0 : rapport produit, même sans solution. Code 2 : syntaxe, demande,
plan ou quota refusé. Code 3 : lecture ou preuves refusées. Aucun rapport
partiel. En Python : `ValueError`, dont `EvidenceError` pour les preuves.
