# MUSICAL-REQUEST-01 — écrire les objectifs en notes et intervalles

Pour comparer ensuite plusieurs objectifs sur les mêmes observations,
voir [MUSICAL-COMPARISON-01](MUSICAL_COMPARISON_01.md).

Depuis la racine du dépôt, demander par exemple un drone en do dièse 2,
relevé de 2 cents, et deux toots relatifs à la fenêtre `d`. Ici **toutes les
identités sont fictives**, les tolérances sont des exemples.

```sh
python -B -m tools.musical_request --design fixed --candidate A fixe --scenario s --quantifier shared --policy p --model m --protocol pr --level declared --base-sha 1111111111111111111111111111111111111111 --base-tree 2222222222222222222222222222222222222222 --a4-hz 440 --target ton drone d Do♯2+2c 1Hz hard --target bas toot '*' 5/2@d 15c hard --target haut toot '*' 1611c@d 15c hard --preview
```

- Sans `--preview` : seulement la demande `dcalc.configuration_evidence.request.v1`
  sur la sortie standard, directement utilisable avec `--request` de
  [CONFIGURATION-EVIDENCE-01](CONFIGURATION_EVIDENCE_01.md).
- `--preview` : aperçu en français de la portée, des conversions et de l’empreinte.
- `--receipt` : reçu JSON séparé, avec les saisies, la demande exacte sous
  `request` et son `request_sha256` calculé par T13. Ce reçu de préparation
  n’est pas un ancrage. Le hachage engage la demande canonique, ni l’orthographe
  des notes ni les octets du fichier mis en forme.
- Code 0 : préparation réussie. Code 2 : saisie ou base refusée, explication
  sur la sortie d’erreur. Le module ne sauvegarde rien et n’évalue rien.

## Choix explicites

`--design fixed` : une configuration par candidat. Pour une coulisse, écrire
par exemple `--design adjustable --candidate A court long`. Pour plusieurs
assemblages : `--design kit --candidate A x y --candidate B u v`. Répéter
`--scenario s --scenario t`. Chaque cible s’applique à **toutes** les
combinaisons d’un candidat, de ses configurations et des scénarios communs.
`--quantifier shared` exige le même réglage dans tous les scénarios ;
`per_scenario` autorise des réglages différents. La politique de commande
(`--policy`), le modèle (`--model`), le protocole (`--protocol`) et le niveau
de preuve (`--level`) sont les identifiants exacts des sources attendues.

Fournir ensemble `--base-sha` et `--base-tree` (40 chiffres hexadécimaux
minuscules chacun) pour déclarer une base, y compris historique, sans
vérification Git. Sans les deux, l’outil lit la paire commit/arbre de HEAD
dans le dépôt **du module**, qui doit être propre, fichiers non suivis compris.
Une redirection shell peut créer un fichier avant cette lecture : choisir
alors un emplacement hors dépôt. Aucun contrôle de la base ne certifie les preuves.

Répéter `--target ID REGISTRE FENÊTRE VALEUR TOLÉRANCE PRIORITÉ` :

- `drone` ou `toot` ; fenêtre imposée par son nom, ou `'*'` entre guillemets
  pour laisser T13 chercher une affectation. `hard` est obligatoire pour au
  moins une ligne ; `optional` conserve une préférence sans effet compensatoire.
- Fréquence jouée en Hz (`70Hz`) ou note avec octave scientifique
  (`C4` = do central, `A4` = la de référence, un chiffre d’octave éventuellement
  négatif). Lettres A à G en majuscules ou do, ré/re, mi, fa, sol, la, si.
  Altérations : `#`, `♯`, `b`, `♭`. Exemples : `Réb2`, `C#2`, `sol3-7.5c`.
  Donner `--a4-hz` si et seulement si une note est demandée. Le décalage
  signé éventuel modifie la cible, pas la tolérance. Tempérament égal et
  ordre des opérations de `design_contract.target_quantity` :
  `A4_Hz * 2**((midi - 69) / 12 + décalage / 1200)`.
- Pour un toot, `5/2@d` (deux entiers strictement positifs) ou `1200c@d`
  (intervalle en cents, rapport `2**(cents / 1200)`). Le nom de la fenêtre
  drone après `@` est obligatoire, distinct de la fenêtre toot, sans second
  `@` ni joker. Une fenêtre nommée ne peut représenter les deux registres,
  même sur des lignes différentes. La cible reste un `frequency_ratio`
  relatif au **drone observé**.
  Une cible de drone n’est pas nécessaire et ne remplace jamais cette observation.
- Tolérance non négative explicite : `15c` pour les deux types, `1Hz` pour une
  hauteur, `0.01r` pour un écart absolu de rapport (unité `1`). Zéro est admis.
  Point décimal, pas d’espace devant l’unité. Écrire `70Hz` et `5c` pour les
  entiers JSON 70 et 5 ; `70.0Hz` et `5.0c` donnent des flottants, ce qui
  change l’empreinte. Les hauteurs calculées et les rapports sont des flottants.

La demande passe la validation structurelle de T13 avant toute sortie.
Identifiants imprimables de 1 à 160 caractères, sans blanc extérieur ; six
champs de cible de 512 caractères maximum chacun. Jusqu’à 32 candidats,
32 configurations par candidat, 32 scénarios, 32 cibles, 2 048 lignes
au total et 1 Mio par demande. Nombres non nuls de module 1e−100 à 1e100.
Ni ancrages, ni accès au jeu, ni timbre, ni verdict déduits des hauteurs.

## De la saisie au diagnostic, sur documents synthétiques uniquement

Ce bloc Python est autonome depuis la racine du dépôt. Le producteur, la
table, ses ancrages et ses signaux sont **entièrement fictifs**. Le bloc
fabrique ces documents pour le test ; la commande de préparation ne le fait
jamais. Sur des données réelles, utiliser des ancrages vérifiés indépendamment.

```python
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from tools.configuration_evidence import digest

cli = [sys.executable, "-B", "-m"]
args = [
    "--design", "fixed", "--candidate", "A", "fixe", "--scenario", "s",
    "--quantifier", "shared", "--policy", "p", "--model", "m",
    "--protocol", "pr", "--level", "declared",
    "--base-sha", "1"*40, "--base-tree", "2"*40, "--a4-hz", "440",
    "--target", "ton", "drone", "d", "Do♯2+2c", "1Hz", "hard",
    "--target", "bas", "toot", "*", "5/2@d", "15c", "hard",
    "--target", "haut", "toot", "*", "1611c@d", "15c", "hard",
]
data = subprocess.check_output([*cli, "tools.musical_request", *args])
v = "dcalc.configuration_evidence."
scope = dict(candidate_or_assembly_id="A", configuration_id="fixe", scenario_id="s",
             control_policy_id="p", model_id="m", protocol_id="pr", evidence_level="declared")

def point(window, register, start, hz):
    return dict(kind="played_frequency", unit="Hz", value=hz, status="observed",
                provenance="inferred", register_id=register, window_or_path_id=window,
                signal_id=digest("signal synthétique"), start=start, stop=start+100,
                artifact_sha256=digest([window, hz]))

points = [point("d", "drone", 0, 70), point("i", "toot", 100, 175*2**(12/1200)),
          point("j", "toot", 200, 175*2**(-8/1200))]
table = dict(schema=v+"table.v1", producer_sha="3"*40, scope=scope, observations=points)
with TemporaryDirectory() as folder:
    root = Path(folder).resolve()
    (root/"demande.json").write_bytes(data)
    raw = json.dumps(table).encode()
    (root/"table.json").write_bytes(raw)
    source = dict(kind="table", scope=scope, producer_sha=table["producer_sha"],
                  path=str(root/"table.json"), sha256=sha256(raw).hexdigest())
    anchors = dict(schema=v+"anchors.v1", request_sha256=digest(json.loads(data)), sources=[source])
    (root/"ancrages.json").write_text(json.dumps(anchors), encoding="utf8")
    subprocess.run([*cli, "tools.configuration_evidence", "--request", str(root/"demande.json"),
                    "--anchors", str(root/"ancrages.json"), "--diagnostic"], check=True)
```

Les deux toots peuvent servir à `bas`, mais seul `i` convient à `haut`.
Le diagnostic doit donc retenir `j` pour `bas` et `i` pour `haut`, avec
la même référence `d` de 70 Hz. Ce résultat porte uniquement sur la table.

## API Python standard

```python
from tools.musical_request import prepare, preview

receipt = prepare(design="adjustable", candidates=[("A", "court", "long")],
                  scenarios=["s", "t"], quantifier="per_scenario", policy="p",
                  model="m", protocol="pr", level="declared",
                  base_sha="1"*40, base_tree="2"*40, a4_hz=440,
                  targets=[("ton", "drone", "d", "Ré2", "5c", "hard"),
                           ("haut", "toot", "*", "1200c@d", "0.01r", "optional")])
print(preview(receipt))
request = receipt["request"]
```

`prepare` prend des listes ou tuples ordonnés. Le diapason peut être
un nombre ou sa représentation textuelle. Une entrée invalide lève
`ValueError`. La demande peut être transmise à `evaluate(request, anchors)`.
