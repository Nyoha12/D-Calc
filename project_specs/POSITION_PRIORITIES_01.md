# POSITION-PRIORITIES-01 — choisir un réglage parmi les solutions conformes

Deux réglages conviennent au drone et aux deux toots. Faut-il privilégier
la justesse du premier toot, celle du second ou leur intervalle ? Donner
un rang à chacun des objectifs qui comptent. Le plus petit rang passe
d’abord. Si la première priorité départage les réglages, aucun gain sur
les suivantes ne renverse le choix.

Exemple depuis la racine du dépôt, sur une demande avec un drone à 70 Hz
et une exigence `aigu` à 5/2 du drone local de la fenêtre `d` :

```sh
python -B -m tools.position_priorities --request demande.json --anchors ancrages.json --reuse-sources --slot bas --slot haut --target haut aigu 12/5@d 0.2r --interval lien bas haut aigu 33/32 5c optional --prefer 0 bas aigu --prefer-interval 1 lien --prefer 2 haut aigu
```

Lire d’abord la **faisabilité**, les **limites** éventuelles, puis le
premier groupe et ses réglages. Un meilleur exemple observé n’est un
optimum que si le rapport le démontre dans le catalogue discret.
Les témoins de faisabilité placés ensuite suivent l’ordre des visites ;
ils ne sont pas forcément les meilleurs réglages.

Pour lire directement les positions retenues, les notes, les toots,
les écarts et les marges, utiliser [la fiche de réglages](POSITION_SHEET_01.md)
avec les mêmes options.

## Déclarer ce qui compte

Toutes les options de [la recherche T19](POSITION_SEARCH_01.md) restent
disponibles, y compris les verrous, le diapason, les remplacements,
les intervalles, le budget et la réutilisation explicite des preuves.
Le quantificateur reste celui de la demande d’origine. Deux ajouts :

| Préférence répétable | Grandeur comparée à sa cible effective |
| --- | --- |
| `--prefer RANG SLOT EXIGENCE` | Fréquence jouée en Hz ou rapport local au drone, pour ce rôle. |
| `--prefer-interval RANG ID` | Rapport arrivée/départ d’un intervalle déjà demandé par `--interval`. |

Rangs entiers distincts de 0 à 1 000, en décimal sans signe ni zéro
initial. L’ordre de saisie n’importe pas. Aucun doublon d’un même couple
rôle/exigence ou d’un même intervalle. Sans préférence, la faisabilité
est celle de T19 et aucun classement n’est produit.

- Seules les affectations complètes conformes entrent en compétition.
  Une obligation reste obligatoire, un objectif facultatif reste
  facultatif. On ne change ni les observations retenues ni les verrous,
  ni les scénarios, ni le candidat ou l’assemblage de kit.
- Une préférence locale utilise exactement `row.selected.value` de
  [T13](CONFIGURATION_EVIDENCE_01.md) et la cible du rôle **après**
  remplacement. Pour un toot relatif, c’est son rapport au drone local.
  On exige `pass` et `unique_assignment`. Par prudence une ligne
  facultative hors tolérance, même avec une valeur isolée, ne donne pas
  de note. Absence, ambiguïté et conflit ne valent jamais zéro.
- Un intervalle entre positions reprend le rapport [T18](POSITION_INTERVALS_01.md)
  des **fréquences jouées** retenues, même pour deux toots relatifs.
  Si le rapport est établi, il reste classable hors tolérance pour un
  intervalle facultatif. Si une extrémité manque ou si les supports
  se recouvrent, ce rapport est indisponible.
- Ce choix documentaire ne démontre ni l’accès au toot, ni une transition,
  ni le timbre. Aucun calcul acoustique ou relevé nouveau.

## Comment comparer les scénarios

Pour une valeur positive v et sa cible t, l’écart signé en cents vaut
1 200 × log₂(v/t). Positif signifie au-dessus de la cible. On minimise
sa valeur absolue. La décision compare exactement les facteurs
**max(v/t, t/v)** avec `Fraction` sur les nombres représentés, y compris
les rapports déjà calculés par T13 ou T18. Aucun epsilon, arrondi,
poids, normalisation par la tolérance ou réduction à l’octave. Un
double et une moitié sont ex æquo. Les cents affichés ne décident pas.

Pour chaque rang, trier les écarts absolus des scénarios du pire au
meilleur. Comparer les listes dans cet ordre jusqu’au premier écart
distinct ; seulement si la liste entière est égale, passer au rang
suivant. Par exemple [12, 12, 11] cents bat [12, 12, 12] et [20, 0, 0].
Une égalité sur tous les rangs reste une égalité.

- `shared` : une seule affectation commune doit passer partout. Comparer
  les vecteurs complets de toutes les visites conformes.
- `per_scenario` : chercher le minimum lexicographique local dans chaque
  scénario **du même candidat**. Remplacer un choix local non minimal
  laisse ses rangs précédents intacts et diminue strictement une valeur
  au premier rang différent. Après tri, la liste de ce rang diminue
  strictement aussi. Le choix initial ne pouvait donc pas être optimal.
  Inversement toutes les combinaisons de minima locaux fournissent le
  même vecteur. Multiplier leurs nombres donne le compte exact, sans
  matérialiser le produit cartésien.

Comparer ensuite les candidats par ce même ordre. Au sein d’une égalité,
l’ordre déclaré sert seulement à présenter les exemples. Les nombres de
solutions en tête des candidats ex æquo s’additionnent.

## Exemple synthétique public et autonome

Copier ce bloc Python à la racine du dépôt. Les valeurs et empreintes de
base sont fictives. Les deux positions passent les obligations des deux
rôles ; chacune ne peut être utilisée qu’une fois par affectation.

| Position | Drone | Toot | Rapport local |
| --- | ---: | ---: | ---: |
| x | 70 Hz | 172 Hz | 172/70 ≈ 2,457 |
| y | 72 Hz | 167 Hz | 167/72 ≈ 2,319 |

La position x est la plus proche des **deux** cibles, 5/2 et 12/5, en
cents. La priorité indique à quel rôle la réserver. L’intervalle
facultatif seul favorise y → x, de rapport 172/167, proche de 33/32.

```python
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from tools.configuration_evidence import digest
from tools.musical_request import prepare
from tools.position_priorities import rank_positions

request = prepare(
    design="adjustable", candidates=[("A", "x", "y")],
    scenarios=["s"], quantifier="shared", policy="p", model="m",
    protocol="pr", level="declared", base_sha="1"*40, base_tree="2"*40,
    targets=[("ton", "drone", "d", "70Hz", "2Hz", "hard"),
             ("aigu", "toot", "t", "5/2@d", "0.2r", "hard")],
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
    for config, drone, toot in [("x", 70, 172), ("y", 72, 167)]:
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
    (root/"demande.json").write_text(json.dumps(request), encoding="utf8")
    (root/"ancrages.json").write_text(json.dumps(anchors), encoding="utf8")
    target = ("haut", "aigu", "12/5@d", "0.2r")
    interval = ("lien", "bas", "haut", "aigu", "33/32", "5c", "optional")
    command = [sys.executable, "-B", "-m", "tools.position_priorities",
               "--request", str(root/"demande.json"), "--anchors", str(root/"ancrages.json"),
               "--reuse-sources", "--slot", "bas", "--slot", "haut",
               "--target", *target, "--interval", *interval, "--prefer-interval", "1", "lien"]
    low = ["--prefer", "0", "bas", "aigu", "--prefer", "2", "haut", "aigu"]
    high = ["--prefer", "2", "bas", "aigu", "--prefer", "0", "haut", "aigu"]
    subprocess.run([*command, *low], check=True)

    def report(*options):
        return json.loads(subprocess.check_output([*command, *options, "--json"]))

    def best(result):
        group = result["ranking"]["candidates"][0]["groups"][0]
        return group["examples"][0]["assignment"]

    result = rank_positions(
        request, anchors, slots=["bas", "haut"], reuse_sources=True,
        targets=[target], intervals=[interval], interval_preferences=[(1, "lien")],
        preferences=[(0, "bas", "aigu"), (2, "haut", "aigu")],
    )
    assert result == report(*low)
    assert result["ranking"]["status"] == "proven"
    assert best(result) == {"bas": "x", "haut": "y"}
    assert best(report(*high)) == best(report()) == {"bas": "y", "haut": "x"}
    assert report(*high, "--budget", "1")["ranking"]["status"] == "unresolved"
```

## API et lecture de `--json`

`rank_positions` reprend la signature de `search_positions`, avec
`preferences=()` et `interval_preferences=()` en plus. Listes ou tuples ;
chaque rang est un entier Python, jamais un booléen ni une chaîne.
Passer la demande T13 et ses ancrages, jamais un rapport externe.
`render_priorities(result)` donne le texte français sans relire les
sources. Bibliothèque standard uniquement.

Le rapport `dcalc.position_priorities.report.v1` sépare :

- `feasibility` : rapport T19 intégral, incluant la référence, les
  observations, les empreintes des preuves, les exemples usuels,
  `selection` et `unknown_competitors`. La sélection ici reste celle de
  la seule faisabilité.
- `plan` : empreinte du plan T19 (`search_plan_sha256`), priorités triées
  (`priorities`, cibles effectives et statut obligatoire ou facultatif)
  et coût cumulé `rows`. `plan_sha256` est le `digest` T13 de ce plan.
- `ranking` : décision musicale et détails ci-dessous. Toutes les visites
  T19 comptent, même celles absentes de ses exemples.

| `ranking.status` | Sens |
| --- | --- |
| `not_requested` | Aucune préférence. Pas de classement. |
| `infeasible` | Aucune solution conforme dans ce catalogue. |
| `unresolved` | Choix non démontré. Les meilleurs observés éventuels restent provisoires. |
| `proven` | Optimum établi dans le catalogue discret avec ces priorités ; égalités possibles. |

Pour un candidat non éliminé, une recherche tronquée
(`budget_exhausted`), une possibilité conforme encore indéterminée
(`unresolved_assignment`) ou un critère indisponible sur une possibilité
conforme (`missing_criterion`) interdit de conclure, même face à un
réglage déjà juste. Un concurrent de faisabilité indéterminée bloque
aussi le choix. Une violation obligatoire élimine l’affectation selon
le quantificateur demandé. Un candidat définitivement éliminé ne bloque
pas les autres.

- `order` : candidats classables par groupes d’égalité.
  `best_observed` : identifiants en tête. `tie_count` : nombre exact de
  solutions complètes observées à ce niveau, zéro sans solution classée.
  `decisive_rank` : premier rang départageant les deux premiers groupes
  de candidats, sinon `null`.
- `ranking.selection` : identifiant si un seul **candidat** est optimal
  et que cela est démontré ; sinon `null`. `unique_assignment` n’est vrai
  que si une seule **solution complète** est démontrée optimale.
- `ranking.candidates` suit l’ordre d’origine. Pour chacun : `limits`,
  `score` (écarts absolus en cents triés par rang puis du pire au meilleur,
  ou `null`), `tie_count` à son meilleur niveau et `groups`.
  Un candidat éliminé n’a pas de groupes ; un groupe local ne démontre
  pas à lui seul un choix complet.
- Un groupe commun (`scenario_id: null`) ou un groupe par scénario :
  `ranked` et `unranked` comptent les visites conformes avec et sans
  tous les critères ; `unranked_example` cite le premier manque éventuel.
  `tie_count` compte les meilleures visites du groupe ; `examples` en
  conserve au plus deux, avec visite (à partir de 1), affectation et
  `scenarios[].errors` par rang : valeur, cible, facteur exact en chaîne
  rationnelle, cents signés et absolus, statut et indices des observations
  (à partir de 0 dans `feasibility.observations`) ou extrémités T18.

## Limites et codes

Les quotas T19 restent applicables : dont 1 à 4 096 visites par candidat
(128 par défaut), 1 Mio par document d’entrée et 131 072 lignes cumulées.
Au plus 64 préférences au total. Ajouter au coût T19, après prise en
compte des verrous, la somme des visites prévues × scénarios × préférences.
Une seule admission des sources. Rapport JSON canonique et sortie demandée
strictement inférieurs à 8 Mio chacun, saut de ligne compris.

Texte par défaut ou `--text` ; `--json` pour le rapport. Code 0 : rapport
produit, y compris si aucun choix n’est démontré. Code 2 : syntaxe,
demande, plan, conversion ou quota refusé. Code 3 : documents, preuves ou
ancrages refusés. Aucun rapport partiel. En Python : `ValueError`, dont
`EvidenceError` pour les documents de preuve.
