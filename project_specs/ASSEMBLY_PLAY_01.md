# Essayer des hauteurs et des intervalles sur un même instrument

Une commande prépare les scénarios, une autre lance le calcul. Le bilan
compare les résultats **d’un seul candidat à la fois**. Un profil de corps,
ses deux marques de coulisse et sa paire de pavillons doivent fonctionner
ensemble. Une fréquence manquante reste indéterminée.

Deux parcours sont disponibles.

| Besoin | Programme | Effet sur les cotes |
|---|---|---|
| Essayer le montage retenu par la recherche passive | [program.yaml](examples/assembly_play/program.yaml) | `selected` fige les pièces, positions, valeurs dérivées et choix du catalogue. |
| Chercher les positions et le corps ensemble | [search.yaml](examples/assembly_play/search.yaml) | `search` repart de la demande d’origine, avec verrous, champs liés, catalogue et variables. |
| Commencer par un instrument fixe | [fixed.yaml](examples/assembly_play/fixed.yaml) | Une configuration, un corps de longueur variable. Aucune coulisse exigée. |

## Aperçu sur un instrument fixe

Depuis la racine du dépôt sous Linux, avec l’environnement Python du projet.
Les commandes d’aperçu ne lancent ni calcul spectral, ni ajustement de modèle,
ni trajectoire. Les chemins des gabarits sont relatifs au programme.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
AP=project_specs/examples/assembly_play
FIX=project_specs/examples/played_search
python -B -m tools.assembly_play prepare --config "$FIX/config.yaml" \
  --assembly "$FIX/assembly.yaml" --request "$FIX/assembly_request.yaml" \
  --program "$AP/fixed.yaml" --dry-run --text
```

Le gabarit d’origine prescrit ici 70 Hz, deux fenêtres, une pression,
une activité minimale et une durée. Remplacer `--dry-run` par
`--output-dir "$ROOT/fixed"` après avoir créé un répertoire de travail
`ROOT` pour enregistrer la préparation. Une préparation existante est refusée.

## Enchaîner la conception et les essais sur quatre montages

Les exemples reprennent le [corps à deux rétrécissements](PROFILE_ASSEMBLY_01.md).
Les trois [cibles de jeu](examples/profile_assembly/toots.yaml) ont des rôles
différents. Les scénarios partagent ici un [maintien de trois secondes](examples/assembly_play/control.yaml).
Les fenêtres `early` et `late` durent chacune une demi-seconde,
respectivement à partir de 2 s et de 2,5 s. Le scénario à contrôle constant sert à tester
deux observations successives. Il ne prescrit aucun changement automatique de registre.

| Montage | Première résonance passive, ±0,15 Hz | Hauteur jouée supplémentaire |
|---|---:|---|
| Court, compact | 61 Hz | Ré3 (D3, La4 à 440 Hz) ±12 cents, obligatoire sur `early` |
| Long, compact | 59 Hz | Aucune |
| Court, large | 59,4 Hz | Aucune |
| Long, large | 57,4 Hz | 125 ±1 Hz obligatoire sur `early`, 210 Hz ±15 cents observés sur `late` |

Dans chaque montage, la pression, l’activité et la durée restent obligatoires.
Un rapport tardif/précoce de 1,68 ±0,02 est observé sur le montage long et large.
Le changement du court compact au long large exige 5/6 à ±40 cents, sur les
deux fenêtres `early`. Ces choix illustrent une demande utilisateur.
Ils ne fixent aucune préférence par défaut.

```sh
ROOT=$(mktemp -d)
EX=project_specs/examples/profile_assembly
AP=project_specs/examples/assembly_play
CONFIG=project_specs/examples/assembly_path/config.yaml
python -B -m didgeridoo_optimizer.pipeline.run_optimizer \
  --config project_specs/CONFIG_LANDMARK_EXAMPLE.yaml --output-dir "$ROOT/profile"
python -B -m tools.prepare_profile_assembly \
  --result "$ROOT/profile/best_design/best_design_result.json" \
  --kit "$EX/kit.yaml" --config "$CONFIG" --request "$EX/request.yaml" \
  --toots "$EX/toots.yaml" --output-dir "$ROOT/kit"
A="$ROOT/kit/assembly.json"
R="$ROOT/kit/request.json"
python -B -m tools.assembly_path --config "$CONFIG" --assembly "$A" \
  --request "$R" --output-dir "$ROOT/selection"
python -B -m tools.assembly_play prepare --config "$CONFIG" --assembly "$A" \
  --request "$R" --selected-dir "$ROOT/selection" --program "$AP/program.yaml" \
  --output-dir "$ROOT/frozen" --text
python -B -m tools.assembly_play prepare --config "$CONFIG" --assembly "$A" \
  --request "$R" --program "$AP/search.yaml" --output-dir "$ROOT/joint" --text
```

Un résultat passif `not_fully_covered` peut fournir une géométrie finale vérifiée.
La sélection exige une clôture terminale, un historique complet et un témoin
géométrique reconstituable.
Elle ne certifie pas la conformité musicale. Chaque essai vérifie de nouveau
les critères statiques. L’échec établi d’une obligation statique évite les
trajectoires et conserve les hauteurs comme non évaluées.

## Contrôler, lancer, relire

Choisir le dossier préparé avec `P`. Les deux dernières commandes ci-dessous
sont des opérations séparées. Le calcul peut être long et peut s’arrêter
sur un budget ou un ajustement refusé. Pour un contrôle sans lancement,
s’arrêter après `check`.

```sh
P="$ROOT/frozen"
python -B -m tools.assembly_play check --prepared "$P" --text
python -B -m tools.assembly_play run --prepared "$P" --output-dir "$ROOT/result"
python -B -m tools.assembly_play report --prepared "$P" --result-dir "$ROOT/result" --text
```

Omettre `--text` pour le JSON complet. La commande `run` rend le reçu natif et
laisse `program_conforming` à `null`. Seul `report` recoupe les sources, le JOB,
la clôture native, les montages, les lignes de chaque scénario et les intervalles
supplémentaires. Une clôture partielle ou incohérente ne donne aucun bilan confirmé.
Le code de sortie 0 indique que l’opération a abouti, 1 un calcul natif incomplet,
2 un refus. Le lecteur scientifique exige un processus neuf et borné.

| Champ | Sens |
|---|---|
| `conforming`, `witness`, `request_fully_covered` | Verdict, témoin et couverture du moteur natif. |
| `candidates[].criteria` | Valeurs, motifs et marges dans l’ordre natif. Un statut joué peut porter sur plusieurs fenêtres. |
| `candidates[].bindings` | Source, scénario, indices à partir de zéro, vérification et rôle bloquant. |
| `candidates[].comparisons` | Sens du rapport, fréquences effectivement lues, écart signé et marge en cents. |
| `program_conforming`, `program_witnesses` | Au moins un candidat complet satisfait les obligations natives et les comparaisons entre montages. Une observation ne bloque pas. |
| `study_conforming`, `study_witnesses` | En mode `study`, le verdict et les candidats qui respectent aussi les tenues obligatoires. |

Une comparaison obligatoire entre montages exige au moins une obligation
native. En mode `search`, trois choix sont possibles.

- Avec `stop_on_witness: false`, la recherche poursuit ses essais dans le budget disponible. Les intervalles sont vérifiés à la relecture.
- Avec `stop_on_witness: true`, ajouter explicitement `witness_policy: program` à la racine du programme. La recherche attend qu’un même candidat satisfasse les obligations natives **et** tous les intervalles inter-montages obligatoires. Cette option exige au moins une telle comparaison.
- Avec `stop_on_witness: true`, `witness_policy: study` et `study` à la racine, le même candidat doit aussi respecter toutes les dispersions obligatoires. Voir [Arrêter la recherche quand la note tient](ASSEMBLY_STABILITY_01.md).

Le [programme guidé](examples/assembly_play/guided.yaml) illustre le second
choix. La cause d’arrêt devient `assembly_witness_found` si un témoin conjoint
est trouvé. Les décisions portent alors une indication `mandatory_intervals`
pour chaque candidat conforme au sens natif. Le premier témoin natif, les
scores et la règle de déplacement restent inchangés. Le témoin du programme
peut donc être un candidat ultérieur. La relecture contrôle à nouveau les
décisions à partir des acquisitions du candidat.

Pour comparer les registres, vérifier une dispersion, comprendre une tentative
interrompue et évaluer les tolérances de fabrication, consulter le
[guide d’étude](ASSEMBLY_STUDY_01.md).

Une recherche purement descriptive sans obligation ne délivre pas de témoin conforme.
L’absence de témoin ne prouve aucune impossibilité physique.

## Écrire un programme

Le schéma `dcalc.assembly_play.v1` est strict. Hormis l’option d’arrêt ci-dessus, les champs sont explicites,
avec une liste vide pour chaque relation inutilisée.

- `mode` vaut `selected` (avec `--selected-dir`) ou `search` (sans sélection).
  Le fichier de départ est un assemblage natif, y compris pour un corps fixe.
- `fit`, `search`, `budgets` et `scope` suivent [PLAYED-SEARCH](PLAYED_SEARCH_01.md).
  Chaque configuration discrète reçoit au moins un scénario, huit au maximum
  au total. Chaque scénario a un `id`, une `configuration`, un `template`
  [REGISTER-TARGET](REGISTER_TARGET_01.md) et éventuellement `steps_per_call`
  sur le chemin `saved_state`. Les contrôles sont prescrits. Les critères
  existants restent en place, y compris ceux du gabarit.
- `bindings` relie exactement une fois chaque `played_frequency` de la demande à
  un scénario et ses fenêtres nommées. Préciser `id`, `projection`, `criterion`,
  `scenario` et `windows`. La hauteur en Hz ou en note référencée, la tolérance
  positive en Hz ou en cents et le rôle `hard` ou `observe` viennent de la demande.
  La portée doit rester vide. Conserver au moins un autre critère par projection.
  Un critère indisponible sur l’accessibilité d’un toot reste inscrit.
- `intervals` ajoute une exigence native de rapport sur deux fenêtres disjointes
  du même scénario. Le rapport est `numerator` divisé par `denominator`.
  La cible et la tolérance sont sans dimension (unité `'1'`).
- `comparisons` relie deux configurations distinctes du même candidat par des
  couples liaison/fenêtre. Le rapport orienté `to/from` est comparé à la fraction
  `ratio: [numérateur, dénominateur]`, en cents sans réduction à l’octave.
  Les identifiants de configuration distinguent les montages déclarés.
  Ils ne garantissent pas des profils ou des sonorités différents.

Deux hauteurs déléguées au même montage ne peuvent réutiliser des échantillons
sous la même histoire de contrôle, même avec des noms différents. La préparation
détecte aussi des incompatibilités entre plages de hauteur et rapports obligatoires,
y compris les rapports du gabarit et les cycles qui imposeraient à une hauteur
d’être supérieure à elle-même.
`necessary_ranges` fournit des bornes nécessaires par fenêtre après propagation.
Ces bornes ne prédisent aucune fréquence. Une contrainte de jeu non calculable
reste visible dans `unavailable` lorsque sa limite est connue avant l’essai.

## Coût et traçabilité

| Exemple | Candidats au plus | Ajustements sans réemploi entre montages ou candidats | Pas prescrits au plus |
|---|---:|---:|---:|
| Corps fixe | 8 | 8 | 288 000 |
| Kit retenu | 1 | 4 | 144 000 |
| Recherche du kit | 8 | 32 | 1 152 000 |

Les compteurs décrivent des passages complets, avant rejet, arrêt ou réemploi.
Une trajectoire peut exiger plusieurs appels. Le maillage d’un kit tient compte
des pièces effectivement montées et des deux tubes entiers, y compris à
exposition nulle. Les plafonds de calcul, de durée, de mémoire et de volume
continuent de s’appliquer.

Conserver les sources, le résultat de sélection éventuel et le dossier préparé
à leur emplacement. `original_request.json` garde la demande entière.
`static_request.json` omet uniquement les fréquences déléguées et, en mode figé,
les choix déjà réalisés. `links.json` conserve les identités et correspondances.
`job.json` lie les scénarios compilés au manifeste. Toute modification appelle
une nouvelle préparation dans un autre dossier. Le lecteur refait les contrôles
d’affectation des pics passifs à partir des acquisitions enregistrées.

Les exemples gardent la simulation passive du kit en `legacy` et demandent
explicitement `zk` pour l’ajustement joué. Aucun défaut global ne change.
Les paramètres des lèvres et les tolérances d’exemple restent à calibrer.
Une périodicité simulée n’établit ni l’accès au toot pour une personne,
ni le timbre, ni une transition continue entre deux positions.
