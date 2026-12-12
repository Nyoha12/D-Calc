# POSITION-SEARCH-01 — trouver les positions pour les notes et les toots demandés

Sur une coulisse, où jouer un drone à 70 Hz avec un toot à 5/2 du drone,
puis un drone à 105 Hz avec un toot à 2/1 ? On nomme ces deux **rôles**
`bas` et `haut`. La recherche essaie les positions déclarées du même
instrument. Elle peut aussi vérifier que les deux toots joués forment
une tierce de rapport 6/5.

Depuis la racine du dépôt, avec une demande [T13](CONFIGURATION_EVIDENCE_01.md)
contenant déjà les exigences `ton` (drone à 70 Hz en fenêtre `d`) et `aigu`
(toot à 5/2 du drone) et ses ancrages de confiance :

```sh
python -B -m tools.position_search --request demande.json --anchors ancrages.json --reuse-sources --slot bas --slot haut --target haut ton 105Hz 1Hz --target haut aigu 2/1@d 5c --interval tierce bas haut aigu 6/5 5c hard --budget 128
```

Lire d'abord les lignes **Témoin** du candidat conforme : elles donnent
les positions à utiliser. Pour réserver la position `longue` au rôle `bas`,
ajouter `--lock bas longue`. Pour **vérifier une carte imposée** plutôt
que chercher où jouer, voir [T17](POSITION_TARGETS_01.md) et
[T18](POSITION_INTERVALS_01.md). Pour départager les solutions conformes
selon la justesse des notes, des toots ou de leurs intervalles, voir
[les priorités musicales T20](POSITION_PRIORITIES_01.md).

## Décrire le besoin

- Répéter `--slot ID` pour chaque rôle demandé. Les identifiants sont
  exacts, casse comprise. Rôle et configuration ont des sens distincts,
  même si on leur donne le même nom. Chaque rôle hérite de **toutes**
  les exigences de la demande d'origine.
- `--target SLOT EXIGENCE VALEUR TOLERANCE` : remplacer une cible musicale
  dans ce rôle, une seule fois par exigence. Même grammaire que T17 :
  `Ré2 5c` (avec `--a4-hz 440` pour les notes), `105Hz 1Hz`,
  `2/1@d 0.01r` ou `1200c@d 5c`. Seuls la cible, la tolérance et l'unité
  de tolérance des fréquences jouées et de leurs rapports peuvent changer.
  Conserver notamment registre, fenêtre, référence au drone et priorité.
- `--lock SLOT CONFIG` : réserver une configuration à un rôle dans tous
  les scénarios. Refus si rôle inconnu, position inconnue de tout le
  catalogue, rôle ou position verrouillé deux fois. Une position connue
  mais absente d'un candidat exclut ce seul candidat.
- `--interval ID DEPART ARRIVEE EXIGENCE CIBLE TOLERANCE PRIORITE` : les
  deux extrémités sont des **rôles** distincts. Rapport arrivée/départ sur
  l'exigence commune, sans réduction à l'octave. Mêmes règles que T18 :
  fraction ou cents, tolérance en `r` ou `c`, priorité `hard` ou `optional`.
  Un intervalle obligatoire exige une ligne obligatoire. Pour un toot
  relatif, le rapport entre positions porte sur les fréquences observées
  des toots, jamais sur les rapports aux drones. Seule une affectation
  d'observation unique et conforme peut fournir une extrémité. Absence,
  ambiguïté ou recouvrement des supports rendent l'intervalle indéterminé.
- `--reuse-sources` est obligatoire. Une seule admission T13 vérifie la
  demande originale et toutes les sources, y compris les positions écartées
  et les domaines vides. Les vérifications d'intégrité internes de T13
  s'appliquent. Les affectations réutilisent les mêmes observations en
  mémoire, sans relecture ni changement d'ancrage.

## Lire le verdict

Une visite affecte tous les rôles à des configurations **distinctes** du
même candidat ou assemblage, puis vérifie cette affectation dans chaque
scénario. Un fixe accepte donc un seul rôle. Jamais de combinaison entre
deux assemblages de kit. S'il n'y a pas assez de positions ou qu'un
verrou manque, le domaine du candidat est vide : `fail` dans ce catalogue.
Une position **déclarée** sans preuve n'est pas une position absente.

Pour une visite dans un scénario, toute violation obligatoire implique
`fail`, même si une autre obligation reste indéterminée. Il faut satisfaire
toutes les obligations musicales, les autres obligations et les intervalles
durs pour obtenir `pass`. Sinon le résultat est `unresolved`. Le facultatif
reste visible et ne compense rien.

Le quantificateur de la demande d'origine s'applique sans option de
substitution :

| Règle | Condition pour un candidat conforme |
| --- | --- |
| `shared` | Une seule et même affectation complète satisfait tous les scénarios. |
| `per_scenario` | Chaque scénario a une affectation complète conforme, éventuellement différente. |

Chaque recherche existentielle réussit dès qu'un témoin est établi.
Elle échoue seulement si toutes les possibilités échouent. Un domaine
partiellement visité sans témoin ou une possibilité encore indéterminée
sans témoin donne `unresolved`. En mode `per_scenario`, un seul scénario
définitivement en échec suffit à exclure le candidat.

Un candidat conforme suffit pour le verdict global `pass`. La sélection
unique exige que tous les autres échouent. Un concurrent indéterminé
bloque la sélection. Aucun classement : un témoin ne prouve ni optimalité
ni unicité de la carte. Ces positions discrètes ne prouvent ni continuité,
ni transition, ni accès au jeu, ni timbre. Aucun calcul acoustique nouveau.

## Exemple complet sur données synthétiques

Bloc Python à copier depuis la racine du dépôt. Les valeurs et empreintes
de base sont fictives. Les documents temporaires sont construits sans
édition manuelle de JSON.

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
    design="adjustable", candidates=[("A", "x", "y")],
    scenarios=["s", "t"], quantifier="per_scenario", policy="p", model="m",
    protocol="pr", level="declared", base_sha="1"*40, base_tree="2"*40,
    targets=[("ton", "drone", "d", "70Hz", "1Hz", "hard"),
             ("aigu", "toot", "t", "5/2@d", "5c", "hard")],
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
    for scenario, config, drone, toot in [("s", "x", 70, 175), ("s", "y", 105, 210),
                                           ("t", "x", 105, 210), ("t", "y", 70, 175)]:
        scope = dict(candidate_or_assembly_id="A", configuration_id=config, scenario_id=scenario,
                     control_policy_id="p", model_id="m", protocol_id="pr", evidence_level="declared")
        table = dict(schema=prefix+"table.v1", producer_sha="3"*40, scope=scope,
                     observations=[point(scope, "drone", "d", 0, drone),
                                   point(scope, "toot", "t", 100, toot)])
        path = root / (scenario+config+".json")
        raw = json.dumps(table).encode()
        path.write_bytes(raw)
        sources.append(dict(kind="table", scope=scope, producer_sha=table["producer_sha"],
                            path=str(path), sha256=sha256(raw).hexdigest()))
    anchors = dict(schema=prefix+"anchors.v1", request_sha256=digest(request), sources=sources)
    (root/"demande.json").write_text(json.dumps(request), encoding="utf8")
    (root/"ancrages.json").write_text(json.dumps(anchors), encoding="utf8")
    command = [sys.executable, "-B", "-m", "tools.position_search",
               "--request", str(root/"demande.json"), "--anchors", str(root/"ancrages.json"),
               "--reuse-sources", "--slot", "bas", "--slot", "haut",
               "--target", "haut", "ton", "105Hz", "1Hz",
               "--target", "haut", "aigu", "2/1@d", "5c",
               "--interval", "quinte", "bas", "haut", "ton", "3/2", "5c", "hard",
               "--interval", "tierce", "bas", "haut", "aigu", "6/5", "5c", "hard"]
    subprocess.run([*command, "--budget", "2"], check=True)

    def report(*options):
        return json.loads(subprocess.check_output([*command, "--json", *options]))

    assert report("--budget", "1")["status"] == "unresolved"
    assert report("--lock", "bas", "x")["status"] == "fail"
    result = report("--budget", "2")
    assert result["selection"] == "A"
    candidate, = result["candidates"]
    assert candidate["shared"]["status"] == "fail"
    assert candidate["per_scenario"]["s"]["witness"] == 1
    assert candidate["per_scenario"]["t"]["witness"] == 2
```

| Scénario | Rôle bas | Rôle haut | Drones | Toots |
| --- | --- | --- | --- | --- |
| s | x | y | 70 → 105 Hz | 175 → 210 Hz |
| t | y | x | 70 → 105 Hz | 175 → 210 Hz |

Aucun réglage commun ne convient. Une seule visite laisserait `t` en
suspens. Verrouiller `bas` sur `x` exclut la seconde affectation et fait
échouer `t`.

## API et rapport JSON v1

```python
from tools.position_search import search_positions, render_search

# Avec la demande, les ancrages et leurs sources encore disponibles :
result = search_positions(
    request, anchors, slots=["bas", "haut"], reuse_sources=True, budget=2,
    targets=[("haut", "ton", "105Hz", "1Hz"), ("haut", "aigu", "2/1@d", "5c")],
    intervals=[("quinte", "bas", "haut", "ton", "3/2", "5c", "hard"),
               ("tierce", "bas", "haut", "aigu", "6/5", "5c", "hard")],
)
print(render_search(result))
```

Python standard. Listes ou tuples, `targets=()`, `locks=()`, `intervals=()`,
`a4_hz=None`, `budget=128`. Il faut passer le booléen `reuse_sources=True`.
Une erreur lève `ValueError`, dont `EvidenceError` pour les preuves ou
ancrages. Texte français par défaut ou avec `--text` ; `--json` donne
`dcalc.position_search.report.v1`.

- `reference` : demande T13 complète et son empreinte. `plan` : saisie
  (`input`), empreinte de la demande d'origine, règle, budget, ordre,
  travail cumulé (`rows`), verrous, intervalles convertis et rôles
  (`slots` avec `slot_id`, exigences effectives, changements et empreinte
  de la demande dérivée). `plan_sha256` est le `digest` T13 de `plan`.
- `evidence` : empreintes des ancrages, sources, reçus et observations.
  `observations` : relevé admis. Pas de chemins d'archives ni de reçus
  natifs. `status`, `selection`, `unknown_competitors` : décision globale.
- Par candidat (`candidates`) : `status`, `reason`, `missing_locks`,
  `total`, `visited`, `remaining`, `exhaustive`. Les deux lectures sont
  présentées : `shared` et `per_scenario[ID]`. Utiliser celle de
  `plan.quantifier`. Chaque lecture contient son verdict, ses décomptes
  de visites (`counts.pass`, `counts.fail`, `counts.unresolved`) et les
  numéros de la première solution (`witness`), de la deuxième
  (`alternative`), du premier échec (`failure`) et de la première visite
  indéterminée (`unknown`). `null` signifie « non rencontré ».
- Retrouver ces numéros dans `examples[].visit` (à partir de **1**).
  Chaque exemple associe les rôles aux positions dans `assignment` et
  donne l'état commun et tous les `scenarios`. Par scénario : état
  des positions (`position_status`), cellules T13 dans l'ordre des rôles
  (`cells`), diagnostics T18 (`intervals`) et verdict combiné (`status`).
  Les indices des observations et des références drone commencent à **0**.
  Les marges conservent leurs unités. Les exemples sont des diagnostics,
  pas la liste exhaustive des visites.

## Ordre, limites et codes de sortie

Le budget est un entier de 1 à 4 096 par candidat (en CLI : chiffres
décimaux sans signe ni zéro initial). Après retrait des verrous, pour
n configurations disponibles et k rôles libres, le total exact est
n!/(n−k)! si k ≤ n, zéro sinon, et zéro si un verrou est absent.
Tous les rôles verrouillés de façon réalisable donnent une seule visite.
Les rôles libres suivent l'ordre de saisie ; leurs positions parcourent
les permutations dans l'ordre déclaré des configurations restantes. La
recherche visite exactement le minimum du total et du budget, même après
un succès. Les possibilités non visitées restent dans `remaining`, hors
des trois décomptes.

- Limites T13, 1 à 32 rôles, au plus un verrou par rôle, 64 remplacements
  et 64 intervalles au maximum. Identifiants de 160 caractères maximum ;
  champs de remplacement et de relation de 512 caractères maximum.
- Avec des intervalles, même contrôle de plan que T18 : au plus 4 096
  lignes pour la référence et une carte par candidat, soit les lignes
  T13 plus candidats × scénarios × (rôles × exigences + intervalles).
- Travail cumulé : au plus 131 072 lignes, soit les lignes T13 plus la
  somme des visites prévues sur tous les candidats × scénarios ×
  (rôles × exigences + intervalles), facultatif compris. Réduire
  `--budget` en cas de dépassement.
- 1 Mio par fichier de demande ou d'ancrages et par document canonique
  d'entrée, saisie du plan comprise. Rapport JSON canonique et sortie
  demandée strictement inférieurs à 8 Mio chacun, saut de ligne compris.

Code 0 : rapport produit, même si le verdict est `fail` ou `unresolved`.
Code 2 : syntaxe, demande, plan, conversion ou quota refusé. Code 3 :
lecture des documents, ancrages ou preuves refusés. Aucun rapport partiel
en cas de refus.
