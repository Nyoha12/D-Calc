# MUSICAL-COMPARISON-01 — comparer plusieurs objectifs sur les mêmes observations

Pour imposer des cibles différentes à plusieurs positions **du même candidat**,
voir [POSITION-TARGETS-01](POSITION_TARGETS_01.md).

Une demande de référence, deux documents existants, aucune simulation.
Depuis la racine du dépôt, avec une demande et ses ancrages
[CONFIGURATION-EVIDENCE-01](CONFIGURATION_EVIDENCE_01.md), par exemple :

```sh
python -B -m tools.musical_comparison --request demande.json --anchors ancrages.json --reuse-sources --a4-hz 440 --variant "Ré et octave" ton Ré2 1Hz --variant "Rapport serré" aigu 5/2@d 0.001r --variant "Ré et octave" aigu 1200c@d 15c
```

La référence contient ici une fréquence jouée `ton` et un rapport `aigu`
relatif au drone de la fenêtre `d`. « Ré et octave » remplace les deux
objectifs. « Rapport serré » conserve le ton **de la référence**, indépendamment
de l’ordre de saisie. L’intervalle porte toujours sur le **drone observé** :
changer la cible du drone ne déplace pas le dénominateur.

Le texte (défaut ou `--text`) commence par une ligne par demande : verdict,
candidats conformes, sélection unique éventuelle. Pour chaque variante, les
deux nombres comparent les cellules (candidat, réglage, scénario) à la
référence : passage à la conformité et sortie de la conformité, y compris
vers un état indéterminé. Ces changements ne sont ni un score ni un classement.
Une coulisse peut satisfaire chaque scénario sans réglage commun. Un candidat
conforme n’est pas sélectionné seul si un concurrent reste indéterminé.

Suivent les objectifs initiaux (registre, fenêtre ou affectation libre,
référence drone éventuelle), les modifications avant/après, les témoins
et les motifs par cellule. Une marge négative sur une mesure retenue peut
établir une violation ; l’absence d’affectation unique reste indéterminée.
Les repères S1, S2… sont communs aux demandes : une copie n’apporte pas un
second support. Les critères facultatifs ne compensent pas une obligation.
La hauteur ne démontre ni l’accès au jeu ni le timbre.

## Saisie et limites

- `--reuse-sources` est obligatoire. Seules les sources ancrées de la référence
  seront relues ; aucune découverte, relaxation automatique ou écriture.
- Répéter `--variant NOM ID VALEUR TOLÉRANCE` une fois par remplacement.
  Une même graphie de nom regroupe des ID distincts, même entrelacés.
  Ordre de première apparition des variantes et ordre des saisies dans chacune.
  Refus des ID inconnus ou répétés dans un groupe, des noms `référence`
  et `reference`, des noms ambigus (casse, normalisation NFC) et de toute
  autre option en double. Nom : identifiant T13 de 1 à 160 caractères.
- Syntaxe de [MUSICAL-REQUEST-01](MUSICAL_REQUEST_01.md) : `70Hz`, `Do♯2+2c`,
  `Db2` ; tolérance en `Hz` ou `c`. Pour un rapport : `5/2@d`, `1200c@d` ;
  tolérance en `r` (écart absolu de rapport) ou `c`. Préciser `--a4-hz` si
  et seulement si une modification contient une note. La référence est
  déjà numérique. Les décalages, octaves scientifiques et bornes sont ceux de T15.
- Uniquement `target`, `tolerance` et `tolerance_unit` sur les lignes
  `played_frequency` et `frequency_ratio`. Toutes les lignes, y compris
  non musicales, restent en vigueur. Rôle, unité de la cible, identifiant,
  obligation, registre, fenêtre et référence drone restent fixes, ainsi que
  candidats, réglages, scénarios, quantificateur, politique, modèle, protocole,
  niveau, base et sources.
- 1 à 8 variantes ; 1 à 64 modifications en tout ; quatre textes de 512
  caractères maximum par modification. 1 Mio par document d’entrée (fichier
  et JSON canonique), y compris chaque demande dérivée en JSON canonique.
  Les quotas T13 restent applicables à chaque évaluation. Référence incluse :
  4 096 lignes de cellules et 128 lectures de sources au total (nombre de
  demandes × nombre de sources). Rapport JSON canonique et sortie demandée
  strictement inférieurs à 8 Mio chacun, saut de ligne compris.
- Code 0 : comparaison complète, même si aucune demande n’est démontrée
  conforme ; 2 : syntaxe, demande, modification, budget de lignes ou de
  sortie refusés ; 3 : lecture JSON, ancrages, budget de lectures ou preuves
  refusés. Un refus ne produit aucun résultat partiel.

## Exemple complet sur données synthétiques

Bloc Python autonome depuis la racine du dépôt. Les identifiants, mesures,
signaux et tolérances sont fictifs. L’exemple fabrique les pièces du test ;
avec des données existantes, conserver les ancrages indépendants d’origine.

```python
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from tools.configuration_evidence import digest

cli = [sys.executable, "-B", "-m"]
data = subprocess.check_output([
    *cli, "tools.musical_request", "--design", "fixed", "--candidate", "A", "fixe",
    "--scenario", "s", "--quantifier", "shared", "--policy", "p", "--model", "m",
    "--protocol", "pr", "--level", "declared", "--base-sha", "1"*40,
    "--base-tree", "2"*40, "--a4-hz", "440",
    "--target", "ton", "drone", "d", "Do♯2+2c", "1Hz", "hard",
    "--target", "aigu", "toot", "t", "5/2@d", "15c", "hard",
])
prefix = "dcalc.configuration_evidence."
scope = dict(candidate_or_assembly_id="A", configuration_id="fixe", scenario_id="s",
             control_policy_id="p", model_id="m", protocol_id="pr", evidence_level="declared")

def point(window, register, start, hz):
    return dict(kind="played_frequency", unit="Hz", value=hz, status="observed",
                provenance="inferred", register_id=register, window_or_path_id=window,
                signal_id=digest("signal synthétique"), start=start, stop=start+100,
                artifact_sha256=digest([window, hz]))

table = dict(schema=prefix+"table.v1", producer_sha="3"*40, scope=scope,
             observations=[point("d", "drone", 0, 70), point("t", "toot", 100, 175)])
with TemporaryDirectory() as folder:
    root = Path(folder).resolve()
    (root/"demande.json").write_bytes(data)
    raw = json.dumps(table).encode()
    (root/"table.json").write_bytes(raw)
    source = dict(kind="table", scope=scope, producer_sha=table["producer_sha"],
                  path=str(root/"table.json"), sha256=sha256(raw).hexdigest())
    anchors = dict(schema=prefix+"anchors.v1", request_sha256=digest(json.loads(data)),
                   sources=[source])
    (root/"ancrages.json").write_text(json.dumps(anchors), encoding="utf8")
    command = [*cli, "tools.musical_comparison", "--request", str(root/"demande.json"),
               "--anchors", str(root/"ancrages.json"), "--reuse-sources", "--a4-hz", "440",
               "--variant", "Ré et octave", "ton", "Ré2", "1Hz",
               "--variant", "Rapport serré", "aigu", "5/2@d", "0.001r",
               "--variant", "Ré et octave", "aigu", "1200c@d", "15c"]
    subprocess.run(command, check=True)
    result = json.loads(subprocess.check_output([*command, "--json"]))
    entries = [result["reference"], *result["variants"]]
    assert [entry["report"]["status"] for entry in entries] == ["pass", "fail", "pass"]
```

Le rapport observé est 175/70 = 2,5. Il correspond aux exigences de la
référence et de « Rapport serré », mais pas à l’octave (rapport 2) de
« Ré et octave ». Ici la fenêtre de toot imposée permet de démontrer l’écart.

## API et traçabilité

```python
from tools.musical_comparison import compare, render_comparison

# request et anchors sont les deux objets T13 en mémoire.
result = compare(request, anchors, reuse_sources=True, a4_hz=440,
                 variants=[("Ré et octave", "ton", "Ré2", "1Hz"),
                           ("Rapport serré", "aigu", "5/2@d", "0.001r"),
                           ("Ré et octave", "aigu", "1200c@d", "15c")])
print(render_comparison(result))
```

Python standard. `variants` est une liste ou un tuple de quadruplets.
Une entrée refusée lève `ValueError`, dont `EvidenceError` pour la lecture
ou les preuves. `render_comparison` attend le résultat en mémoire de
`compare` et ne rouvre aucun fichier.

`--json` donne `dcalc.musical_comparison.report.v1`, avec le consentement,
le diapason, `reference` puis `variants` (liste). Chaque entrée contient
`name`, `request_sha256`, `changes` (saisie, avant et après) et `report` :
projection du résultat T13 sans les clés `schema`, `anchors` et `receipts`.
Elle conserve la demande, les observations, les cellules avec les marges,
motifs et options, les témoins, le verdict et la sélection.

La référence passe réellement par `evaluate` avec ses ancrages d’origine.
Pour chaque variante, seul le digest de demande change dans une copie interne
des ancrages. Les empreintes canoniques T13 des sources, observations et reçus
complets doivent rester identiques, même pour les verdicts non conformes ou
indéterminés. Le bloc `evidence` publie ces trois SHA-256 et celui des ancrages
d’origine. Il ne contient pas les chemins des sources ni des checkpoints.
Aucun ancrage dérivé n’est délivré comme preuve de confiance.
