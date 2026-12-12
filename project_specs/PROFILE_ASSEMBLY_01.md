# Un corps, deux réglages de coulisse et deux pavillons

Le [kit](examples/profile_assembly/kit.yaml) reprend le corps de 120 cm du
[modèle à deux rétrécissements](LANDMARK_PROFILE_01.md). Il remplace son
pavillon de 30 cm par une coulisse puis, au choix, un pavillon compact ou un
pavillon plus ouvert. Les deux repères de coulisse doivent servir avec les
deux pavillons. Les [quatre objectifs](examples/profile_assembly/request.yaml)
portent sur la première résonance passive. Une erreur sur un seul objectif
obligatoire suffit à écarter un candidat.

## Reproduire la recherche

Depuis la racine du dépôt, avec l’environnement Python du projet sous Linux,
utiliser des dossiers de sortie neufs. Si le résultat de la première commande
est déjà disponible, le réutiliser directement.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
python -B -m didgeridoo_optimizer.pipeline.run_optimizer --config project_specs/CONFIG_LANDMARK_EXAMPLE.yaml --output-dir results/landmark_example

EX=project_specs/examples/profile_assembly
CONFIG=project_specs/examples/assembly_path/config.yaml
SOURCE=results/landmark_example/best_design/best_design_result.json

python -B -m tools.prepare_profile_assembly --result "$SOURCE" --kit "$EX/kit.yaml" --config "$CONFIG" --request "$EX/request.yaml" --output-dir results/corps
python -B -m tools.assembly_path --config "$CONFIG" --assembly results/corps/assembly.json --request results/corps/request.json --output-dir results/montages --dry-run
python -B -m tools.assembly_path --config "$CONFIG" --assembly results/corps/assembly.json --request results/corps/request.json --output-dir results/montages
```

La commande importe un corps continu composé de cônes et de cylindres,
avec un pavillon terminal facultatif. Un conduit avec marches ou embouchure
explicite ne peut pas être importé par cette commande. Le lecteur limite à
2 Mio chaque fichier de résultat, de gabarit, de demande et de toots.

La préparation produit un assemblage natif, une demande multiposition et
`preparation.json`. Ce dernier décrit les sources, le corps importé, le
pavillon retiré, les montages initiaux, les libertés et les critères indisponibles.
`ok` signifie que le prévol est passé. Le calcul démarre seulement à la dernière
commande. Réutiliser le même CONFIG pour l’ensemble des montages.

Consulter `results/montages/report.txt` pour retrouver les pièces en place,
les longueurs et les critères du candidat retenu. `pieces.csv` inventorie
le kit entier, pièces de rechange comprises. Les champs `component_ids`
indiquent les pièces montées et `spans` décrit le conduit exposé dans son ordre
physique. Pour le détail non arrondi et la vérification de clôture, suivre
[le contrat d’assemblage](ASSEMBLY_PATH_01.md). Contrôler `status`,
`hard_conforming` et `request_fully_covered` avant toute conclusion.

## Lire les résultats

Sur l’exemple avec la graine 7 et une tolérance de ±0,15 Hz pour chaque
maximum passif, les quatre cibles étaient hors tolérance au départ. En sept
évaluations de l’assemblage, vérification finale comprise, la recherche a
trouvé les réglages ci-dessous. Les valeurs sont arrondies pour la lecture.

| Pavillon | Tube extérieur exposé | Recouvrement | Longueur totale | Cible | Maximum passif simulé |
| --- | ---: | ---: | ---: | ---: | ---: |
| Compact | 27,15 mm | 132,85 mm | 162,72 cm | 61 Hz | 60,86 Hz |
| Compact | 100 mm | 60 mm | 170 cm | 59 Hz | 59,09 Hz |
| Large | 27,15 mm | 132,85 mm | 172,72 cm | 59,4 Hz | 59,26 Hz |
| Large | 100 mm | 60 mm | 180 cm | 57,4 Hz | 57,52 Hz |

Le premier col commence à environ 37,96 cm et le deuxième mesure environ
33,29 mm de diamètre. Ils sont identiques dans les quatre montages. Les
largeurs restent à 5 et 8 cm. Les deux tubes utilisent le modèle de joint
idéal `inner_tip_isolated`. Ces valeurs illustrent un calcul nominal avec
les pertes et le rayonnement `legacy`. L’arrondi des cotes pour fabrication
nécessite un nouveau calcul sur les cotes retenues. Ce témoin ne certifie
ni un optimum global, ni la note jouée, ni l’ajustement mécanique réel.

## Régler le corps commun

Le gabarit `dcalc.profile_kit.v1` suit le format `dcalc.assembly.v1` et contient
exactement un bloc supplémentaire de type `profile`. Le placer à l’endroit
souhaité dans la série. Ce bloc se développe en pièces fixes partagées,
une par groupe de tronçons consécutifs de même matériau. Les identifiants
de pièce commençant par `body_` sont réservés au corps importé.

```yaml
- kind: profile
  include_bell: false
  waists:
    - {index: 1, start_cm: [25, 45]}
    - {index: 2, diameter_mm: [31, 37]}
```

- `include_bell` est obligatoire. Avec `false`, seul un pavillon terminal
  identifié comme tel est retiré. Sans pavillon, tous les tronçons restent
  présents. Le profil provient de la géométrie physique du résultat valide.
- Les cols intérieurs sont numérotés depuis 1 après ce choix. Le début
  se mesure depuis l’entrée du corps importé, même si une pièce le précède.
- `start_cm` déplace le début du col. La contraction et la réouverture
  échangent de la longueur. La largeur et les deux raccords extérieurs
  restent fixes. `diameter_mm` relie toutes les extrémités du même minimum,
  y compris sur plusieurs matériaux.
- Les bornes continues doivent inclure le nominal. Une longueur complémentaire
  non représentable exactement en mètres, centimètres ou millimètres est
  refusée. Les intervalles ne reprennent pas la grille de la recherche initiale.
- Toute cote importée non libérée reste verrouillée, y compris face aux
  variables, relations dérivées et alternatives du fichier de demande.

Pour un instrument fixe avec son pavillon, utiliser `pieces: {}`, un seul
bloc `{kind: profile, include_bell: true}`, `configurations: {seul: {}}` et une
demande pour `seul` sans variable de coulisse. Omettre `waists` conserve
toutes les cotes.

## Comparer des cotes de fabrication précises

Remplacer la liste des réglages dans le kit par des valeurs discrètes.

```yaml
  waists:
    - {index: 1, start_choices_cm: [30, 39.3, 45]}
    - {index: 2, diameter_choices_mm: [31, 33, 37]}
```

Les neuf corps sont croisés avec le catalogue éventuel de la demande.
Chaque combinaison fixe ensemble les deux pentes ou toutes les extrémités
du même diamètre. Choisir une liste ou un intervalle par dimension. La
liste n’ajoute pas le nominal implicitement. Le format natif accepte au
plus 32 alternatives combinées. Au-delà, la préparation refuse la demande.

Pour examiner exactement ces neuf corps à 30 et 90 mm d’exposition, mettre
`variables: []` au premier niveau de la demande et `candidates: 9` dans le
budget global. Vérifier `discrete_catalogue_exhausted`, les statuts des
alternatives et la fin du calcul. Dans cet essai, aucun des neuf corps ne
satisfait simultanément les quatre cibles aux deux repères imposés.

Pour comparer les **mêmes neuf corps** en autorisant uniquement les deux
repères à se déplacer, rétablir les deux variables du fichier d’exemple.
Garder `candidates: 9` et porter les plafonds globaux à `evaluations: 155`,
`projections: 620` et `spectral_calls: 9400`. Sur cet essai deux pistes ont
passé la recherche initiale. La vérification finale du candidat retenu
confirme les quatre objectifs passifs avec le premier col à 39,3 cm, le
second de diamètre 33 mm et les repères à 22 mm et environ 98,11 mm.
Les autres réglages continus possibles n’ont pas tous été explorés.

## Exiger des notes et distinguer le jeu des résonances

La demande native `dcalc.assembly_request.v1` est acceptée directement.
Le format court `dcalc.profile_targets.v1` utilise `template` pour les réglages
communs et `targets` pour les critères de chaque configuration. Le nom de
chaque configuration devient son identifiant de projection. Relier plusieurs
champs `q` par une même variable impose le même repère. Pour des réglages
indépendants, donner à chacun sa variable. Les critères et leurs rôles
restent propres à chaque projection.

Pour ajouter [deux toots obligatoires et un troisième en observation](examples/profile_assembly/toots.yaml),
répéter la préparation avec `--toots "$EX/toots.yaml"` et un autre dossier,
puis calculer avec les deux nouveaux fichiers. Le fichier associe les
identifiants de projection à des listes de cibles de fréquence jouée
(note avec référence et décalage, ou Hz), avec tolérance et rôle explicites.
Chaque cible reste une exigence `played_frequency` distincte.

L’exemple se termine alors avec `not_fully_covered`. Les résonances passives
sont conformes, les trois fréquences jouées sont `unsupported` et les deux
obligations de jeu empêchent la conformité globale. Aucun ordre de résonance
ni rapport conventionnel n’est attribué à ces toots. La simulation jouée
[avec contrôles prescrits](PLAYED_SEARCH_01.md) exige son propre protocole.

[Passer aux essais de jeu](ASSEMBLY_PLAY_01.md) permet de figer le montage
retenu ou de conserver les dimensions variables. Le programme réutilise
les trois cibles déclarées, avec leurs rôles et tolérances, puis vérifie
les intervalles sur des fenêtres choisies à l’avance.
