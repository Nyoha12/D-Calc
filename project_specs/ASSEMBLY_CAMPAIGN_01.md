# Comparer les variantes sur les mêmes écarts de fabrication

Pour choisir une coupe, on veut savoir si **la même variante** remplit
les obligations musicales à chacune des dimensions testées. La meilleure
marge passive peut appartenir à un autre instrument. D-Calc conserve les
deux résultats et indique les contrôles encore manquants.

## Faire le point sans simuler le jeu

Partir du dossier `$P` préparé dans [la comparaison au nominal](ASSEMBLY_COMPARISON_01.md).
Dans le même environnement, le premier appel suffit pour connaître le
nombre de contrôles, même si aucune grille de jeu n’a été préparée.

```sh
python -B -m tools.assembly_campaign --comparison "$P" --text
```

Dans l’exemple du corps fixe, trois variantes admises sont contrôlées
à trois dimensions chacune. Neuf points à deux pressions représentent
au plus 18 appels de trajectoire et 648 000 pas prescrits. Les trois
points nominaux sont déjà comptés dans ces neuf points. Une variante
refusée au contrôle passif reste visible, sans calcul de jeu prévu.
Si aucune n’est admise, le rapport de fabrication suffit et la comparaison
au nominal ne crée aucun dossier.

Le rapport en français donne les cotes, les verdicts et la suite proposée.
Sans `--text`, le JSON fournit aussi les empreintes des programmes et
les dossiers pris en compte. La commande lit les sources et les résultats.
Elle ne prépare aucune grille et ne lance aucun calcul de jeu.

## Joindre les grilles et les calculs disponibles

Pour préparer les écarts de la deuxième variante, suivre
[le contrôle sous écarts](ASSEMBLY_PLAY_GRID_01.md) jusqu’à la création
de `$G`. Un calcul nominal terminé peut être joint directement avec
`--result candidate_002 nominal "$ROOT/jeu2"`, même sans `--grid`.
Pour un écart, il faut joindre aussi la grille de la variante.

```sh
python -B -m tools.assembly_campaign --comparison "$P" \
  --grid candidate_002 "$G" --text
```

Après les deux calculs explicites du nominal et de la coupe plus courte
dans les dossiers `jeu2` et `court`, utiliser par exemple la commande suivante.

```sh
python -B -m tools.assembly_campaign --comparison "$P" \
  --grid candidate_002 "$G" --result candidate_002 nominal "$ROOT/jeu2" \
  --result candidate_002 axis1_minus "$ROOT/court" --text
```

Répéter `--grid` et `--result` pour chaque dossier supplémentaire ou
conserver ces associations dans un seul fichier JSON ou YAML.
Exemple de fichier `$ROOT/campagne.yaml` pour les mêmes dossiers.

```yaml
schema: dcalc.assembly_campaign.v1
comparison: comparaison
grids:
  - candidate: candidate_002
    prepared: grille
results:
  - candidate: candidate_002
    point: nominal
    directory: jeu2
  - candidate: candidate_002
    point: axis1_minus
    directory: court
```

```sh
python -B -m tools.assembly_campaign --inventory "$ROOT/campagne.yaml" --text
```

Dans ce fichier, les chemins relatifs partent de son dossier. Les listes
`grids`, `results` et `attempts` sont facultatives. L’inventaire remplace les options
de dossiers de la ligne de commande. Il peut être enrichi au fil du travail.
Chaque appel vérifie exactement ses entrées. Un résultat omis redevient
inconnu. Deux dossiers à la même adresse, un résultat incomplet fourni via
`--result`, une grille d’une autre comparaison ou une simple copie du rapport sont refusés.
Conserver les sources, les programmes et leurs résultats aux emplacements
d’origine. Le code de retour 0 indique un bilan lisible, y compris si aucun
instrument ne satisfait la demande. Le code 2 signale un refus.

## Conserver une tentative interrompue

Une position de coulisse peut échouer au contrôle de fidélité avant la
première simulation de jeu. Déclarer ce dossier avec `--attempt` quand
l’exécution native a publié une clôture **partielle**. Le lecteur vérifie
le programme de cette variante à ce point, la clôture et les compteurs.
Une tentative n’apporte ni note jouée, ni échec musical, ni preuve de toot.

```sh
python -B -m tools.assembly_campaign --comparison "$P" \
  --attempt candidate_001 nominal "$ROOT/partiel" --text
```

Le même inventaire peut conserver plusieurs tentatives distinctes puis
un résultat complet pour le même point. Par exemple, après un nouvel essai
ayant abouti dans le dossier `termine`, conserver les deux références.

```yaml
schema: dcalc.assembly_campaign.v1
comparison: comparaison
attempts:
  - candidate: candidate_001
    point: nominal
    directory: partiel
results:
  - candidate: candidate_001
    point: nominal
    directory: termine
```

Chaque tentative nécessite un dossier distinct. Le bilan refuse une copie de
la même clôture, un dossier complet présenté comme tentative, une tentative
présentée comme résultat ou une affectation à un autre programme. Pour un
écart de fabrication, joindre aussi sa grille. Une exécution en cours, annulée
ou sans clôture confirmée reste hors bilan. Pour le diagnostic seul, utiliser
`tools.assembly_study attempts` avec le programme préparé et son dossier de jeu.

Le point tenté reste sans verdict tant qu’il manque une étude complète.
Par défaut, le bilan suspend ce point et poursuit les autres. Une violation
obligatoire déjà prouvée ailleurs sur la variante peut d’abord le différer
avec `stop_on_violation`. Pour demander à nouveau des propositions pour
les points suspendus, ajouter `--retry-attempts` après examen des causes.
Cette option agit sur l’ensemble de la file, conserve les débits et ne lance
rien. Les plafonds et la politique continuent de s’appliquer.

| Champ JSON | Lecture |
|---|---|
| `attempts` | Dossiers partiels, empreintes, consommation, motifs par scénario et montage. |
| `evidence` | Études complètes uniquement, avec la consommation de chacune. |
| `usage.complete`, `usage.partial`, `usage.total` | Dossiers, ajustements et trajectoires lancés, pas débités et pas acceptés. |
| `budget.held` et `per_candidate[…].held_points` | Coût prescrit et liste des points suspendus après tentative. |
| `budget.window.attempted` | Débits des tentatives dans une fenêtre de budget explicite. |

Le coût restant inclut les points planifiés, différés et suspendus.
Une tentative de deux ajustements refusés débite deux ajustements,
aucune trajectoire et aucun pas. Une trajectoire lancée peut débiter son
quota sans avoir de pas acceptés. Ne pas additionner pas acceptés et débités.

## Décider du prochain calcul

| Élément du bilan | Ce qu’il indique |
|---|---|
| `decision.witnesses_nominal_play_and_passive_grid` | Le jeu au nominal et tous les contrôles passifs réussissent pour cette variante. |
| `decision.witnesses_on_tested_grid` | La même variante remplit en plus les obligations de jeu sur tous les écarts de la grille. |
| `budget.remaining` | Plafond sans cache des points sans résultat relu, y compris ceux qui sont différés. |
| `budget.planned` et `budget.deferred` | Répartition du reste en fonction de la politique choisie. Le compteur `candidates` désigne des couples variante et point. |
| `budget.queue` | File complète selon l’ordre choisi. Par défaut, les nominaux précèdent les écarts et les variantes alternent. |
| `next_action` | Module, opération et arguments suggérés. Chaque préparation ou calcul explicite exige en plus `--output-dir` et une destination neuve. |

La politique par défaut `complete` prévoit tous les points restants.
L’option `--policy stop_on_violation` diffère les autres points d’une
variante dès qu’une obligation échoue. Une inconnue ou une observation
facultative ne suffit jamais. Les résultats relus, les verdicts et les coûts
du travail restant sont identiques avec les deux politiques. Les limites
de calcul restent propres à chaque programme. Un point examiné peut avoir
été écarté avant toute trajectoire. Les plafonds ne mesurent donc ni la
consommation réelle ni le temps gagné.

Exemple synthétique avec deux variantes admises et trois cotes chacune.
Les deux nominaux satisfont la demande. À +1 mm, la variante en tête au
contrôle passif passe de 70 à 70,3 Hz entre deux fenêtres. La justesse
de chaque fenêtre reste dans ±10 cents autour de 70 Hz, mais l’écart
d’environ 7,4 cents dépasse la tenue demandée de 6 cents. Sur les trois
points non examinés, la politique facultative diffère la dernière coupe
de cette variante. Les deux autres restent à examiner. Si elles passent,
seule la seconde variante devient témoin sur la grille.

Le même raisonnement vaut pour toutes les positions d’une coulisse et
tous les montages d’un kit. La vérification ne réaccorde aucune position
et ne change aucune pièce pendant les essais. Une simple observation du
jeu ne donne aucun témoin. Une réussite ne démontre ni les valeurs entre
les points, ni l’accès au toot, ni le timbre ou une validation physique.
Les grandes campagnes restent soumises aux limites de lecture du processus.

## Répartir un budget limité

Sur le corps fixe, cinq contrôles de 72 000 pas représentent 360 000 pas
prescrits. Pour comparer ce que chaque ordre couvrirait avec cette enveloppe
et demander en priorité une grille complète après un tour au nominal, utiliser

```sh
python -B -m tools.assembly_campaign --inventory "$ROOT/campagne.yaml" \
  --order focus --max-points 5 --max-steps 360000 --text
```

| `--order` | Règle de parcours | Limite |
|---|---|---|
| `interleaved` (défaut) | Examiner tous les nominaux puis alterner les variantes à chaque écart. | Les dernières cotes arrivent tard. |
| `grouped` | Terminer les points d’une variante avant de passer à la suivante. | Les dernières variantes peuvent rester entièrement inconnues. |
| `focus` | Examiner les nominaux puis privilégier les grilles sans échec ni résultat non résolu, en commençant par celles qui ont le moins de points restants. | À égalité, la première variante du dossier reste favorisée. |

Avec `focus`, les grilles comportant une obligation non résolue viennent
ensuite, celles en échec en dernier. L’option `stop_on_violation` peut
toujours différer ces dernières. Les observations facultatives ne départagent
rien. Les variantes conservent leur ordre d’origine à égalité et les cotes
d’une même grille restent dans l’ordre prévu, nominal en tête.

Les plafonds `--max-points`, `--max-fits` (ajustements sans cache),
`--max-trajectories` (appels) et `--max-steps` se cumulent. Le plus
contraignant limite le nombre de points entiers proposés. Chaque dossier
de résultat fourni compte pour un point au coût prescrit, même si le calcul
a été interrompu par un contrôle préalable. Une préparation seule ne compte
pas. Reprendre le même inventaire enrichi et les mêmes plafonds après chaque
résultat. Omettre un dossier ferait disparaître à la fois son coût et son
verdict. Chaque dossier partiel déclaré consomme en plus une unité de
`--max-points` et les ajustements, trajectoires et pas effectivement
débités pour les trois plafonds correspondants. Même après un succès,
ces débits sont conservés si les tentatives figurent dans l’inventaire.
Par exemple, deux tentatives et une étude complète sur le même point
occupent trois unités du plafond mais un seul point examiné.
Les plafonds ne réservent aucune ressource et ne modifient pas les
quotas propres à chaque programme.

Pour l’exemple avec deux résultats déjà fournis, trois nouveaux points
au plus entrent dans le budget de cinq. À cinq dossiers, ou avec un plafond
nul, `next_action` est vide même si des points restent à examiner.
L’ordre et les plafonds ne changent aucun verdict. Le programme ne s’arrête
pas automatiquement au premier témoin.

En JSON, un ordre ou un plafond explicite ajoute `budget.window`.
`examined` chiffre les dossiers relus au coût prescrit. Les
`within.candidates` premières lignes de `budget.queue` entrent dans le
budget. `beyond` chiffre la suite de cette file. Cette somme est égale à
`budget.planned` et exclut le travail différé. `already_exceeded` signale
les plafonds déjà dépassés et `blocking_next` ceux qui empêchent d’ajouter
un point au préfixe. Pour chaque ordre, `by_order` donne les variantes
touchées, les nominaux et les grilles entièrement examinées, dossiers
relus inclus. Cette projection suppose que les nouveaux résultats ne
changent aucune priorité ni aucun report. Seule la prochaine action est
à considérer avant de refaire le bilan. Une grille examinée en entier
peut avoir échoué ou rester non résolue.

## Comparer les ordres à coût égal

```sh
python -B -m tools.benchmark_campaign_order
```

Le dénombrement révèle un seul résultat par étape et recalcule la suite.
Il couvre toutes les tables de trois variantes et trois points, dimensions
des exemples du corps fixe et de la coulisse. Le kit à une seule variante
et neuf points donne la même suite avec les trois ordres. Un point du kit
coûte deux fois plus de pas que celui du corps fixe dans ces exemples.
Les comparaisons portent toujours sur un même programme.

Sur neuf contrôles possibles, voici le nombre de tables où l’on a déjà
trouvé au moins une variante entièrement satisfaite avec un plafond de cinq.
Les colonnes ne comptent que les tables ayant une telle variante.

| Verdicts possibles | Politique | Tables favorables | Alterné | Groupé | Après tour nominal (`focus`) |
|---|---|---:|---:|---:|---:|
| Satisfait ou en échec | Tous les points | 169 sur 512 | 0 | 64 | 112 |
| Idem | Report après échec | 169 sur 512 | 48 | 128 | 112 |
| Avec non résolu | Tous les points | 2 107 sur 19 683 | 0 | 729 | 1 539 |
| Avec non résolu | Report après échec | 2 107 sur 19 683 | 243 | 1 215 | 1 539 |

L’ordre groupé peut trouver une solution au troisième contrôle. Avec le
tour nominal suivi d’une priorité, le premier succès est possible au
cinquième. Dans les tables binaires où une seule variante convient, à ce
stade `focus` la trouve dans 49 cas sur 49 si elle est première, 28 sur
49 si elle est deuxième et 16 sur 49 si elle est dernière. Si les deux
premières échouent à leur toute dernière cote, il faut neuf contrôles
pour confirmer la troisième avec chacun des ordres.

Le fichier JSON imprimé donne, pour chaque budget de 0 à 9, les totaux
sur toutes les tables. `detected_tables` compte les tables avec au moins
un témoin identifié. `first_detection` compte celles où le premier témoin
apparaît à ce budget précis. `missed_witnesses` compte toutes les variantes
satisfaisantes encore manquées, même si une autre convient déjà.
`unread_points` inclut les points différés. `unresolved_read` compte
les résultats effectivement consultés mais non concluants. Chaque table
synthétique a le même poids. Ces nombres ne donnent aucune probabilité
de réussite d’un instrument réel et ne requièrent aucune simulation de jeu.
