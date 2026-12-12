# CONFIGURATION-EVIDENCE-01 — conformité sur preuves acquises

Cette commande facultative lit une demande et des preuves figées. Elle ne lance
ni solveur ni ajustement, ne charge pas de séries numériques et ne modifie aucun
dossier. Elle n'ajoute pas de cible, de coefficient, de score ou de calibration.
Le module d'entrée `tools.configuration_evidence` expose aussi `evaluate(request,
anchors, *, relaxations=None)` et `digest(objet)`. Il charge les deux fichiers
Python voisins du dépôt par chemin pour éviter les imports scientifiques des
initialiseurs historiques. Python standard suffit à cette entrée.

## Exemple public reproductible

Depuis la racine du dépôt, exécuter ce bloc Python. Tout est synthétique,
y compris les identifiants Git et les empreintes des signaux du producteur
fictif. Le répertoire temporaire est automatiquement supprimé. La demande
prescrit deux intervalles proches : le choix du premier toot admissible
laisserait le second sans observation. Seule l'affectation globale −8 puis
+12 cents satisfait les deux. L'accès physiologique reste indéterminé.

```python
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from tools.configuration_evidence import digest, evaluate

version = "dcalc.configuration_evidence."
model = dict(control_policy_id="p", model_id="m", protocol_id="pr",
             evidence_level="declared")
scope = dict(candidate_or_assembly_id="A", configuration_id="fixe",
             scenario_id="s", **model)
def interval(name, cents):
    return dict(requirement_id=name, role="frequency_ratio", unit="1",
                target=2.5 * 2**(cents/1200), tolerance=15, tolerance_unit="cent",
                hard=True, register_id="toot", window_or_path_id=None,
                reference_window_id="d", **model)
access = dict(requirement_id="accès", role="accessibility", unit="1",
              target=1, tolerance=0, tolerance_unit="1", hard=False,
              register_id="toot", window_or_path_id=None,
              reference_window_id=None, **model)
request = dict(schema=version+"request.v1", base_sha="1"*40, base_tree="2"*40,
               design="fixed", scenarios=["s"], quantifier="shared",
               candidates=[dict(candidate_or_assembly_id="A", configurations=["fixe"])],
               requirements=[interval("bas", 0), interval("haut", 25), access])
def point(name, start, hz):
    return dict(kind="played_frequency", unit="Hz", value=hz, status="observed",
                provenance="inferred", register_id="drone" if name == "d" else "toot",
                window_or_path_id=name, signal_id=digest("signal synthétique"),
                start=start, stop=start+100, artifact_sha256=digest([name, hz]))
table = dict(schema=version+"table.v1", producer_sha="3"*40, scope=scope,
             observations=[point("d", 0, 70), point("i", 100, 175*2**(12/1200)),
                           point("j", 200, 175*2**(-8/1200))])
with TemporaryDirectory() as folder:
    root = Path(folder).resolve()
    data = json.dumps(table).encode()
    (root/"table.json").write_bytes(data)
    source = dict(kind="table", path=str(root/"table.json"), sha256=sha256(data).hexdigest(),
                  scope=scope, producer_sha=table["producer_sha"])
    anchors = dict(schema=version+"anchors.v1", request_sha256=digest(request), sources=[source])
    assert evaluate(request, anchors)["selection"] == "A"
    (root/"demande.json").write_text(json.dumps(request), encoding="utf8")
    (root/"ancrages.json").write_text(json.dumps(anchors), encoding="utf8")
    subprocess.run([sys.executable, "-B", "-m", "tools.configuration_evidence",
                    "--request", str(root/"demande.json"), "--anchors",
                    str(root/"ancrages.json"), "--text"], check=True)
```

Sans `--text`, la sortie standard est le JSON `dcalc.configuration_evidence.report.v1`.
Code 0 : au moins un candidat conforme ; 1 : aucun candidat démontré conforme
(consulter les états) ; 2 : demande contradictoire ou syntaxe CLI incorrecte ;
3 : lecture refusée, dont intégrité, format d'échange et budgets de lecture.
Un refus n'est pas une conclusion acoustique. L'API lève `ValueError` en cas
de preuve rejetée. Elle détache les données du rapport par copie JSON, sans
modifier les entrées. Le rapport contient la demande d'origine et son empreinte,
les ancrages, les reçus de lecture, les observations et les résultats détaillés.

## Demande v1 et portée

Les champs de l'exemple sont obligatoires et les champs étrangers sont refusés.
Les SHA Git de base et de producteur sont 40 caractères hexadécimaux minuscules.
La base et l'arbre de la demande sont déclarés, sans requête Git. Les SHA-256
sont sur 64 caractères. `digest` hache le JSON Python trié, ASCII, séparateurs
`(',', ':')`, sans NaN. Les empreintes de fichiers portent sur leurs octets.
Les objets JSON lus sur disque refusent les clés répétées, les non-finis et les
booléens en guise de nombres. Un identifiant est une chaîne imprimable de 1 à
160 caractères sans blanc en bordure.

- `design` : `fixed` (une configuration par candidat), `adjustable` ou `kit`.
  Un candidat ou assemblage possède ses propres configurations statiques. Les
  scénarios sont communs. Un identifiant de configuration désigne **un seul**
  réglage physique ; deux réglages incompatibles exigent deux identifiants.
- La portée d'une exigence s'étend à chaque triplet candidat, configuration,
  scénario. Les quatre identifiants de `model` dans l'exemple doivent coïncider
  exactement avec ceux de la source. Une même politique est requise pour toutes
  les obligations dures ; la commande de réglage ne fournit aucune observation.
- Chaque `requirement_id` est unique. `hard` est booléen ; au moins une exigence
  est dure. Pour une cible imposée, `window_or_path_id` désigne la fenêtre ou
  le chemin ; `null` ouvre l'affectation. `register_id` vaut `null` si non
  applicable. Pour une hauteur jouée ou un rapport, il est obligatoire.
  Seul le rapport demande `reference_window_id` non nul (fenêtre `drone`).
- Unités : Hz pour `played_frequency`, `passive_peak`, `spectral_peak`,
  `state_local`, `acoustic_sample`, `acoustic_interval` ; Pa pour `activity` ;
  s pour `transition`, `maintenance` ; mm pour `geometry_interval`, `fabrication` ;
  `1` pour `frequency_ratio`, `accessibility`, `timbre`, `materials`,
  `cycle_stability`. Les grandeurs sans dimension autres que le rapport sont des
  indicateurs externes définis par le protocole, sans métrique implicite.
- La marge est la tolérance moins la valeur absolue de l'écart à la cible.
  La tolérance est positive ou nulle et dans l'unité déclarée ; `cent` est
  aussi admis pour les cinq rôles de hauteur/rapport de l'exemple et des pics
  (`played_frequency`, `frequency_ratio`, `passive_peak`, `spectral_peak`,
  `state_local`). L'écart vaut alors `1200 log2(valeur/cible)`. Les fréquences
  et rapports sont strictement positifs. Les calculs utilisent des flottants,
  sans marge cachée. Plage des réels d'entrée non nuls : 1e−100 à 1e100 en module.

## Ancrer un dossier REGISTER-TARGET-01 existant

Remplacer la source de table dans l'exemple par la structure suivante. Employer
`evidence_level="documentary"` aussi dans les exigences. Les variables de droite
proviennent du reçu d'acquisition **de confiance**, vérifié indépendamment du
dossier à relire. Le dictionnaire `registers` associe explicitement **chaque**
identifiant natif de fenêtre à son registre demandé. Aucun registre n'est déduit
d'une fréquence ou d'une cible.

```python
source = dict(kind="register_target", path=absolute_original_output_directory,
              sha256=sha256_of_execution_completed_json_bytes,
              context_sha256=expected_plan_context_sha256,
              producer_sha=expected_producer_software_sha,
              scope=scope, registers={"d": "drone", "i": "toot", "j": "toot"})
```

Le lecteur n'accorde pas confiance à des ancrages reconstruits automatiquement
par découverte. L'opérateur qui fournit `anchors` garantit la correspondance
entre demande, portée et artefacts. Un hash seul ne prouve ni l'auteur ni une
mesure. La provenance du producteur, y compris un ancien état Git non propre,
reste déclarée dans le reçu. Les plans et entrées externes historiques sont
liés par leurs empreintes consignées ; leurs fichiers d'origine et l'installation
du producteur ne sont pas rouverts ni recertifiés.

Sont lus les dossiers natifs v1 complets et clôturés `saved` ou `saved_state`,
à leurs chemins absolus canoniques d'origine. Le lecteur contrôle marqueurs,
reçu enfant, manifeste et fichiers engagés, plan et contexte du producteur,
résultat, source d'analyse, checkpoint final, enveloppes, compteurs, bilan
déclaré, séries hachées et reprise jusqu'à l'origine. Un parent de reprise
peut être dans un dossier frère partiel : le lien du checkpoint fils engage
le parent et l'instantané doit être identique. Une reprise ne requiert pas
la clôture de son parent interrompu. Les chemins lus sont revérifiés en fin
d'admission. La lecture suppose une archive locale stable et des ancrages
de confiance, pas un système de fichiers hostile.

Pour chaque fenêtre acquise, le support, le plateau, la durée et les liens aux
trames et sensibilités enregistrées sont contrôlés, y compris la trame terminale,
le retard sélectionné, la fréquence et la médiane observée. Une fenêtre native
non résolue conserve `null`. Seule la périodicité jouée déclarée est extraite ;
un pic spectral, un harmonique ou un mode local n'est jamais promu en note.
Ce contrôle documentaire ne décode pas les NPZ, ne recalcule ni les séries
ni l'analyse du signal et ne remplace pas le lecteur scientifique natif.
Une identité de support repose sur les empreintes du modèle et des entrées,
les paramètres, la suite des commandes et les bornes absolues en échantillons,
pas sur le dossier, le découpage ni les noms de fenêtres.

## Tables externes, portée et limites

Le fichier de table de l'exemple est le contrat complet. La source épingle
ses octets, son producteur et sa portée. Ses observations sont **déclaratives** :
`artifact_sha256` est une référence de provenance, le lecteur ne suit pas le
fichier brut externe. Le producteur garantit les identités physiques et le sens
des valeurs, unités, réglages et protocoles. Les tables ne doivent pas être
utilisées comme certificat natif. Une fausse déclaration cohérente, y compris
des signaux renommés sous de nouvelles empreintes, n'est pas détectable ici.

`kind` doit correspondre au rôle, sauf `frequency_ratio` calculé uniquement
à partir de deux `played_frequency` du même signal sur des supports disjoints.
`signal_id` désigne la série ou l'objet physique, `[start, stop)` son support
entier dans l'indexation du protocole (0 à 10¹²). Deux copies d'un même point
ne créent pas deux observations. Les provenances admises sont `sourced-code`,
`sourced-publication`, `sourced-data`, `inferred`, `to_calibrate`. Elles restent
distinctes du niveau de preuve requis ; une conformité à un protocole déclaré
n'est ni une calibration ni une adoption de matériau.

`status="observed"` exige une valeur numérique ; un statut `pass` fourni ne
constitue jamais une preuve. `unsupported`, `out_of_domain`, `unresolved` ou
`budget` imposent une valeur nulle au sens JSON. L'épuisement du budget source
donne `unresolved`. Une preuve absente reste indéterminée. Le lecteur ne déduit
aucune impossibilité physique. Des échantillons acoustiques ne certifient pas
un intervalle ; géométrie, stabilité, timbre et accès restent indépendants.

## Décision et bornes

Le rapport conserve `candidates[].cells[].rows[]` pour chaque exigence, avec
sa portée, ses indices de preuve, ses options et marges et, le cas échéant,
son choix. Les indices commencent à zéro dans `observations` ; chaque
`source_index` renvoie à `anchors.sources` et à `receipts`. Les identifiants
relient chaque ligne à l'exigence originale. Une violation observée sur la
fenêtre imposée est un échec. Aucun point dans la tolérance d'une cible libre
ne suffit pas à démontrer son échec. Les pics et hauteurs emploient un
appariement biparti maximal par chemins augmentants. Une arête est forcée
si son retrait réduit la cardinalité maximale. Les ambiguïtés et conflits
de recouvrement demeurent indéterminés ; le contrôle de recouvrement est
conservateur et ne recherche pas une nouvelle combinaison. Seule la cible
réserve un point ; une référence drone commune est partageable.

Les obligations dures sont affectées avant les facultatives. Dans chaque
cellule, un échec dur domine ; sinon toute obligation dure non satisfaite
bloque le succès. `per_scenario` demande pour chaque scénario une configuration
qui satisfait toutes les obligations à la fois. `shared` demande une même
configuration pour tous les scénarios. Un candidat est évalué seul, sans
emprunt à un autre assemblage. `status` global exprime l'existence d'au moins
un candidat conforme ; `selection` ne nomme que l'unique candidat conforme
si tous les autres sont en échec. En particulier, un concurrent inconnu
empêche de trancher. Aucun poids, classement de préférence ou score compensatoire.
L'argument API `relaxations=[{"requirement_id":"bas","proposed_tolerance":20}]`
conserve une proposition séparée, sans modifier la demande ni son évaluation.

Bornes de format : 32 candidats, 32 configurations chacun, 32 scénarios,
32 exigences et 2 048 lignes au total ; 64 sources, 128 points par table
et 512 observations cumulées ; 256 checkpoints par chaîne. La CLI limite
chaque document d'entrée à 1 Mio et la sortie à 8 Mio. Le lecteur limite les
artefacts JSON interprétés à 8 Mio chacun et les lectures cumulées à 768 Mio,
revérifications incluses. Une entrée hors format ou une archive non confirmée
n'est pas classée. Les tests publics utilisent des tables et mini-dossiers
synthétiques ; ils ne prouvent pas la validité scientifique d'une acquisition.
