# Le même didgeridoo tient-il la note si la coupe varie ?

La [comparaison entre variantes](ASSEMBLY_COMPARISON_01.md) sélectionne des
assemblages vérifiés sur une grille passive. Choisir un de ces assemblages
puis conserver ses réglages et ses pièces. Le contrôle de jeu sur grille
reprend **chaque écart de fabrication déjà audité**, avec les mêmes commandes
de jeu, les mêmes fenêtres temporelles et la même étude musicale.

Pour le corps fixe de l’exemple, une coupe de ±1 mm donne trois montages à
vérifier. La demande comporte deux pressions. Un passage complet peut donc
nécessiter six appels de trajectoire. Si les deux pressions ont déjà été
examinées au nominal, le rapport permet de ramener ce plafond à quatre
appels en joignant ce résultat au bilan.

## Préparer et compter les calculs

Suivre la [préparation du corps fixe](ASSEMBLY_COMPARISON_01.md) jusqu’à
la création du dossier de comparaison `$P`. Dans le même environnement,
choisir la variante `candidate_002`. Les commandes ci-dessous ne lancent
aucune simulation de jeu.

```sh
G="$ROOT/grille"
python -B -m tools.assembly_play_grid prepare --comparison "$P" \
  --candidate candidate_002 --output-dir "$G" --dry-run --text
python -B -m tools.assembly_play_grid prepare --comparison "$P" \
  --candidate candidate_002 --output-dir "$G" --text
python -B -m tools.assembly_play_grid check --prepared "$G" --text
python -B -m tools.assembly_play_grid report --prepared "$G" --text
```

La commande vérifie l’association entre la grille passive et le candidat,
les dimensions et les pièces de chaque écart, l’étude et les programmes.
La préparation doit aboutir dans un dossier neuf. Conserver les sources,
les audits et les préparations à leurs emplacements.

| Point du corps fixe | Dimension de coupe | Programme |
|---|---|---|
| `nominal` | Inchangée | Réutilisation du programme de la comparaison |
| `axis1_minus` | −1 mm | Corps raccourci, mêmes demandes |
| `axis1_plus` | +1 mm | Corps allongé, mêmes demandes |

Pour une coulisse ou un kit, une erreur affectant une pièce commune se
répercute sur toutes les configurations qui l’utilisent. Un point avec
plusieurs écarts simultanés reste une seule construction. D-Calc ne change
ni la position de jeu ni le pavillon pour sauver un point qui échoue.

Pour réunir les contrôles de toutes les variantes et planifier les points
restants, utiliser [le bilan de campagne](ASSEMBLY_CAMPAIGN_01.md).

## Relire le nominal et ajouter les écarts

Si le calcul nominal de cette variante existe déjà dans `$ROOT/jeu2`,
le joindre directement. Dans le cas contraire, le lancer explicitement
une seule fois avec `run --prepared "$G" --point nominal --output-dir "$ROOT/jeu2"`.
Chaque `run` peut être coûteux et ne traite qu’un point.

```sh
python -B -m tools.assembly_play_grid report --prepared "$G" \
  --result nominal "$ROOT/jeu2" --text
python -B -m tools.assembly_play_grid run --prepared "$G" \
  --point axis1_minus --output-dir "$ROOT/court" --text
python -B -m tools.assembly_play_grid run --prepared "$G" \
  --point axis1_plus --output-dir "$ROOT/long" --text
python -B -m tools.assembly_play_grid report --prepared "$G" \
  --result nominal "$ROOT/jeu2" --result axis1_minus "$ROOT/court" \
  --result axis1_plus "$ROOT/long" --text
```

Chaque rapport relit exactement les dossiers fournis. Le même résultat
ne peut pas alimenter deux points. Un rapport sans résultat joint laisse
tous les points à examiner. La fin d’un calcul de jeu ne dit pas, à elle
seule, si le programme satisfait les obligations musicales.

## Lire la décision et les variations

| Information | Interprétation |
|---|---|
| `decision.nominal_status` | Verdict du jeu aux cotes nominales de la variante choisie |
| `decision.pending` | Points sans résultat relu, même si un autre point a déjà échoué |
| `decision.witness_on_tested_grid` | Toutes les obligations de jeu réussissent sur tous les points prescrits de cette grille et il existe au moins une obligation de jeu |
| `variation.windows` | Différence de fréquence par rapport au nominal, pour la même liaison et la même fenêtre |
| `budget.remaining` | Plafond sans cache des points restant à examiner, distinct du travail réellement effectué |

Le verdict reste descriptif si tous les critères de jeu sont facultatifs.
Un seul échec obligatoire écarte le témoin sur grille. Un point manquant,
une fréquence inconnue ou une acquisition incomplète ne prouvent jamais
une réussite. Les quotas, le temps et la mémoire s’appliquent séparément
à chaque programme, sans transfert du solde d’un point à un autre.

Trois comparaisons ont des sens différents. La justesse confronte la hauteur
à sa cible. La tenue compare des fenêtres ou essais prescrits pour une même
géométrie. La variation de fabrication compare une même fenêtre de jeu sur
deux géométries. Par exemple, passer de 70 à 70,3 Hz représente environ
+7,4 cents. Que cet écart concerne deux instants ou deux coupes différentes
change la question posée. Ces chiffres sont illustratifs.

Cette vérification porte sur les points demandés et les contrôles du modèle.
Elle ne garantit pas les valeurs intermédiaires, l’accessibilité d’un toot
par un musicien, le timbre ni la précision physique de la simulation.
