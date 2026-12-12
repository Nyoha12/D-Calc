# POSITION-MARKS-01 — retrouver une position à l’atelier

**Quelle cote reporter, sur quel tube ?** Ajouter `--workshop` à la commande
de [fiche de réglages](POSITION_SHEET_01.md). Lire d’abord le verdict, le
candidat et le scénario. Pour chaque rôle, la flèche donne la position à
prendre, suivie du verrou éventuel, de la configuration de l’assemblage,
de la longueur totale déployée et des fréquences jouées retenues.

Sur chaque coulisse, les pièces sont nommées de la bouche vers le pavillon.
**Reporter le recouvrement sur le tube intérieur**, en partant du bout qui
s’insère. À l’assemblage, aligner ce trait avec le bord du tube extérieur.
La cote **q** désigne la longueur du tube extérieur non recouverte par
l’intérieur. Ce n’est ni le recouvrement ni une course depuis la butée.
Les longueurs de stock ne s’ajoutent pas à la longueur déployée.

Pour retenir aussi les rôles, cibles et verrous puis tout rouvrir en une
commande : [enregistrer le programme](POSITION_PROGRAM_01.md).

## Premier essai autonome

Depuis la racine du dépôt, avec le Python du projet, exécuter ce bloc.
Il fabrique des **preuves fictives** dans un dossier temporaire, utilise
[l’assemblage fourni](examples/adjustment_policy/assembly.json), affiche
la fiche atelier, enregistre les liens puis les rouvre. Aucun fichier
préparatoire ni édition de JSON. Les notes ne sont pas calculées à
partir de l’assemblage. Les noms de position et de configuration diffèrent.

| Rôle → position | Configuration | Total déployé | q | Recouvrement à tracer | Bourdon / toot |
| --- | --- | ---: | ---: | ---: | ---: |
| bas → z | long | 730 mm | 300 mm | 180 mm | 70 / 175 Hz |
| haut → r (verrouillé) | short | 530 mm | 100 mm | 380 mm | 74 / 185 Hz |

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

with TemporaryDirectory() as folder:
    root = Path(folder).resolve()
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
    links = str(root/"reperes.json")
    first = subprocess.check_output([*cli, "--workshop", "--bind", "A", "z", assembly, "long",
                                     "--bind", "A", "r", assembly, "short", "--save-marks", links])
    print(first.decode("utf8"))
    again = [*cli, "--marks", links]
    assert subprocess.check_output(again) == first
    report = json.loads(subprocess.check_output([*again, "--json"]))
    assert report["sheet"] == json.loads(subprocess.check_output([*cli, "--json"]))
    assert [m["deployed_length_mm"] for m in report["marks"]] == [730, 530]
    assert [m["slides"][0]["overlap_mm"] for m in report["marks"]] == [180, 380]
```

## Avec vos documents existants

1. **Lire les choix sans cotes.** Ajouter `--workshop` à votre commande
   habituelle. Les positions sans lien portent « repères non renseignés ».
   Une absence ne vaut jamais zéro. Un instrument fixe lié porte sa longueur
   et « sans coulisse ».
2. **Lier les positions.** Répéter `--bind CANDIDAT POSITION ASSEMBLAGE CONFIGURATION`.
   Les deux premiers noms appartiennent à la demande ; les deux derniers
   désignent le fichier de géométrie et une de ses configurations.
   `--save-marks` est facultatif. Choisir un fichier neuf dans un dossier existant.
3. **Rouvrir.** Garder la demande, les ancrages et les preuves ; remplacer
   les options de liaison et de sauvegarde par `--marks FICHIER`. Ces options
   activent la vue atelier. Aucune sauvegarde ou réouverture automatique.

Exemple de première liaison si les documents correspondent au tableau :

```sh
python -B -m tools.position_sheet --request demande.json --anchors ancrages.json --reuse-sources --slot bas --slot haut --lock haut r --target haut ton 74Hz 0Hz --prefer 0 bas ton --workshop --bind A z project_specs/examples/adjustment_policy/assembly.json long --bind A r project_specs/examples/adjustment_policy/assembly.json short --save-marks reperes.json
```

Pour la réouverture :

```sh
python -B -m tools.position_sheet --request demande.json --anchors ancrages.json --reuse-sources --slot bas --slot haut --lock haut r --target haut ton 74Hz 0Hz --prefer 0 bas ton --marks reperes.json
```

Pour le détail, ajouter `--json` à la réouverture. Pour la fiche longue
en français, retirer les options d’atelier. Les liens portent sur les
positions du catalogue : on peut modifier les rôles, verrous, préférences
ou le budget de visite sans refaire les liens. Si la position retenue
change, seules ses propres cotes peuvent s’afficher.

## Interpréter le verdict

- Une recommandation est démontrée **selon les critères du catalogue
  discret** uniquement si le classement a un unique candidat en tête.
  Les affectations ex æquo restent possibles. Le texte en donne le nombre
  et illustre la première de chaque groupe. Si plusieurs candidats sont
  ex æquo, lire chacun séparément, kit compris.
- Un choix provisoire est le meilleur observé, sans optimalité démontrée.
  Sans préférence ou sans score complet, le témoin atteste la faisabilité.
  En l’absence de témoin complet, aucune affectation partielle n’est proposée.
- Avec un réglage commun, conserver la même affectation dans tous les
  scénarios. Avec un réglage par scénario, choisir chaque affectation
  complète pour **le même candidat**.
- Les Hz sont ceux des observations jouées retenues, jamais ceux d’un
  pic passif. Pour un rapport, lire les Hz du toot et de son bourdon.
  Si plusieurs exigences portent sur un même registre, leurs noms
  distinguent les valeurs, les absences et les éventuels dépassements,
  même si une observation sert deux fois. Le signe ≈ signale un arrondi.
- La liaison à la géométrie est **déclarée par l’utilisateur**. Elle ne
  prouve pas l’origine acoustique des observations. Ces cotes nominales
  ne garantissent ni justesse, ni continuité de la coulisse, ni accès au
  toot, ni timbre, ni tolérances de fabrication.

## Liens, contrôles et erreurs

Le fichier local `dcalc.position_marks.bindings.v1` conserve les associations
et leurs empreintes. C’est le seul document produit qui contient les chemins
d’assemblage, relatifs au dossier du fichier de liens lorsque possible,
sinon absolus. Aucun chemin d’archive de preuve. La somme de contrôle du
document détecte les altérations accidentelles, ce n’est pas une signature
d’auteur. À la réouverture, les preuves sont réadmises et toutes les cotes
liées sont régénérées avec la géométrie native. Le fichier ne fournit
aucune cote à appliquer directement.

| Cas | Suite à donner |
| --- | --- |
| Repères partiels | Les liens présents restent valables. Pour compléter le fichier, redonner tous les `--bind` et choisir un nouveau nom. |
| Liens refusés | Vérifier les noms exacts et le type fixe/coulisse. Un seul fichier d’assemblage par candidat, une seule configuration par position et réciproquement. |
| Empreinte modifiée | Rouvrir les documents d’origine ou établir explicitement de nouveaux liens pour les nouveaux documents. |
| Création refusée | Choisir un chemin neuf dans un dossier existant, sans lien symbolique. `--marks` exclut `--bind` et `--save-marks`. |

Limites : 64 associations, 16 fichiers d’assemblage JSON ou YAML de 2 Mio
au plus chacun, fichier de liens JSON de 1 Mio au plus. Les liens symboliques
sont refusés aussi pour les fichiers d’entrée de l’atelier. Les quotas de
la fiche restent applicables ; rapport et texte strictement inférieurs à
8 Mio chacun, saut de ligne compris. Code 0 : vue produite, y compris sans
témoin ; 2 : syntaxe, plan, liens, géométrie ou quota refusés ; 3 : lecture
de la demande ou des preuves refusée. Sans lien, la bibliothèque standard
suffit. Les assemblages demandent l’environnement Python du projet.

## API et détail vérifiable

`tools.position_marks.build_workshop(request, anchors, *, bindings=(), marks=None, save_marks=None, **options)`
accepte les options habituelles de `build_sheet` et une liste de quadruplets
dans l’ordre de `--bind`, ou un chemin `marks`. L’admission des preuves se
fait une fois via `build_sheet`. `render_workshop(report)` génère le texte
sans relire de fichier.

Dans `dcalc.position_marks.report.v1`, `sheet` contient la fiche originale
intégrale ; `origin: user_declared` qualifie le lien, pas les preuves.
`pins` reprend les empreintes SHA-256 de la demande, des ancrages, des
sources, des reçus et des observations. Chaque élément de `marks` relie
`candidate_or_assembly_id` et `position_id` à `assembly_id` et
`configuration_id`, avec les empreintes des octets `assembly_file_sha256`,
de l’assemblage natif `assembly_sha256` et du profil généré `profile_sha256`.
`deployed_length_mm` est la longueur totale. `pieces` distingue les stocks
(`stock_length_mm`) des cotes des coulisses dans `slides` : bloc, pièces
intérieure et extérieure, orientation, `q_mm`, `overlap_mm`, `deployed_mm`
pour le bloc seul. Seules les associations explicites figurent dans `marks`.
