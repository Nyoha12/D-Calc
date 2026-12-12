# POSITION-PROGRAM-01 — retrouver ses réglages sans ressaisie

**Une fois le programme enregistré**, une seule commande suffit depuis
la racine du dépôt, avec le Python du projet :

```sh
python -m tools.position_sheet --program concert.json
```

Ajouter `--summary` pour voir **ce qui était demandé** avant les réglages :
rôles, positions imposées, bourdon et toots, tolérances, intervalles, ordre
des préférences, limite de recherche et liens de montage. Choisir `--json`
à la place pour les preuves détaillées ou `--html fiche.html` pour ouvrir
ensuite la [fiche graphique autonome](POSITION_VIEW_01.md) dans un navigateur.
Sans option supplémentaire, on
retrouve exactement le texte de la fiche ou de l’atelier enregistré.

## Enregistrer une première fois

Ajouter `--save-program concert.json` à sa commande de
[fiche](POSITION_SHEET_01.md) ou d’[atelier](POSITION_MARKS_01.md).
Le fichier doit être neuf dans un dossier existant. Par exemple, avec la
demande et les ancrages de l’exemple ci-dessous :

```sh
python -m tools.position_sheet --request demande.json --anchors ancrages.json --reuse-sources --slot bas --slot haut --lock haut r --target haut ton 74Hz 0Hz --prefer 0 bas ton --bind A z project_specs/examples/adjustment_policy/assembly.json long --bind A r project_specs/examples/adjustment_policy/assembly.json short --save-program concert.json
```

Si des liens ont déjà été enregistrés, remplacer les deux `--bind` par
`--marks reperes.json` : garder alors ce fichier de liens. Avec des
`--bind` directs, aucun fichier de liens séparé n’est nécessaire.
`--save-program` et `--save-marks` ne s’emploient pas ensemble.

## Essai autonome, sans éditer de JSON

Exécuter le bloc depuis la racine du dépôt. Il prépare un **exemple fictif**
dans un dossier temporaire neuf et affiche les commandes pour le rouvrir
même après la fin du bloc. Le système peut nettoyer ce dossier ; pour le
conserver, indiquer **avant
l’essai** un répertoire personnel hors dépôt avec `mkdtemp(dir=...)`. Les valeurs 70 / 175 Hz et 74 / 185 Hz sont
prescrites, pas calculées à partir des tubes.

Le rôle haut est verrouillé sur `r`. La synthèse doit indiquer cette
contrainte, puis la longueur déployée de 530 mm et le recouvrement de
380 mm. Le rôle bas utilise `z`, déployé à 730 mm.

```python
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import mkdtemp
from tools.configuration_evidence import digest
from tools.musical_request import prepare

request = prepare(
    design="adjustable", candidates=[("A", "z", "r")], scenarios=["s"],
    quantifier="shared", policy="p", model="m", protocol="pr", level="declared",
    base_sha="1"*40, base_tree="2"*40,
    targets=[("ton", "drone", "d", "70Hz", "1Hz", "hard"),
             ("aigu", "toot", "t", "5/2@d", "0.1r", "hard")],
)["request"]
prefix = "dcalc.configuration_evidence."
assembly = "project_specs/examples/adjustment_policy/assembly.json"

def point(scope, register, window, start, hz):
    return dict(kind="played_frequency", unit="Hz", value=hz, status="observed",
                provenance="inferred", register_id=register, window_or_path_id=window,
                signal_id=digest(scope), start=start, stop=start+100,
                artifact_sha256=digest([scope, window, hz]))

root = Path(mkdtemp(prefix="dcalc-concert-")).resolve()
sources = []
for position, drone, toot in [("z", 70, 175), ("r", 74, 185)]:
    scope = dict(candidate_or_assembly_id="A", configuration_id=position, scenario_id="s",
                 control_policy_id="p", model_id="m", protocol_id="pr", evidence_level="declared")
    table = dict(schema=prefix+"table.v1", producer_sha="3"*40, scope=scope,
                 observations=[point(scope, "drone", "d", 0, drone),
                               point(scope, "toot", "t", 100, toot)])
    path = root / (position+".json")
    raw = json.dumps(table).encode()
    path.write_bytes(raw)
    sources.append(dict(kind="table", scope=scope, producer_sha=table["producer_sha"],
                        path=str(path), sha256=sha256(raw).hexdigest()))
anchors = dict(schema=prefix+"anchors.v1", request_sha256=digest(request), sources=sources)
(root/"demande.json").write_text(json.dumps(request), encoding="utf8")
(root/"ancrages.json").write_text(json.dumps(anchors), encoding="utf8")
cli = [sys.executable, "-B", "-m", "tools.position_sheet",
       "--request", str(root/"demande.json"), "--anchors", str(root/"ancrages.json"),
       "--reuse-sources", "--slot", "bas", "--slot", "haut", "--lock", "haut", "r",
       "--target", "haut", "ton", "74Hz", "0Hz", "--prefer", "0", "bas", "ton"]
concert = root / "concert.json"
first = subprocess.check_output([*cli, "--bind", "A", "z", assembly, "long",
                                 "--bind", "A", "r", assembly, "short", "--save-program", str(concert)])
again = [sys.executable, "-B", "-m", "tools.position_sheet", "--program", str(concert)]
assert subprocess.check_output(again) == first
report = json.loads(subprocess.check_output([*again, "--json"]))
assert [m["deployed_length_mm"] for m in report["marks"]] == [730, 530]
print(subprocess.check_output([*again, "--summary"]).decode("utf8"))
print(f'python -m tools.position_sheet --program "{concert}"')
print(f'python -m tools.position_sheet --program "{concert}" --summary')
print(f'python -m tools.position_sheet --program "{concert}" --html "{root / "fiche.html"}"')
```

## Que se passe-t-il à la réouverture ?

Le fichier est une **recette locale**, pas une archive autonome. Il renvoie
aux originaux et garde les options, pas un ancien verdict. La réouverture
vérifie la demande, les ancrages et les preuves, reprend la recherche des
positions dans la limite prévue et régénère les repères liés. Elle ne
relance pas de simulation acoustique. Le résultat doit retrouver son
empreinte initiale. Un programme sans solution reste ouvrable : sa
synthèse rappelle les objectifs même en l’absence de témoin complet.

| Situation | Action |
| --- | --- |
| Changer une cible, un verrou, un rang ou compléter les repères | Reprendre la commande initiale, modifier les options et choisir un nouveau nom avec `--save-program`. Aucun remplacement à la volée avec `--program`. |
| Documents introuvables ou modifiés | Remettre les originaux à leur emplacement. Si le changement était voulu, contrôler les nouvelles preuves avant de créer un autre programme. |
| Résultat différent | Vérifier les assemblages, les preuves et la version de D-Calc. Le programme ne remplace jamais ses références en silence. |
| Conflit d’options | `--program FICHIER` s’utilise seul ou avec un seul mode parmi `--summary`, `--text`, `--json` et `--html FICHIER.html`. |

Les chemins de la demande, des ancrages, des assemblages liés directement
et du fichier de liens sont enregistrés relativement au programme quand
possible. Les chemins internes à un fichier de liens restent relatifs à
ce fichier. Les preuves référencées dans les ancrages conservent leurs
**chemins absolus canoniques** : déplacer le programme seul ou copier le
dossier sur une autre machine ne transporte pas ces preuves. Ne pas
distribuer ces fichiers locaux comme des rapports publics. Les empreintes
détectent des altérations, pas l’identité de l’auteur ; n’ouvrir que des
programmes de confiance, puisqu’ils désignent des fichiers à relire.

## Détail et API

- `tools.position_program.save_program(path, request, anchors, *, workshop=False, bindings=(), marks=None, **options)`
  reçoit trois chemins et les options de `build_sheet` dont `slots` et
  `reuse_sources=True`. Les liaisons suivent `build_workshop`. Retourne le
  rapport complet après enregistrement.
- `open_program(path)` renvoie le rapport régénéré. `render_program(report)`
  restitue le texte initial ; `render_summary(report)` résume la demande
  et les réglages. Le rendu seul n’ouvre aucun fichier.
- `dcalc.position_program.v1` : `request`, `anchors`, `workshop`, `bindings`,
  `marks`, `options` (saisies originales, diapason et budget effectif),
  `pins` (empreintes du contenu JSON de la demande et des ancrages,
  des octets de fichier de liens éventuel et du rapport canonique),
  `document_sha256` et `schema`. Pas de commande exécutable. Les champs
  inconnus et liens symboliques sont refusés.
- Programme JSON de 1 Mio maximum, sorties strictement inférieures à
  8 Mio chacune. Les quotas de la fiche et de l’atelier restent applicables.
  Bibliothèque standard seule possible sans assemblage lié. Code 0 : vue
  produite ; 2 : syntaxe, programme ou options refusés ; 3 : lecture ou
  admission des preuves refusée.
