# Chercher un didgeridoo avec un col intérieur

Le [fichier d’exemple complet](CONFIG_WAIST_EXAMPLE.yaml) cherche des instruments de **150 cm** avec une entrée de **38 mm**, une fin de corps de **50 mm** et une sortie de pavillon de **70 mm**. Il fait varier cinq cotes ou paramètres de forme. Les diamètres sont intérieurs. Le profil reste continu sur toute la longueur.

## Essayer la recherche

Depuis la racine du dépôt, vérifier la demande sans lancer de simulation ni créer de répertoire de résultats.

```shell
python -m didgeridoo_optimizer.pipeline.run_optimizer --config project_specs/CONFIG_WAIST_EXAMPLE.yaml --dry-run
```

Dans `search_plan.waist_profile`, vérifier les dimensions fixées dans `locked` et les intervalles disponibles dans `ranges`. Une cote peut être imposée par les autres contraintes. Les bornes de chaque intervalle se lisent séparément. Deux extrêmes ne sont pas forcément compatibles entre eux.

Pour calculer jusqu’à douze profils, en garder jusqu’à six au premier classement et en présenter jusqu’à trois, lancer la même commande sans `--dry-run`. L’exemple utilise la graine 7 et un matériau de démonstration de la base. Il ne demande aucun essai de robustesse ni simulation non linéaire.

Les résultats se trouvent dans `results/waist_example/`.

- `post_run_interpretation.txt` compare le début, le centre et la largeur du col ainsi que la réduction du diamètre par rapport à l’entrée. Ces cotes proviennent des tronçons effectivement évalués. Le texte les arrondit à six chiffres significatifs pour la lecture. Le fichier JSON conserve les valeurs numériques complètes.
- `top20_scores.csv` conserve le détail ordonné du profil dans `profile_cm`, y compris les diamètres aux raccords et le paramètre de courbure.
- `optimizer_summary.json` conserve la configuration, les candidats et le bilan `search_coverage`. Lire `evaluations` et `distinct_bores` pour savoir combien d’essais et de formes distinctes ont réellement été obtenus.

## Régler les cotes

Dans `geometry_constraints.waist_profile`, saisir **un nombre pour verrouiller**, **une paire [minimum, maximum] pour chercher**. Les longueurs et les diamètres sont en **cm**. Les positions partent de l’entrée de l’instrument.

| Champ | Effet dans le fichier d’exemple |
| --- | --- |
| `total_length_cm` | Longueur totale de 150 cm, pavillon inclus |
| `inlet_diameter_cm` | Entrée de 3,8 cm |
| `start_cm` | Début du minimum entre 30 et 90 cm |
| `width_cm` | Largeur du minimum entre 4 et 12 cm |
| `diameter_cm` | Diamètre minimal de 3 à 3,4 cm, soit une réduction de 4 à 8 mm sur le diamètre |
| `body_exit_diameter_cm` | Fin du corps de 5 cm, égale à l’entrée du pavillon |
| `bell.start_cm` | Départ du pavillon entre 115 et 125 cm, donc longueur comprise entre 25 et 35 cm |
| `bell.exit_diameter_cm` | Sortie de 7 cm |
| `bell.kind` et `bell.power` | Loi de puissance d’exposant 1,2 à 3. À extrémités fixes, un exposant plus grand retarde l’ouverture. |

Les six premières cotes sont obligatoires. Supprimer le sous-bloc `bell` pour finir directement à la sortie du corps. Sa présence impose le pavillon choisi et exige que `topology` l’autorise. Choisir un type par recherche.

| `bell.kind` | Paramètre de forme à fournir en plus des deux cotes du pavillon |
| --- | --- |
| `conical` | Aucun |
| `exponential` | `flare_parameter` |
| `powerlaw` | `power` |

Le resserrement et la réouverture utilisent deux cônes. Une largeur strictement positive ajoute un cylindre entre eux. Fixer la largeur à zéro donne un minimum ponctuel. Pour comparer ces deux constructions, lancer deux recherches distinctes. Le centre du col est son début augmenté de la moitié de sa largeur.

Les limites générales de longueur, de nombre de tronçons et de diamètre restent actives. Les deux cônes et le cylindre éventuel comptent dans `body_segments`, le pavillon à part. Il faut autoriser le rétrécissement conique avec `allow_reverse_taper: true`. L’entrée et la sortie du corps doivent être plus larges que le col et le pavillon doit s’ouvrir. Le pas de diamètre de l’exemple vaut 0,1 cm, soit 1 mm. Inscrire les diamètres sur cette grille. Pour utiliser des pas plus fins, adapter `geometry_constraints.diameter_cm.step`. Les positions et longueurs peuvent varier continûment. Si la plage du départ du pavillon approche la sortie, régler aussi la longueur minimale à fabriquer dans `bell.geometry_constraints.length_cm.min` à la racine du fichier.

Par exemple, pour un pavillon qui débute à 120 cm, un col de 10 cm et une réouverture d’au moins 2 cm, le début du col ne peut dépasser **108 cm**. D-Calc réduit la plage de recherche à ce qui reste possible. Si une cote fixe rend la demande impossible, il signale l’erreur avant les évaluations.

## Comparer deux positions à dimensions égales

Dans le fichier d’exemple, remplacer uniquement le sous-bloc `waist_profile` par celui-ci, puis passer `start_cm` de 30 à 90 pour la seconde recherche. Utiliser deux dossiers de sortie distincts avec `--output-dir` pour conserver les deux rapports.

```yaml
  waist_profile:
    total_length_cm: 150
    inlet_diameter_cm: 3.8
    start_cm: 30
    width_cm: 0
    diameter_cm: 3.1
    body_exit_diameter_cm: 5
    bell: {kind: conical, start_cm: 120, exit_diameter_cm: 7}
```

La première pente et la pente de réouverture changent lorsque le col se déplace. Le diamètre à 120 cm, le pavillon de 30 cm et la longueur totale restent identiques. Avec un seul matériau et toutes les cotes fixées, `coverage` peut s’arrêter après une seule évaluation distincte.

Pour vérifier l’effet sur le calcul passif, garder le matériau et les conditions du fichier d’exemple, puis définir ces champs dans `frequency_analysis`.

```yaml
  f_min_hz: 20
  f_max_hz: 140
  n_points: 4801
  discretization_max_segment_cm: 0.25
```

Dans cet exemple, le premier maximum de la magnitude de l’impédance d’entrée se situe à **73,15 Hz** pour le col à 30 cm et à **65,55 Hz** pour celui à 90 cm. Les deux valeurs sont lues sur une grille numérique de 0,025 Hz. On retrouve les mêmes maxima sur une grille de 0,05 Hz avec des tranches de 1, de 0,5 puis de 0,25 cm. Ce contrôle porte sur ces deux géométries simulées. Il ne donne aucune loi générale sur l’effet d’un déplacement du col.

## Portée

Cette option concerne la génération des profils dans l’optimiseur `classic` ou `coverage`. L’omettre rétablit la recherche libre. Elle ne s’applique pas au fichier de géométrie fourni séparément avec `--design`, aux demandes de conception sous contraintes, aux coulisses ou aux kits. Le profil à col utilise le mode hybride en recherche `coverage`. Une recherche qui s’arrête ne garantit aucun optimum global.

Les intervalles décrivent les cotes nominales à explorer. L’étude des écarts de fabrication demande un contrôle de tolérances distinct. Une variation d’impédance ou de résonance passive calculée ne démontre ni une note jouée, ni la facilité d’un toot, ni une préférence de timbre.
