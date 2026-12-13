# Évaluer un instrument par registre, position et tolérance de fabrication

Pour comparer deux didgeridoos, commencer par trois questions.

1. Un même candidat satisfait-il les hauteurs **et** les intervalles obligatoires ?
2. La hauteur reste-t-elle dans la plage demandée au fil des fenêtres ou lorsque la consigne change ?
3. Quelles dimensions modifient le plus les résultats passifs de chaque montage ?

La commande `tools.assembly_study` répond à partir des calculs natifs de
[jeu](ASSEMBLY_PLAY_01.md) et de [tolérances](TOLERANCE_AUDIT_01.md).
Elle peut vérifier une demande avant calcul et relire les dossiers après calcul.
Elle ne lance aucun solveur. Les exemples ci-dessous utilisent des contrôles,
des tolérances et des seuils illustratifs, à calibrer.

## Choisir un exemple

| Instrument | Demande et programme | Étude | Contrôle |
|---|---|---|---|
| Corps fixe | [Cotes et hauteurs](examples/assembly_play/fixed_request.yaml) et [deux essais](examples/assembly_play/fixed_repeat.yaml) | [Drone](examples/assembly_play/fixed_study.yaml) | 70 Hz à ±10 cents. Tenue obligatoire à 6 cents, variation sous une autre pression observée à 12 cents. |
| Coulisse | [Cotes et hauteurs](examples/assembly_play/slider_request.yaml) et [deux positions](examples/assembly_play/slider.yaml) | [Deux tenues](examples/assembly_play/slider_study.yaml) | 140 et 70 Hz à ±10 cents, tenue à 5 cents pour chaque position, octave à ±8 cents. |
| Kit en recherche | [Profils et toots](ASSEMBLY_PLAY_01.md) et [recherche avec arrêt conditionnel](examples/assembly_play/guided.yaml) | [Tenue de Ré3](examples/assembly_play/study.yaml) | Rapport 5/6 obligatoire à ±40 cents, dispersion observée sur le montage court et compact. |
| Kit figé | [Sélection passive](ASSEMBLY_PLAY_01.md) et [programme initial](examples/assembly_play/program.yaml) | [Registres seuls](examples/assembly_play/selected_study.yaml) et [fabrication](examples/assembly_play/tolerances.yaml) | Même sélection, quatre montages, deux cotes perturbées. |

### Vérifier une demande sans simulation

Depuis la racine du dépôt sous Linux, avec l’environnement Python du projet.
Utiliser de nouveaux dossiers pour les sorties. Conserver les entrées, la
sélection éventuelle et les préparations pour les relectures.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
ROOT=$(mktemp -d)
AP=project_specs/examples/assembly_play
FIX=project_specs/examples/played_search
SL=project_specs/examples/assembly_path
python -B -m tools.assembly_play prepare --config "$FIX/config.yaml" \
  --assembly "$FIX/assembly.yaml" --request "$AP/fixed_request.yaml" \
  --program "$AP/fixed_repeat.yaml" --output-dir "$ROOT/fixe" --text
python -B -m tools.assembly_study check --prepared "$ROOT/fixe" \
  --study "$AP/fixed_study.yaml" --text
python -B -m tools.assembly_play prepare --config "$SL/config.yaml" \
  --assembly "$SL/assembly.yaml" --request "$AP/slider_request.yaml" \
  --program "$AP/slider.yaml" --output-dir "$ROOT/coulisse" --text
python -B -m tools.assembly_study check --prepared "$ROOT/coulisse" \
  --study "$AP/slider_study.yaml" --text
```

Le contrôle recalcule les plages nécessaires pour chaque fenêtre.
Par exemple, deux notes à ±10 cents de la même cible peuvent être séparées
de 20 cents. Si leur rapport doit dépasser 1,01, soit environ 17,2 cents,
une tenue obligatoire à 6 cents rend le programme contradictoire.
Une plage non vide ne garantit aucune oscillation.

### Distinguer une note juste d’une note stable

Une fois les coûts examinés, le calcul se lance séparément. Il peut être long.
Ici, chaque candidat fixe demande jusqu’à 72 000 pas prescrits.

```sh
python -B -m tools.assembly_play run --prepared "$ROOT/fixe" --output-dir "$ROOT/jeu"
python -B -m tools.assembly_study report --prepared "$ROOT/fixe" \
  --study "$AP/fixed_study.yaml" --result-dir "$ROOT/jeu" --text
```

Le premier essai utilise le [contrôle à 3 500 Pa](examples/assembly_play/control.yaml),
avec deux fenêtres de 2 à 2,5 s et de 2,5 à 3 s. Le second prescrit
[3 000 Pa](examples/assembly_play/maintenance.yaml).
Les valeurs suivantes sont des exemples arithmétiques sur le premier essai.

| Première fenêtre | Seconde fenêtre | Cible 70 Hz ±10 cents | Tenue ≤6 cents |
|---|---|---|---|
| 70 Hz | 70 Hz | Respectée | Respectée |
| 70 Hz | 70,3 Hz | Respectée | En échec, environ 7,4 cents |
| 70 Hz | Inconnue | Indéterminée | Indéterminée |

Un registre est une intention déclarée. Une périodicité simulée sous contrôle
prescrit ne suffit pas à identifier le registre réellement produit ni à établir
l’accès au toot, un seuil de déclenchement, le timbre ou une répétabilité humaine.

## Écrire et lire une étude

Le document `dcalc.assembly_study.v1` est distinct du programme de simulation.
On peut examiner une autre hypothèse sur des observations déjà disponibles.
Le rapport conserve la déclaration et son empreinte `study_sha256`.
Une étude appliquée après calcul ne constitue pas un protocole préenregistré.

- `registers` associe chaque liaison du programme une seule fois à un nom libre de registre. Une fréquence du gabarit sans liaison garde son statut natif sans attribution automatique.
- `repeats` contient de zéro à 64 groupes. Chaque groupe indique `id`, `role` (`hard` ou `observe`), `max_spread_cents` positif ou nul et au moins deux points `{binding, window}`. L’ensemble de l’étude accepte 512 références aux fenêtres.
- Un groupe concerne la même configuration, le même registre, la même cible en Hz et le même protocole d’observation. Les fenêtres d’une même histoire de contrôle ne peuvent se recouvrir. Renommer ou dédoubler un palier constant ne crée aucun échantillon supplémentaire.
- L’étendue vaut `1200 × log2(f_max / f_min)`, sans repli à l’octave. La borne est incluse. Si une fréquence manque, deux valeurs déjà trop éloignées suffisent à établir un échec. Sinon, le groupe reste indéterminé. La marge complète reste inconnue.
- En recherche, choisir `stop_on_witness: false` pour examiner la dispersion après les essais, ou [lier l’étude au programme](ASSEMBLY_STABILITY_01.md) pour exiger la tenue avant l’arrêt. Le mode [d’arrêt sur intervalles](ASSEMBLY_PLAY_01.md) seul reste incompatible avec une dispersion obligatoire.

La lecture JSON conserve le bilan natif dans `program`. La rubrique
`registers` distingue les fréquences par fenêtre et la décision sur la liaison
entière. `repeats` donne les points extrêmes, la dispersion et les histoires
de contrôle. `decisions` distingue les violations et les contrôles indéterminés.
Les indices de lignes commencent à zéro dans les critères du candidat.
Une erreur obligatoire suffit pour écarter un candidat. Une observation
facultative ne peut jamais racheter cette erreur.

`study_witnesses` ne réunit que les candidats complets qui satisfont le programme
et les dispersions obligatoires. Sa portée est le jeu prescrit au nominal.
Le calcul peut être correctement exécuté tout en ne trouvant aucun témoin.
Le [bilan de progression](ASSEMBLY_STABILITY_01.md) indique les premiers témoins,
les motifs d’échec et d’incertitude ainsi que les coûts observés et théoriques.

### Si le calcul s’est interrompu

```sh
python -B -m tools.assembly_study attempts --prepared "$ROOT/fixe" \
  --result-dir "$ROOT/jeu" --text
```

Une clôture partielle vérifiée permet d’identifier les montages, scénarios,
fenêtres et étapes manquantes. Sans clôture et avec un plan compatible,
seule la présence des chemins attendus est signalée. Une clôture endommagée
est refusée. Ce diagnostic ne fournit ni fréquence jouée ni verdict de conformité.
Une recherche complète ayant rejeté un candidat au contrôle statique relève
de `report`. Les hauteurs non essayées restent visibles.

## Kit à deux positions et deux pavillons

Reprendre les variables et les dossiers créés dans
[le parcours du kit](ASSEMBLY_PLAY_01.md#enchaîner-la-conception-et-les-essais-sur-quatre-montages).
La préparation suivante conserve les variables et contrôle les obligations
entre montages pendant la recherche.

```sh
python -B -m tools.assembly_play prepare --config "$CONFIG" --assembly "$A" \
  --request "$R" --program "$AP/guided.yaml" --output-dir "$ROOT/guided" --text
python -B -m tools.assembly_study check --prepared "$ROOT/guided" \
  --study "$AP/study.yaml" --text
```

Pour comparer plusieurs réglages sous les mêmes écarts de fabrication, suivre
[la recherche robuste sur le kit](ASSEMBLY_ROBUST_01.md#comparer-les-réglages-du-kit).
Elle conserve les exigences de jeu et permet un contrôle supplémentaire après sélection.

### Vérifier la sensibilité de la sélection passive

La préparation suivante conserve les commandes de coulisse et la géométrie
retenue. Le fichier indique les champs qui partagent un même déplacement,
son amplitude et son origine. Les champs liés et les relations dérivées
restent contrôlés. Les écarts de fabrication peuvent sortir du domaine de
recherche initial. L’audit ne réoptimise aucune cote.

```sh
python -B -m tools.assembly_study tolerances --config "$CONFIG" --assembly "$A" \
  --request "$R" --selected-dir "$ROOT/selection" --tolerances "$AP/tolerances.yaml" \
  --output-dir "$ROOT/tol" --text
python -B -m tools.assembly_study check-tolerances --prepared "$ROOT/tol" --text
python -B -m tools.tolerance_audit --job "$ROOT/tol/job.json" --output-dir "$ROOT/audit"
python -B -m tools.assembly_study sensitivity --prepared "$ROOT/tol" \
  --result-dir "$ROOT/audit" --text
```

`tolerances --dry-run` donne un aperçu sans créer de destination.
Le mode `nominal` prend l’assemblage d’entrée et exclut `--selected-dir`.
Le mode `selected` impose la sélection vérifiée. Le nominal est toujours inclus.
Pour deux incertitudes indépendantes, `axes` ajoute quatre écarts isolés,
`corners` quatre combinaisons extrêmes et `axes_and_corners` les deux ensembles.
Une incertitude unique ne produit que trois scénarios distincts. Les budgets
du [lecteur natif](TOLERANCE_AUDIT_01.md) limitent la taille de la grille.

Dans l’exemple, les longueurs du tube intérieur commun et du pavillon large
varient de ±0,2 mm. Chacun des neuf scénarios est appliqué aux quatre montages.
Voici les résultats numériques de l’exemple de sélection avec pertes passives
`legacy`, arrondis après comparaison. La tolérance de la première résonance
est de ±0,15 Hz pour les quatre configurations.

| Montage | Résonance nominale (Hz) | Plus grand écart absolu (Hz) | Plus petite marge (Hz) |
|---|---:|---:|---:|
| Court, compact | 60,96999 | 0,00571 | 0,11428 |
| Long, compact | 59,00193 | 0,00550 | 0,14257 |
| Court, large | 59,35839 | 0,00917 | 0,09924 |
| Long, large | 57,43209 | 0,00887 | 0,10904 |

La première résonance reste dans sa plage sur les 36 projections. Les trois
hauteurs jouées échappent au solveur passif. La demande globale reste donc
indéterminée. Le pavillon large ne modifie aucun résultat du pavillon compact
lorsqu’il varie seul. Une variation conjointe ne permet pas d’attribuer l’effet
à une seule pièce. Ces simulations ne garantissent ni le comportement entre
les points ni la précision sur un instrument fabriqué.

### Croiser les deux rapports sur un même instrument

Une fois le calcul de jeu du dossier `frozen` terminé et confirmé, on peut
ajouter les deux dossiers de fabrication à sa relecture.

```sh
python -B -m tools.assembly_study report --prepared "$ROOT/frozen" \
  --study "$AP/selected_study.yaml" --result-dir "$ROOT/result" \
  --tolerance-prepared "$ROOT/tol" --tolerance-result-dir "$ROOT/audit" --text
```

Les deux préparations doivent désigner la même sélection, les mêmes sources,
les mêmes pièces et les mêmes montages. L’audit figure dans `manufacturing`.
Il conserve sa propre décision. La fréquence jouée sur chacune des variantes
de fabrication n’a pas été calculée.

Omettre `--text` pour le JSON. Le code de sortie 0 indique une opération
aboutie, 1 un diagnostic incomplet et 2 un refus. Les lecteurs scientifiques
s’exécutent chacun dans un processus neuf et borné.
