# POSITION-TARGETS-01 — notes et toots par position imposée

Une coulisse doit donner 70 Hz et un toot à 5/2 du drone en position
longue, puis Ré2 et l’octave en position courte. **Le même candidat doit
satisfaire les deux positions, chacune dans tous les scénarios.** Les
échanger ne convient pas, même si les deux notes existent sur la coulisse.

Avec une demande et ses ancrages d’origine
[CONFIGURATION-EVIDENCE-01](CONFIGURATION_EVIDENCE_01.md), depuis la racine :

```sh
python -B -m tools.position_targets --request demande.json --anchors ancrages.json --reuse-sources --position longue --position courte --target courte ton Ré2 1Hz --target courte aigu 1200c@d 5c --a4-hz 440
```

Ici, la demande contient déjà les cibles de la position longue. La position
courte change deux lignes, sans réécrire les documents. Le rapport du toot
se calcule sur le **drone observé** dans la fenêtre `d` du même signal, pas
sur la cible Ré2. Les toots doivent disposer de supports distincts, avec
les mêmes règles d’affectation, de chevauchement et d’ambiguïté que T13.

Pour vérifier aussi les intervalles joués **entre** ces positions, voir
[POSITION-INTERVALS-01](POSITION_INTERVALS_01.md).

## Lire la carte

Le texte par défaut (`--text`) commence par le verdict global et la sélection.
Chaque candidat indique ensuite ses positions absentes ou hors verdict. Pour
chaque position imposée, une ligne donne les scénarios conformes, en échec
et indéterminés, ou signale que la position n’est pas déclarée. Suivent
les empreintes, les cibles héritées ou remplacées et le détail des cellules :
obligations, préférences, motifs, marges et observations retenues. Les indices
des observations et des sources commencent à zéro.

- `--position CONFIG`, répétable, donne la liste exhaustive et ordonnée des
  positions **obligatoires**. Les identifiants T13 sont exacts, casse comprise.
  Une position inconnue de tous est refusée. Une position non demandée reste
  hors verdict ; les sources qui la concernent restent contrôlées.
- Une position demandée mais non déclarée par un candidat est indéterminée
  dans chaque scénario (`missing_configuration`). C’est différent d’une
  position déclarée dont une preuve manque (`missing_evidence` dans une ligne).
- Pour un candidat, une seule violation obligatoire démontrée suffit à
  conclure `fail`, même si des preuves manquent ailleurs. Toutes les cellules
  doivent être conformes pour conclure `pass`. Sinon : `unresolved`. Une
  cible libre sans correspondance ne démontre pas à elle seule une violation.
  Le facultatif reste visible et ne compense aucune obligation.
- Verdict global : `pass` si au moins un candidat convient, `fail` si tous
  échouent, `unresolved` sinon. Sélection unique si un seul candidat convient
  et que tous les autres échouent. Aucun emprunt entre assemblages d’un kit.
  Le mode fixe applique la même règle à la configuration imposée.
- La carte impose **toutes les positions × tous les scénarios**, indépendamment
  du quantificateur T13 de la référence. Le conserver dans les demandes sert
  à tracer la comparaison ; ses verdicts agrégés ne décident pas de la carte.
  Pour comparer des variantes indépendantes, voir
  [MUSICAL-COMPARISON-01](MUSICAL_COMPARISON_01.md).

Les positions sont discrètes : aucune interpolation ni déduction sur les
transitions. La hauteur jouée ne démontre ni l’accès au jeu ni le timbre.
Aucune simulation, recherche de réglage, relaxation ou mesure nouvelle.

## Saisie

- `--reuse-sources` est obligatoire. Une seule lecture du dossier T13 valide
  la demande originale et ses ancrages avant la réutilisation des observations.
  Aucun ancrage dérivé n’est exporté.
- `--target CONFIG ID VALEUR TOLÉRANCE`, facultatif et répétable : uniquement
  pour une position demandée et une ligne musicale existante. Chaque position
  part de la référence complète. Sans remplacement, elle en hérite intégralement.
  Refus des positions dupliquées et des couples (position, ID) répétés.
- Syntaxe [MUSICAL-REQUEST-01](MUSICAL_REQUEST_01.md) : `70Hz`, `Ré2`,
  `Db2+5c` avec tolérance en `Hz` ou `c` ; `5/2@d` ou `1200c@d` avec tolérance
  en `r` (écart absolu de rapport) ou `c`. Diapason `--a4-hz` si et seulement
  si une note est saisie. Les octaves suivent la notation scientifique.
- Seuls `target`, `tolerance` et `tolerance_unit` peuvent changer sur les lignes
  `played_frequency` et `frequency_ratio`. Toutes les lignes non musicales
  et facultatives restent présentes. Rôle, unité de la cible, registre,
  fenêtre, référence drone, priorité, politique, modèle, protocole, niveau,
  candidats, configurations, scénarios, base et arbre sont conservés.
  Une même fenêtre ne peut désigner deux registres dans une même portée.

## Exemple complet sur données synthétiques

Bloc Python autonome depuis la racine. Il crée uniquement des pièces fictives
dans un répertoire temporaire : aucune valeur n’est une mesure réelle. Avec
des données existantes, conserver les ancrages de confiance indépendants.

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
    design="adjustable", candidates=[("A", "longue", "courte", "milieu")],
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
    for config, drone, toot in [("longue", 70, 175), ("courte", 73, 146)]:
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
    command = [sys.executable, "-B", "-m", "tools.position_targets",
               "--request", str(root/"demande.json"), "--anchors", str(root/"ancrages.json"),
               "--reuse-sources", "--position", "longue", "--position", "courte",
               "--target", "courte", "ton", "Ré2", "1Hz",
               "--target", "courte", "aigu", "1200c@d", "5c", "--a4-hz", "440"]
    subprocess.run(command, check=True)
    result = json.loads(subprocess.check_output([*command, "--json"]))
    assert result["status"] == "pass" and result["selection"] == "A"
    assert result["candidates"][0]["excluded_configurations"] == ["milieu"]
```

En position courte, 73 Hz est à moins de 1 Hz de Ré2 pour A4 = 440 Hz.
Le rapport 146/73 vaut 2, soit l’octave. La position `milieu` n’est pas
demandée. L’ajouter avec `--position milieu` rendrait ce résultat
indéterminé, faute d’observations pour cette position déclarée.

## API et traçabilité

```python
from tools.position_targets import evaluate_positions, render_positions

# Avec request et anchors en mémoire et les sources toujours accessibles :
result = evaluate_positions(request, anchors, reuse_sources=True, a4_hz="440",
                            positions=["longue", "courte"],
                            targets=[("courte", "ton", "Ré2", "1Hz"),
                                     ("courte", "aigu", "1200c@d", "5c")])
print(render_positions(result))
```

Python standard. `positions` et `targets` sont des listes ou tuples ;
`targets` vaut `()` par défaut. `reuse_sources` doit être le booléen `True`.
Un refus lève `ValueError`, dont `EvidenceError` pour les ancrages ou les
preuves. Le rendu ne rouvre aucun fichier.

`--json` produit `dcalc.position_targets.report.v1` :

- `reference` contient la demande T13 originale et son `request_sha256`.
  Chaque élément de `positions` donne `configuration_id`, les `requirements`
  effectives, les `changes` (saisie, avant, après) et le SHA-256 de la demande
  complète obtenue en remplaçant seulement `requirements` dans la référence.
- `plan_sha256` est le `digest` canonique T13 de l’objet composé des cinq clés
  `reference`, `positions`, `quantifier` (`all_positions_all_scenarios`),
  `reuse_sources` et `a4_hz`. L’ordre des positions et la saisie comptent.
- `evidence` donne les SHA-256 canoniques des ancrages, sources, reçus et
  observations. Les `observations` communes sont indexées une seule fois.
  Les chemins des sources et les reçus natifs ne sont pas publiés.
- `candidates` donne pour chaque candidat son verdict, `excluded_configurations`,
  `missing_configurations` et `cells` dans l’ordre des positions puis des
  scénarios. Une cellule déclarée conserve les lignes T13, les motifs, les
  options, les indices et les marges. Une position non déclarée donne
  `reason: missing_configuration` avec `rows` vide pour chaque scénario.
  `status`, `selection` et `unknown_competitors` portent sur la carte entière.

## Limites et codes de sortie

1 à 32 positions, jusqu’à 64 remplacements (quatre textes de 512 caractères
maximum chacun). 1 Mio par document d’entrée (fichier et JSON canonique),
y compris chaque demande dérivée en JSON canonique. Les quotas T13 restent
applicables à la référence et à ses preuves (64 sources, 512 observations).
Au total, 4 096 lignes maximum : nombre d’exigences multiplié par la somme
des cellules de référence et des cellules exigées (candidats × positions ×
scénarios, positions absentes incluses). Rapport JSON canonique et sortie
demandée strictement inférieurs à 8 Mio chacun, saut de ligne compris.

Code 0 : rapport complet, y compris si le verdict est négatif ou indéterminé.
Code 2 : syntaxe, demande, carte, conversion, quota de lignes ou de sortie
refusés. Code 3 : lecture JSON, ancrages ou preuves refusés.
Un refus ne produit aucun résultat partiel.
