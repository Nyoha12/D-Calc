# Concevoir un conduit à plusieurs rétrécissements

Le [fichier d’exemple complet](CONFIG_LANDMARK_EXAMPLE.yaml) cherche des instruments fixes de 150 cm. Il offre deux réglages indépendants par col, la position du début et le diamètre. Les largeurs restent fixées à 5 et 8 cm. Un raccord fixe à 65 cm sépare les deux zones. Le pavillon commence à 120 cm et se termine à 150 cm.

## Choisir les repères

Dans `geometry_constraints.landmark_profile`, décrire le conduit dans l’ordre depuis l’entrée. Toutes les cotes sont en centimètres, les diamètres sont intérieurs. Une valeur fixe une cote. Une paire de valeurs autorise un intervalle, bornes incluses.

```yaml
  landmark_profile:
    axial_step_cm: 0.1
    inlet_diameter_cm: 3.8
    sections:
      - {kind: straight, length_cm: 10}
      - {kind: narrow, end_cm: [25, 45], diameter_cm: [3.0, 3.4]}
      - {kind: straight, length_cm: 5}
      - {kind: expand, end_cm: 65, diameter_cm: 4.6}
      - {kind: narrow, end_cm: [80, 105], diameter_cm: [3.1, 3.7]}
      - {kind: straight, length_cm: 8}
      - {kind: expand, end_cm: 120, diameter_cm: 5.0}
      - {kind: conical, end_cm: 150, diameter_cm: 7.0}
```

| Réglage | Effet |
| --- | --- |
| `inlet_diameter_cm` | Diamètre à l’entrée du premier tronçon |
| `end_cm` | Position absolue de la fin d’un tronçon depuis l’entrée |
| `length_cm` | Longueur du tronçon depuis la fin du précédent |
| `diameter_cm` | Diamètre à la sortie du tronçon et à l’entrée du suivant |
| `axial_step_cm` | Pas des positions et longueurs, par défaut 0,1 cm |
| `geometry_constraints.diameter_cm.step` | Pas des diamètres, par défaut 0,1 cm |

Chaque tronçon doit avoir une position de fin, une longueur ou les deux. Les deux contraintes s’appliquent simultanément. Par exemple, pour le premier tronçon `expand` qui finit à 65 cm, ajouter `length_cm: [20, 25]`. Le col précédent mesure 5 cm. Son début devra donc se situer **entre 35 et 40 cm**, même si la plage demandée va de 25 à 45 cm.

Chaque valeur axiale explicite doit tomber sur la grille axiale et chaque diamètre sur sa propre grille. Un pas de 0,1 cm correspond à 1 mm. C’est une résolution de conception. Pour contrôler un défaut de fabrication, utiliser l’audit séparé ci-dessous.

## Décrire la forme

- `narrow` crée un cône dont le diamètre diminue strictement. Il requiert `allow_reverse_taper: true`.
- `expand` crée un cône dont le diamètre augmente strictement. Ajouter des cônes successifs de même sens pour modifier progressivement la pente.
- `straight` conserve le diamètre précédent sur toute sa longueur. Omettre `diameter_cm` dans ce cas. Relier directement une contraction à une expansion donne un minimum ponctuel. Intercaler une ou plusieurs parties droites donne un plateau.
- Le dernier tronçon peut être un pavillon autorisé par `topology`. `conical` ne prend aucune courbure, `powerlaw` exige `power` et `exponential` exige `flare_parameter`. Le pavillon s’ouvre et sa longueur compte dans le total. Les limites de `body_segments` portent uniquement sur les tronçons du corps.

Le diamètre est continu à chaque raccord. L’ordre et le type des tronçons sont fixes pour une recherche. Les positions, longueurs, diamètres et paramètres de courbure peuvent varier. Choisir soit ce profil, soit [le profil simple à un col](WAIST_PROFILE_01.md). Omettre les deux pour conserver la recherche libre. Les points intermédiaires produisent des pentes successives, sans interpolation lisse automatique.

## Vérifier, puis lancer

Exécuter depuis la racine du dépôt. Le premier appel vérifie la configuration et affiche le plan sans calculer d’instrument.

```shell
python -B -m didgeridoo_optimizer.pipeline.run_optimizer --config project_specs/CONFIG_LANDMARK_EXAMPLE.yaml --dry-run
python -B -m didgeridoo_optimizer.pipeline.run_optimizer --config project_specs/CONFIG_LANDMARK_EXAMPLE.yaml
```

Dans `search_plan.landmark_profile`, consulter les valeurs imposées dans `locked` et les plages possibles dans `ranges`. Les clés `sections.0`, `sections.1`… suivent l’ordre du fichier, en commençant par zéro. Deux valeurs possibles séparément peuvent rester incompatibles ensemble. Une demande contradictoire échoue au prévol.

L’exemple autorise douze évaluations linéaires. Il n’active ni la robustesse automatique ni les simulations non linéaires. `classic` et `coverage` utilisent les mêmes cotes. Avec ce profil, `coverage` explore en mode hybride, même pour une petite grille. Le meilleur résultat observé ne garantit aucun optimum global.

Consulter `results/landmark_example/post_run_interpretation.txt`. Les cols intérieurs y sont numérotés depuis l’entrée **à partir de 1**. Deux cols ayant le même diamètre sont donc distincts. Les positions proviennent des tronçons évalués. Le détail des cotes reste dans `top20_scores.csv` et `optimizer_summary.json`.

## Réutiliser le corps dans plusieurs montages

Le [parcours à corps commun](PROFILE_ASSEMBLY_01.md) reprend le résultat
de cette recherche et permet de lui associer une coulisse et deux pavillons
interchangeables. Le même col peut rester verrouillé, se déplacer dans une
plage ou prendre des positions de fabrication imposées.

## Évaluer un écart de diamètre sur le deuxième col

Le calcul suivant porte sur l’instrument retenu. Il conserve les autres cotes, sans nouvelle optimisation. Il faut trois dossiers distincts pour le résultat de recherche, la préparation et l’audit. Les deux derniers doivent être nouveaux.

```shell
python -B -m tools.prepare_profile_audit --result results/landmark_example/best_design/best_design_result.json --config project_specs/CONFIG_LANDMARK_EXAMPLE.yaml --request project_specs/examples/tolerance_audit/landmark_request.json --waist 2 --diameter-delta-mm 0.2 --origin "Exemple numérique sans mesure de fabrication" --output-dir results/landmark_job
python -B -m tools.tolerance_audit --job results/landmark_job/job.json --output-dir results/landmark_audit --dry-run
python -B -m tools.tolerance_audit --job results/landmark_job/job.json --output-dir results/landmark_audit
```

La première commande prépare une géométrie fixe et trois scénarios. Le résultat source doit tenir dans 2 Mio. Le lecteur accepte jusqu’à 128 tronçons physiques et 64 champs liés. Garder la configuration et la demande à leur emplacement pour que les références relatives restent valides. Le deuxième col comprend le raccord à la sortie de la contraction, les deux extrémités du cylindre et l’entrée de la réouverture. Ces quatre diamètres varient ensemble de **−0,2 mm, 0 ou +0,2 mm**. Le paramètre concerne le diamètre et s’exprime en millimètres. L’écart choisi est illustratif. Le résultat d’origine reste intact.

Dans la réponse de préparation, `ok` indique que le dossier a été créé et relu. Vérifier séparément `all_geometries_valid`. Si cette valeur est fausse, consulter `issue` pour chaque entrée de `geometry` avant de lancer les calculs. Un écart trop grand peut produire un diamètre impossible.

La [demande d’observation](examples/tolerance_audit/landmark_request.json) conserve les pertes et le rayonnement `legacy`. Elle observe le premier maximum passif dans la fenêtre de 50 à 95 Hz, sans obligation musicale. Elle utilise sa propre résolution spectrale. Comparer les trois scénarios **au nominal de cet audit**. Pour un autre instrument, vérifier l’adéquation de la fenêtre et des critères avant de réutiliser cette demande.

Lire les observations dans `results/landmark_audit/result.json` et vérifier la clôture selon le [contrat de l’audit](TOLERANCE_AUDIT_01.md). Les exigences du fichier de demande s’appliquent à l’audit. Les poids du classement de la recherche ne sont pas convertis en obligations. Les trois scénarios ne certifient ni toute la plage intermédiaire, ni la jouabilité, ni la justesse de la note jouée. Aucun essai physique n’est requis pour utiliser cet exemple.

### Repère de vérification

Avec la graine 7 et les fichiers fournis, la recherche de référence a produit 12 conduits distincts. Le modèle sélectionné comporte un premier col de 34 mm entre 39,3 et 44,3 cm et un deuxième de 33 mm entre 94,8 et 102,8 cm. Voici les premières résonances passives simulées avec le réglage spectral de l’audit.

| Diamètre du deuxième col | Écart prescrit | Premier maximum de l’impédance d’entrée |
| --- | --- | --- |
| 32,8 mm | −0,2 mm | 64,72 Hz |
| 33,0 mm | 0 mm | 64,85 Hz |
| 33,2 mm | +0,2 mm | 64,97 Hz |

Ces valeurs arrondies servent à reproduire le calcul. Elles ne fixent aucune tolérance admissible pour la fabrication. La fréquence affichée par la recherche initiale peut différer, car elle utilise une grille de fréquences plus espacée.
