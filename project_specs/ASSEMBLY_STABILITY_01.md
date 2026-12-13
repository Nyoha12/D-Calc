# Arrêter la recherche quand la note tient

Deux fréquences à −9 et +9 cents d’une cible de 70 Hz passent toutes deux
une tolérance de ±10 cents. Leur écart atteint pourtant 18 cents. Avec une
tenue demandée de 6 cents, D-Calc doit continuer à chercher dans le budget
disponible. Si la note suivante tient mais qu’une autre obligation échoue,
il doit encore continuer. Le premier candidat qui réunit toutes les conditions
peut arrêter la recherche.

Ces seuils illustrent une demande musicale. Ils restent à calibrer. La tenue
désigne ici la dispersion des fréquences dans des fenêtres prescrites.
L’accès au toot par un musicien, la stabilité de l’oscillation entre les
fenêtres et le timbre restent des questions distinctes.

Pour vérifier la même demande sur plusieurs réglages figés, voir la
[comparaison après contrôle de fabrication](ASSEMBLY_COMPARISON_01.md).

## Choisir une demande

| Instrument | Programme | Étude liée | Pour autoriser l’arrêt |
|---|---|---|---|
| Corps fixe | [fixed_stable.yaml](examples/assembly_play/fixed_stable.yaml) | [fixed_study.yaml](examples/assembly_play/fixed_study.yaml) | Drone à 70 Hz, ±10 cents, étendue maximale de 6 cents. La variation de pression reste observée. |
| Coulisse | [slider_stable.yaml](examples/assembly_play/slider_stable.yaml) | [slider_study.yaml](examples/assembly_play/slider_study.yaml) | 140 et 70 Hz, ±10 cents, étendue maximale de 5 cents à chaque position, octave finale à ±8 cents. |
| Kit | [kit_stable.yaml](examples/assembly_play/kit_stable.yaml) | [kit_stable_study.yaml](examples/assembly_play/kit_stable_study.yaml) | Sur le kit préparé selon le [guide des assemblages](ASSEMBLY_PLAY_01.md), tenir Ré3 à 8 cents près en étendue et respecter le rapport dirigé 5/6 à ±40 cents, en plus des autres obligations. |

Pour vérifier le premier programme depuis la racine du dépôt sous Linux,
avec l’environnement Python du projet, utiliser un nouveau dossier.
Les deux commandes contrôlent les entrées et le budget sans lancer de simulation.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
ROOT=$(mktemp -d)
AP=project_specs/examples/assembly_play
FIX=project_specs/examples/played_search
python -B -m tools.assembly_play prepare --config "$FIX/config.yaml" \
  --assembly "$FIX/assembly.yaml" --request "$AP/fixed_request.yaml" \
  --program "$AP/fixed_stable.yaml" --output-dir "$ROOT/fixe" --text
python -B -m tools.assembly_study check --prepared "$ROOT/fixe" \
  --study "$AP/fixed_study.yaml" --text
```

Dans un programme de recherche, les deux champs suivants vont ensemble
à la racine. Le chemin de l’étude est relatif au fichier du programme.

```yaml
witness_policy: study
study: fixed_study.yaml
```

Conserver `mode: search` et activer `stop_on_witness: true` dans `search`.
Prévoir au moins un groupe de répétitions obligatoire (`role: hard`).
Les [règles de définition des groupes](ASSEMBLY_STUDY_01.md) s’appliquent
aussi pendant la recherche. Les comparaisons entre montages sont facultatives.
Une étude seule ne peut déclencher l’arrêt d’un calcul purement descriptif.
Ce mode ne se combine ni avec une sélection figée ni avec des départs explicites.

Le programme préparé fixe les rôles, les registres, les fenêtres, les seuils,
le chemin et l’empreinte du contenu de l’étude. Conserver les sources à leur
emplacement. Pour essayer une autre tolérance ou un nouveau fichier, préparer
un autre dossier. Une étude révisée pourrait avoir conduit à un arrêt différent.

## Lire la décision

Le lancement explicite peut être coûteux. Après vérification du budget,
les commandes suivantes lancent le calcul puis relisent un dossier complet.

```sh
python -B -m tools.assembly_play run --prepared "$ROOT/fixe" --output-dir "$ROOT/jeu"
python -B -m tools.assembly_study report --prepared "$ROOT/fixe" \
  --study "$AP/fixed_study.yaml" --result-dir "$ROOT/jeu" --text
```

Le reçu de lancement indique l’état natif du calcul. Le témoin de `summary.txt`
correspond lui aussi aux seuls critères natifs. Le rapport relit les
acquisitions, reconstruit l’ordre des essais et vérifie la décision d’arrêt.

| Indicateur | Lecture |
|---|---|
| `witness` dans le programme | Premier candidat conforme au calcul natif. |
| `program_witnesses` | Candidats conformes au calcul natif et aux comparaisons obligatoires entre montages. |
| `study_witnesses` | Parmi les précédents, ceux qui satisfont aussi les dispersions obligatoires sur ce même candidat. |
| `progress.first_native`, `progress.first_complete` | Numéros des premiers témoins natif et complet dans l’historique vérifié, ou `null` en leur absence. |
| `progress.counts.extra_after_native` | Essais supplémentaires jusqu’au premier témoin complet, ou jusqu’au dernier essai lu si aucun ne convient. Indéterminé sans témoin natif. |
| `progress.counts.after_complete` | Essais déjà réalisés après le premier témoin complet lorsqu’il existe. |
| `progress.costs` | Historique observé et plafonds théoriques sans cache. La durée économisée et les essais futurs restent inconnus. |

En mode `study`, la décision d’un candidat conforme au sens natif porte
`mandatory_intervals` et `mandatory_repeats`. Seule la double satisfaction
permet `assembly_witness_found`. Un ensemble vide d’intervalles obligatoires
est satisfait. Une observation manquante ou hors limite reste visible dans
le bilan. Une fréquence obligatoire inconnue empêche de conclure à un succès.
Un rejet géométrique peut éviter toute simulation de jeu.

Le statut d’une exigence de hauteur couvre toutes ses fenêtres. Le bilan
indique aussi la décision locale de chaque fenêtre associée à un registre.
Une seule fenêtre hors tolérance peut donc expliquer l’échec du critère entier.

Le classement natif, les déplacements et les plafonds de calcul sont conservés.
L’arrêt indique qu’une solution a été trouvée parmi les candidats examinés.
Il ne garantit ni un optimum global ni une marge de fabrication. Pour comparer
plusieurs solutions dans un budget donné, conserver `stop_on_witness: false`
sans les deux champs ci-dessus et appliquer ensuite l’étude à la relecture.
Pour un dossier partiel, utiliser le [diagnostic des tentatives](ASSEMBLY_STUDY_01.md).
