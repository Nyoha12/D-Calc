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
`grids` et `results` sont facultatives. L’inventaire remplace les options
de dossiers de la ligne de commande. Il peut être enrichi au fil du travail.
Chaque appel vérifie exactement ses entrées. Un résultat omis redevient
inconnu. Deux dossiers à la même adresse, un résultat incomplet, une
grille d’une autre comparaison ou une simple copie du rapport sont refusés.
Conserver les sources, les programmes et leurs résultats aux emplacements
d’origine. Le code de retour 0 indique un bilan lisible, y compris si aucun
instrument ne satisfait la demande. Le code 2 signale un refus.

## Décider du prochain calcul

| Élément du bilan | Ce qu’il indique |
|---|---|
| `decision.witnesses_nominal_play_and_passive_grid` | Le jeu au nominal et tous les contrôles passifs réussissent pour cette variante. |
| `decision.witnesses_on_tested_grid` | La même variante remplit en plus les obligations de jeu sur tous les écarts de la grille. |
| `budget.remaining` | Plafond sans cache des points sans résultat relu, y compris ceux qui sont différés. |
| `budget.planned` et `budget.deferred` | Répartition du reste en fonction de la politique choisie. Le compteur `candidates` désigne des couples variante et point. |
| `budget.queue` | Ordre suggéré en commençant par les nominaux puis en alternant les variantes pour chaque écart. |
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
