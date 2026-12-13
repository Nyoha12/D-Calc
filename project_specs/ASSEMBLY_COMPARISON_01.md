# Comparer le jeu de plusieurs variantes après un contrôle de fabrication

Une variante peut présenter la meilleure marge de fabrication et tenir la
note moins bien qu’une autre. La comparaison conserve **toutes les variantes
admissibles sur la grille passive**, dans l’ordre des essais. Elle leur applique
la même demande musicale sans libérer leurs cotes ni changer leurs pièces.

Trois questions se lisent séparément.

| Question | Ce que D-Calc peut conclure |
|---|---|
| Les cotes et les résonances passives passent-elles les contrôles de fabrication ? | Le rapport reprend les obligations calculées sur les écarts effectivement testés, avec les échecs et les limites de couverture. |
| Le même instrument tient-il les notes et les intervalles demandés ? | Il faut relire un calcul de jeu complet, aux dimensions nominales de cette variante, avec les commandes prescrites. |
| Le jeu reste-t-il conforme si une cote change ? | La grille passive ne répond pas à cette question. Pour aller plus loin, [vérifier le jeu sous chaque écart](ASSEMBLY_PLAY_GRID_01.md). |

Un échec de tenue suffit pour écarter un candidat du bilan combiné, même si
sa marge passive est la meilleure. Une variante jamais essayée reste visible.
Pour suivre aussi les écarts de tous les candidats dans un même bilan,
[comparer les grilles de jeu](ASSEMBLY_CAMPAIGN_01.md).
Une observation facultative hors tolérance ne bloque aucune obligation.
Si le jeu est entièrement en observation, le bilan reste descriptif même
quand toutes les cotes sont bonnes. Un témoin combiné exige au moins une
obligation portant sur le jeu, un intervalle entre montages ou une tenue.

## Essayer un corps fixe sans simuler le jeu

Depuis le dépôt sous Linux, avec l’environnement Python du projet, commencer
par une petite [campagne de fabrication](ASSEMBLY_ROBUST_01.md).
Le premier critère du [corps fixe](examples/assembly_play/fixed_request.yaml)
porte sur la longueur. La cible de drone reste dans la demande.
L’exemple contrôle trois longueurs à la cote nominale et à ±1 mm de coupe.
Il ne nécessite aucun ajustement acoustique ni trajectoire de jeu.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
ROOT=$(mktemp -d)
AP=project_specs/examples/assembly_play
F=project_specs/examples/played_search
J="$ROOT/fabrication"
D="$ROOT/audits"
P="$ROOT/comparaison"
python -B -m tools.assembly_robust prepare --config "$F/config.yaml" \
  --assembly "$F/assembly.yaml" --request "$AP/fixed_request.yaml" \
  --tolerances "$AP/fixed_tolerances.yaml" --search "$AP/fixed_robust.yaml" \
  --output-dir "$J" --text
python -B -m tools.assembly_robust run --prepared "$J" --output-dir "$D" --text
python -B -m tools.assembly_comparison prepare --passive-prepared "$J" \
  --passive-results "$D" --program "$AP/fixed_stable.yaml" \
  --study "$AP/fixed_study.yaml" --output-dir "$P" --dry-run --text
```

Le dernier appel relit la campagne terminée, vérifie les variantes et calcule
le budget sans créer `$P`. Les plafonds du programme s’appliquent séparément
à chaque variante. Sur cet exemple, une géométrie figée comporte une seule
configuration et deux essais de pression. Le plafond pour trois variantes
est de trois ajustements sans cache, six appels de trajectoire et 216 000 pas.
Ces valeurs ne donnent ni la consommation réelle ni la durée du calcul.

Pour conserver les programmes et vérifier leur identité, utiliser le même
dossier de travail et une destination encore absente.

```sh
python -B -m tools.assembly_comparison prepare --passive-prepared "$J" \
  --passive-results "$D" --program "$AP/fixed_stable.yaml" \
  --study "$AP/fixed_study.yaml" --output-dir "$P" --text
python -B -m tools.assembly_comparison check --prepared "$P" --text
python -B -m tools.assembly_comparison report --prepared "$P" --text
```

Sans dossier de jeu joint au rapport, tous les candidats admis restent à examiner.
Le rapport présente les réglages en millimètres et les écarts par rapport
au premier candidat de la campagne, y compris si celui-ci a été écarté.
Les noms `candidate_001`, `candidate_002` et suivants sont ceux de la
recherche passive. Un numéro local de dossier ne remplace jamais cet identifiant.

## Comparer à mesure que les calculs se terminent

Le calcul de jeu peut être coûteux. Chaque appel à `run` porte sur une seule
variante admise et demande un dossier neuf. Le reçu natif n’établit pas à
lui seul la conformité de l’étude. Les commandes suivantes sont distinctes
de la préparation sans simulation.

```sh
python -B -m tools.assembly_comparison run --prepared "$P" \
  --candidate candidate_002 --output-dir "$ROOT/jeu2" --text
python -B -m tools.assembly_comparison report --prepared "$P" \
  --result candidate_002 "$ROOT/jeu2" --text
```

Après un second calcul sur `candidate_001` dans `$ROOT/jeu1`, joindre les
deux résultats pour garder les deux preuves dans le bilan.

```sh
python -B -m tools.assembly_comparison report --prepared "$P" \
  --result candidate_002 "$ROOT/jeu2" --result candidate_001 "$ROOT/jeu1" --text
```

Le lecteur reprend les dossiers fournis à chaque appel. Il n’infère aucune
réussite de la présence d’un fichier. Les dossiers partiels, périmés, répétés
ou affectés à une autre géométrie sont refusés. Pour comprendre un arrêt
incomplet, utiliser [le diagnostic des tentatives](ASSEMBLY_STUDY_01.md)
sur le dossier de programme indiqué par `jobs`, avec le résultat concerné.

## Appliquer la même règle à la coulisse et au kit

| Campagne de fabrication | Programme de jeu et étude |
|---|---|
| Coulisse avec [demande complète](examples/assembly_play/slider_request.yaml), [variantes](examples/assembly_play/slider_robust.yaml) et [écarts](examples/assembly_play/slider_tolerances.yaml) | [Deux positions](examples/assembly_play/slider_stable.yaml) et [tenue de chaque position et octave](examples/assembly_play/slider_study.yaml). Les résonances passives à ±0,2 cent et les fréquences jouées à ±10 cents sont deux contrôles différents. |
| [Kit à quatre montages](ASSEMBLY_ROBUST_01.md) avec deux écarts simultanés et les trois hauteurs jouées conservées | [Programme du kit](examples/assembly_play/kit_stable.yaml) et [tenue du Ré3](examples/assembly_play/kit_stable_study.yaml). Le même réglage des repères communs est réutilisé avec les deux pavillons. |

Le programme doit être de type `search`. Les pièces et les réglages sont
déjà figés par les exports vérifiés. Aucune nouvelle cote ne peut être explorée
pendant ce passage. Avec [l’arrêt conditionnel sur la tenue](ASSEMBLY_STABILITY_01.md),
le fichier d’étude doit être exactement celui indiqué dans le programme.

## Interpréter le rapport JSON

- `decision.admitted` reprend tous les candidats qui passent la grille passive, même ceux qui ne sont pas en tête.
- `decision.examined` et `decision.pending` distinguent les résultats de jeu relus des variantes à examiner.
- `decision.witnesses_nominal_play_and_passive_grid` exige les deux contrôles sur le même candidat. Sa portée exclut le jeu sous écarts de fabrication.
- `budget.remaining` additionne les plafonds de calcul des seules variantes encore à examiner. La mémoire est limitée par tâche.
- `evidence` rattache chaque résultat relu à son dossier et à son contexte. Les sources, le stock figé et chaque déclaration sont vérifiés à nouveau.

Une préparation réussie renvoie le code 0. Si aucune variante ne passe la
grille, `prepare` renvoie `no_admissible` et le code 1, sans créer de
destination. Un calcul de jeu incomplet renvoie aussi 1. Le code 2 signale
un refus de commande ou de preuve. Une recherche de fabrication inachevée
doit être terminée avant de choisir les variantes à comparer.

Conserver les sources, les dossiers d’audit et les programmes à leur emplacement.
Une campagne issue d’une autre version du producteur peut être refusée lors de
la vérification. La reproduire dans un nouveau dossier avec la même version
du code que pour la comparaison. Les seuils des exemples restent illustratifs.
Aucune confirmation physique de l’accès au registre ou du timbre n’en découle.
