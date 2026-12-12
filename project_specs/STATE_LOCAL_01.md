# STATE-LOCAL-01 — perturbations du repos et fenêtres de jeu

Le diagnostic optionnel répond à une question locale : **à commande fixe, une
petite perturbation de l’équilibre croît-elle ou décroît-elle dans le modèle
discret ?** Une périodicité jouée n’est rapportée que si l’expérience prescrite
l’a effectivement établie sur la fenêtre indiquée. Aucun balayage, ajustement,
pas temporel ou calcul TMM n’est lancé par ce diagnostic.

## Utilisation

Dans un processus POSIX neuf, depuis le dépôt, avec l’environnement de D-Calc :

~~~bash
python -B -m tools.state_local --plan plan.json
python -B -m tools.state_local --read-result resultat --json
~~~

Les deux entrées sont exclusives. La première accepte un plan REGISTER-TARGET
JSON/YAML de type `saved_state`. La seconde désigne un dossier REGISTER-TARGET
complet dont les entrées, la chaîne de reprise et les preuves sont encore
accessibles ; elle prend la demande de ce seul résultat. Elle ne propose aucune
compatibilité historique. L’option `--json` remplace le texte français sur la
sortie standard. Aucun rapport n’est écrit dans les dossiers d’entrée.

Exemple reproductible sur les données publiques du dépôt, dans un répertoire
neuf (le premier appel prépare seulement un petit plan) :

~~~bash
python -B -c "from pathlib import Path; from didgeridoo_optimizer.tests.test_state_register_cli import saved_plan; d=Path('demo-local'); d.mkdir(); saved_plan(d/'plan.json')"
python -B -m tools.state_local --plan demo-local/plan.json
~~~

Le cas B utilise une simulation TMM acquise, pas une mesure. Deux plateaux
commandent 1 500 puis 1 700 Pa. Le premier mode dominant est réel, décroissant
(≈ −0,911 s⁻¹), le premier oscillant est à environ 68,5458 Hz. Ce dernier ne
fournit aucune note jouée. La fenêtre « hold » n’est pas acquise en mode plan ;
dans le résultat court des tests, ses 48 pas restent insuffisants pour
l’observation, même si l’activité est renseignée. Le second plateau n’a pas
de fenêtre prescrite.

L’API de lecture `didgeridoo_optimizer.pipeline.state_local.analyze` prend un
seul argument nommé, `plan=...` ou `read_result=...`. Elle renvoie le même
dictionnaire que la commande JSON, et laisse à l’appelant les limites de
ressources et la gestion des erreurs. Pour la commande autonome : 1 fil BLAS
avant import de NumPy, plafond de 768 Mio, 175 s CPU et alarme murale de
175 s, 8 Mio par rapport. Un processus commandé avec des limites plus strictes
les conserve. Codes : 0 = rapport produit, y compris si le signe reste
indéterminé ; 2 = entrée invalide, non confirmée ou non prise en charge ;
3 = erreur instrumentale interceptée. Un dépassement fatal des limites
système peut interrompre le processus sans rapport.

## Référence analytique synthétique

Exemple autonome en mémoire, sans acquisition ni entrée de simulation :

~~~python
import math
import numpy as np
from didgeridoo_optimizer.nonlinear.lips import DimensionedLipParameters
from didgeridoo_optimizer.nonlinear.passive_state import PassiveState
from didgeridoo_optimizer.nonlinear.state_local import diagnose
from didgeridoo_optimizer.reporting.state_local import describe

w = math.tau * 70
g = w / 8
model = PassiveState([[0., w], [-w, 0.]], [0., math.sqrt(1e7 * g)],
                     np.diag([0., math.sqrt(g), 0.]), omega_ref=1., Zscale=1.,
                     sample_rate_hz=12000, coefficient_origin="synthetic quartic")
params = DimensionedLipParameters(mouth_pressure_kpa=4003.21108643 / 1000)
print(describe(diagnose(model, params, 1.204)))
print("Note jouée : non observée (aucune trajectoire).")
~~~

À cette commande seulement : « Équilibre marginal ; signe indéterminé. »
Le mode discret vaut 64,8551 Hz ; sa fréquence continue vaut environ 64,8613 Hz.
Le code ne recherche pas de seuil. La fonction de calcul en mémoire n’établit
pas la provenance d’une acquisition. Les tests comparent les deux paires du
quartique indépendant et les signes de part et d’autre de ce point.

## Admission et portée des résultats

- Les contrôles par plateau proviennent de `active_parameters` : source idéale,
  signe inward −1 et port conjugate. Le cas, le DESIGN et ses identifiants
  d’assemblage, de configuration et de scénario lorsqu’ils sont déclarés dans
  les métadonnées restent distincts de l’identité acoustique. Rien n’est
  étendu à une autre position, à une interpolation ou à une transition.
- Le précontrôle REGISTER-TARGET (`preflight`, `check_inputs`) et la validation
  de la réalisation (`load_verified`, qui rappelle `case_context`) conservent
  les modèles, fichiers, recettes et domaines natifs. Le hachage du fichier
  modèle et celui des paramètres ne sont pas interchangeables. Une admission
  ne transforme pas une provenance documentaire en preuve d’auteur.
- En mode résultat, le lecteur strict vérifie les marqueurs, les empreintes,
  les observations et les critères contre les séries. Il faut une exécution
  `ok`, `complete`, des compteurs entiers concordants et un reçu du calcul
  cohérent. Par prudence, STATE-LOCAL exige que le journal `worker.log`
  soit lié au manifeste et contienne uniquement l’objet JSON du reçu ;
  des avertissements avant cet objet entraînent un refus même si le lecteur
  REGISTER-TARGET accepte le dossier. Le plan du dossier accepté détermine
  seul la demande. Lors du nouveau précontrôle, on compare demande,
  source, entrées et métadonnées, jamais la clé d’exécution entière : la
  destination, le parent et le nombre de nouveaux pas peuvent changer lors
  d’une reprise. Les fenêtres sont lues sur les octets liés au manifeste.
- La fidélité porte sur les échantillons acoustiques audités. Le calcul à
  0 Hz est marqué extrapolé si cette fréquence est hors domaine. Même un
  mode situé dans la bande ne constitue pas une validation physique.
  Paramètres des lèvres : à calibrer. Diagnostic : déduit du code natif.

## Calcul et garde-fous numériques

La fermeture statique utilise la valeur DC du `PassiveState` avec l’énumérateur
natif d’équilibres. Son option interne `fir_dc` ne construit aucun FIR. La
linéarisation exige une branche libre régulière unique, des résidus admissibles
et une marge d’unicité du port au-dessus de la garde d’arrondi native. Le
débit aval inclut le débit induit : δU = b δx − c δp − Ad δv, où b et c
viennent de `free_tangent`. La réponse instantanée continue, la charge
affine au pas médian et la valeur DC sont trois quantités distinctes.

La dérivation directe au pas médian est comparée à la transformation bilinéaire
du jacobien continu J, (I − J/(2 fs))⁻¹ (I + J/(2 fs)). Les erreurs relatives
de matrice et de résidu propre doivent rester respectivement sous 10⁻⁸ et
10⁻⁹ ; l’écart maximal entre multiplicateurs appariés doit rester sous 10⁻⁷.
Les paires conjuguées sont conservées avec multiplicité deux. Le taux discret
est fs ln|z| en s⁻¹ ; la fréquence discrète d’une paire est fs |arg z| / (2π)
en Hz. Un pôle réel n’a pas de hauteur. Le signe est indéterminé lorsque
le taux est au plus 0,01 s⁻¹ en valeur absolue, que la distance au cercle
unité ne dépasse pas 100 fois l’écart spectral, que la partie réelle continue
est sur l’axe à 10⁻⁸ s⁻¹ près ou que les signes divergent. Ce sont des gardes
de lecture, pas une bande physique ou une incertitude calibrée.

## Lire le JSON v1

`dcalc.state_local.report.v1` sépare `acoustic_context`, `scenario`,
`plateaus`, `windows`, `requested_criteria` et `obligations`. Les sources propres
au diagnostic figurent dans `diagnostic_sources_sha256` sans modifier la
politique du lecteur. Un éventuel `acquisition.context_sha256` identifie
l’exécution effectivement relue.

Dans `plateaus[].local`, `dominant_index`, `oscillatory_index`,
`unstable_indices` et `marginal_indices` indexent `modes` à partir de zéro.
Une instabilité résolue l’emporte sur une autre paire marginale ; sinon
le verdict est marginal si un signe manque, stable si tous les modes
décroissent. Les statuts `boundary`, `contact`, `ambiguous`, `unsupported`
et `unresolved` ne produisent pas de liste de modes. Une faute de données
ou d’intégrité interrompt l’analyse.

Ces modes décrivent l’état complet, états découplés compris. Leur observabilité
au port n’est pas établie : même un mode oscillant ne garantit pas de pic de
pression. La périodicité observée dans `windows[].observation.frequency_hz`, le pic
spectral, les passages et l’activité sont des observables distinctes. Une
valeur absente reste nulle au sens JSON (`null`) avec motif. Les obligations
natives restent non compensables : un mode local n’en valide aucune. Ni le
timbre, ni les toots, ni la stabilité d’un cycle joué, ni les autres dimensions
de jouabilité ne sont déduits de ce diagnostic. Aucun changement de recherche,
de score, de coefficients ou du défaut legacy.
