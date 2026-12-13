# Choisir un réglage qui supporte des écarts de fabrication

Une coulisse commune à deux pavillons doit garder le même repère avec les deux
pièces. Avancer le repère pour un pavillon déplace aussi l'autre montage.
Une même coupe peut aussi affecter les deux positions. La commande
`tools.assembly_robust` compare ces effets sur chaque montage demandé.
Elle est facultative et conserve les modèles et les seuils du projet.

Il y a deux décisions distinctes.

1. **Conception** — quels repères ou quelles dimensions peut-on déplacer ensemble, et de combien ?
2. **Fabrication** — à chacun de ces réglages, quels écarts subis par les pièces faut-il essayer ?

La recherche garde les exigences obligatoires séparées. Elle montre les
échecs corrigés et les nouveaux problèmes pour chaque projection, critère
et scénario. Une bonne moyenne ne peut effacer un échec.

## Premier essai sans calcul acoustique

Depuis la racine du dépôt, dans l'environnement Python du projet sous POSIX,
utiliser des dossiers de sortie neufs. Les chemins ci-dessous sont relatifs à
cette racine. Le corps fixe utilise une contrainte géométrique.

```sh
AP=project_specs/examples/assembly_play
F=project_specs/examples/played_search
python -B -m tools.assembly_robust prepare --config "$F/config.yaml" \
  --assembly "$F/assembly.yaml" --request "$F/assembly_request.yaml" \
  --search "$AP/fixed_robust.yaml" --tolerances "$AP/fixed_tolerances.yaml" \
  --output-dir essai-fixe --text
python -B -m tools.assembly_robust check --prepared essai-fixe --text
python -B -m tools.assembly_robust run --prepared essai-fixe --output-dir resultats-fixe --text
```

Le réglage central et ses deux voisins partagent trois scénarios. Le fichier
de recherche déplace la longueur de 1,6 mm dans les deux sens. La fabrication
ajoute une erreur de coupe de ±1 mm. Les bornes de recherche et les limites
obligatoires de l'instrument restent distinctes.

Voici un aperçu d'une coulisse avec deux variables et un produit de quatre
réglages sur deux montages. `--dry-run` contrôle les entrées, la géométrie
et les budgets sans lancer le solveur ni créer de dossier de destination.

```sh
S=project_specs/examples/assembly_path
python -B -m tools.assembly_robust prepare --config "$S/config.yaml" \
  --assembly "$S/assembly.yaml" --request "$S/request.yaml" \
  --search "$AP/slider_robust.yaml" --tolerances "$AP/slider_tolerances.yaml" \
  --dry-run --text
```

## Comparer les réglages du kit

Reprendre les variables et la sélection du
[parcours à quatre montages](ASSEMBLY_PLAY_01.md#enchaîner-la-conception-et-les-essais-sur-quatre-montages).
Le [premier audit](ASSEMBLY_STUDY_01.md#vérifier-la-sensibilité-de-la-sélection-passive)
porte sur un seul choix. Ici, on repart du même choix vérifié et des variables
de la demande originale. Chaque candidat conserve les pièces, le sens de la
coulisse et l'alternative du catalogue.

```sh
J="$ROOT/recherche"
D="$ROOT/resultats"
E="$ROOT/retenu"
python -B -m tools.assembly_robust prepare --config "$CONFIG" --assembly "$A" \
  --request "$R" --selected-dir "$ROOT/selection" --search "$AP/robust.yaml" \
  --tolerances "$AP/stress.yaml" --output-dir "$J" --text
python -B -m tools.assembly_robust run --prepared "$J" --output-dir "$D" --text
python -B -m tools.assembly_robust report --prepared "$J" --result-dir "$D" --text
```

Pour fractionner le calcul, ajouter `--limit 1` au premier `run` puis
`--resume` aux appels suivants avec les mêmes dossiers. La limite porte
sur les **nouveaux** candidats. Le code de sortie 1 indique une campagne
encore partielle, 2 un refus, 0 une opération terminée même si aucun candidat
ne convient. Sans `--text`, le résultat est un document JSON.

Un arrêt entre candidats permet de repartir des audits terminés. Les sources,
les fichiers préparés, les plans et les reçus de clôture sont relus. La reprise
n'écrase aucun essai. Après interruption au milieu d'un audit, garder les traces
pour diagnostic et lancer une campagne dans une nouvelle destination.
Un dossier incomplet ou modifié interdit le classement définitif et l'export.

### Ce que montrent les trois essais

Les valeurs ci-dessous proviennent du calcul passif de l'exemple. Le départ
est la sélection à l'évaluation 17. On conserve les quatre cibles à ±0,15 Hz
et les deux pavillons. Les écarts de ±3 mm sont un **test amplifié** sur la
longueur du tube intérieur et celle du pavillon large. Les positions des
repères ne varient plus pendant le contrôle d'un candidat.

| Décalage court / long | Nominal | Écarts séparés | Écarts conjoints | Pire marge |
|---|---:|---:|---:|---:|
| Départ | 4/4 | 16/16 | 14/16 | −0,02894 Hz |
| −1,70 / +1,25 mm | 4/4 | 16/16 | 16/16 | +0,01215 Hz |
| +1,70 / −1,25 mm | 4/4 | 14/16 | 12/16 | −0,07001 Hz |

Les deux échecs initiaux concernent le pavillon large. Avec les deux pièces
allongées, la position courte passe de 59,22106 à 59,26215 Hz pour une
limite basse de 59,25 Hz. Avec les deux pièces raccourcies, la position
longue passe de 57,56531 à 57,53573 Hz pour une limite haute de 57,55 Hz.
La position longue avec le pavillon compact s'éloigne en revanche de sa
cible de 59 Hz, passant de 59,00193 à 58,97179 Hz au nominal. Elle reste
dans la tolérance. Tous les nombres sont arrondis après comparaison.

Le pavillon large n'est pas monté dans les deux configurations compactes.
Changer sa coupe y répète donc certains profils. Les 108 projections
demandées incluent ces répétitions. Pour chaque fréquence et rapport résolu, le lecteur vérifie l'estimation
de convergence à partir du spectre initial et des deux raffinements enregistrés,
y compris la conversion en cents. Ces contrôles numériques ne mesurent pas
l'erreur physique du modèle. La marge de 0,01215 Hz reste faible et ne garantit
aucun comportement entre les points essayés.

Pour comparer le jeu sur **tous** les réglages passivement admissibles,
utiliser la [comparaison entre variantes](ASSEMBLY_COMPARISON_01.md).
Elle conserve aussi les réglages qui ne sont pas premiers au classement passif.

## Conserver le réglage et le contrôler de nouveau

L'export exige le nom explicite d'un candidat admissible sur la grille passive
après une recherche terminée. Les ex æquo restent visibles. Le classement
est recalculé en relisant les audits, même si un rapport précédent existe.

```sh
python -B -m tools.assembly_robust export --prepared "$J" --result-dir "$D" \
  --candidate candidate_002 --output-dir "$E" --text
python -B -m tools.assembly_robust verify --prepared "$J" --result-dir "$D" \
  --candidate candidate_002 --export-dir "$E" --text
python -B -m tools.assembly_play prepare --config "$CONFIG" \
  --assembly "$E/assembly.json" --request "$E/request.json" \
  --program "$AP/search.yaml" --dry-run --text
```

Le dossier contient les pièces retenues, une demande sans degrés de liberté
pour la suite du jeu, la demande d'origine avec ses relations physiques et
un reçu `selection.json`. Les projections et leurs critères sont identiques.
La dernière commande prépare uniquement les contrôles du jeu. Les trois
hauteurs jouées de l'exemple, dont deux obligatoires, restent à examiner.

On peut ensuite demander un autre ensemble d'écarts. Déclarer ce second
audit en mode `nominal`, sur les pièces exportées et **avec les relations
de la demande originale**. La [seconde grille](examples/assembly_play/check_grid.yaml) fixe
±1,5 mm pour le tube et ±2,5 mm pour le pavillon. Le réglage retenu passe
les 36 contrôles passifs, dont 32 sur des écarts de stock différents de
ceux de la recherche. La plus faible marge vaut environ 0,06268 Hz.
L'incertitude sur le jeu reste entière.

```sh
python -B -m tools.assembly_study tolerances --config "$CONFIG" \
  --assembly "$E/assembly.json" --request "$E/original_request.json" \
  --tolerances "$AP/check_grid.yaml" --output-dir "$ROOT/grille2"
python -B -m tools.tolerance_audit --job "$ROOT/grille2/job.json" --output-dir "$ROOT/audit2"
python -B -m tools.assembly_robust verify --prepared "$J" --result-dir "$D" \
  --candidate candidate_002 --export-dir "$E" \
  --audit-prepared "$ROOT/grille2" --audit-result-dir "$ROOT/audit2" --text
```

Le contrôle complémentaire garde son propre verdict, y compris si un échec
apparaît. `additional.new_scenarios` et `additional.repeated_scenarios`
comparent les déplacements prescrits champ par champ en unités SI, même
si les identifiants, les groupes ou les unités changent. Deux déplacements
du stock peuvent aboutir au même conduit visible. Un point nouveau
indéterminé reste indéterminé.

## Composer et lire une recherche

- `mode: nominal` dans les tolérances démarre sur l'assemblage fourni, sans
  choisir arbitrairement la première entrée du catalogue. `mode: selected`
  exige un dossier validé par `assembly_path`.
- Chaque direction de [robust.yaml](examples/assembly_play/robust.yaml)
  associe un ou plusieurs identifiants de variables à des déplacements
  signés en m, cm ou mm. Les `levels` sont des multiplicateurs entiers non
  nuls et distincts. Les variables absentes restent fixes. Les relations
  dérivées sont recalculées et les liaisons et verrous sont contrôlés.
- Le centre est toujours le premier candidat. Avec *d* directions et *n*
  niveaux, `axes` demande 1 + d × n points et `grid` en demande (1 + n)ᵈ.
  Cette option est indépendante de `sampling` dans les tolérances.
  `max_candidates` couvre tous les points, centre et rejets compris,
  dans la limite de 16. Les exclusions répertorient doublons, bornes,
  relations, géométries et valeurs impossibles à représenter exactement.
  L'identifiant `candidate_003` peut ainsi correspondre au dossier `trial-002`.
- Le calcul de coût additionne les minima des grilles avant toute évaluation
  acoustique. La campagne refuse plus de 4 096 projections ou le dépassement
  d'un des plafonds natifs cumulés de grilles minimales. Les plafonds de temps,
  mémoire, travail effectif et sortie de chaque audit restent individuels.
  Une borne basse ne promet pas que tous les calculs tiendront dans le budget.
- Les minimums portent sur les obligations calculables de géométrie et
  de résonance passive. Chaque marge est divisée par sa propre tolérance
  dans la même unité. `nominal_best` maximise la plus petite marge au nominal
  et peut inclure un candidat en échec ailleurs. `passive_best` maximise
  la plus petite marge sur toute la grille parmi les admissibles. `pareto`
  conserve les admissibles qu'aucun autre ne domine sur les deux marges.
  Une incertitude sur une obligation calculable empêche de conclure à sa réussite.
- `witnesses` exige toutes les obligations sur la grille, jeu compris.
  `request_fully_covered` concerne la portée contrôlée, y compris les
  observations et les demandes continues. Une résonance passive ne prouve
  ni l'accès à un toot, ni le timbre, ni une hauteur jouée. Aucun résultat
  ne constitue une certification de robustesse continue ou un optimum global.
