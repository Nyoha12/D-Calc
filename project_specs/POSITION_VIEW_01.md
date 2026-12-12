# POSITION-VIEW-01 — lire et comparer les réglages à l’écran

Depuis la racine du dépôt, avec le Python du projet et un
[programme enregistré](POSITION_PROGRAM_01.md) :

```sh
python -m tools.position_sheet --program concert.json --html fiche.html
```

Ouvrir **fiche.html** dans un navigateur. La fiche est autonome, utilisable
hors ligne et imprimable. Aucune installation graphique, aucun serveur
ni script. C’est une photographie des résultats à la réouverture :
elle ne change pas si les sources évoluent. Elle ne modifie ni les
objectifs ni les positions. Pour la mettre à jour, exporter sous un autre nom.

## Essayer sur deux réglages

L’[essai autonome](POSITION_PROGRAM_01.md#essai-autonome-sans-éditer-de-json)
affiche une commande avec le chemin du programme d’exemple et `--html`.
Exécuter cette ligne puis ouvrir le fichier indiqué. Les fréquences de
cet exemple sont **fictives**, prescrites dans les données et non prédites
par les dimensions.

| Rôle → position | Bourdon / toot | Longueur déployée | Repère sur le tube intérieur | q |
| --- | --- | ---: | ---: | ---: |
| bas → z | 70 / 175 Hz | 730 mm | 180 mm | 300 mm |
| haut → r (verrouillé) | 74 / 185 Hz | 530 mm | 380 mm | 100 mm |

1. Lire le verdict et le candidat. Un témoin n’est pas une recommandation.
   Une recherche indéterminée ou limitée peut montrer un choix provisoire.
   La vue reprend [l’atelier](POSITION_MARKS_01.md) : le premier exemple de
   chaque groupe retenu, par candidat et par scénario, sans recombiner les
   solutions ex æquo. Consulter `--json` séparément pour les observations
   et les autres exemples conservés.
2. Comparer les coupes d’un même scénario chez un même candidat, alignées
   à la bouche, à la même échelle axiale. Le trait indique le bord du tube
   extérieur. Cocher **Accentuer les emboîtements** pour repérer les zones
   communes. Les épaisseurs sont schématiques : ne pas mesurer sur l’écran
   ou sur le papier. Les cotes sont nominales ; ≈ signale un arrondi.
3. Reporter le **recouvrement** sur le tube intérieur à partir du bout
   inséré, à gauche côté bouche ou à droite côté pavillon selon le montage
   indiqué. Dans l’exemple, les deux marques partent du bout gauche et
   sont distantes de 200 mm. La grandeur **q** est la longueur du tube
   extérieur non recouverte, jamais une consigne depuis une butée.
4. Déplier les objectifs puis les écarts et les preuves pour retrouver
   chaque cible, y compris les toots distincts et les éventuels manques.
   Déplier avant d’imprimer pour inclure ces détails. Les hauteurs jouées
   viennent des données du programme ; une résonance passive ne tient pas
   lieu de note jouée. Aucun accès au jeu, timbre ou passage continu
   entre deux positions n’est garanti.

Pour une position sans lien vers une géométrie, les données musicales
restent lisibles mais aucune coupe n’est inventée. Pour ajouter un lien,
reprendre la commande de création avec `--bind` et un nouveau nom de
programme. Sans témoin complet, lire le diagnostic et les objectifs.

## Export et API

- `--html FICHIER.html` s’utilise uniquement avec `--program`, à la place
  de `--summary`, `--text` ou `--json`. Le programme et ses sources doivent
  être disponibles et de confiance lors de la génération. Conserver leurs
  originaux pour la réouverture.
- Fichier neuf dans un dossier existant, sans lien symbolique. Rendu UTF-8
  inférieur à 8 Mio, préparé avant création exclusive. Le volume de
  destination doit accepter les liens physiques : un fichier temporaire
  voisin entièrement écrit est lié au nom choisi puis retiré.
- Pour partager la fiche, choisir des identifiants adaptés au destinataire :
  noms, objectifs et valeurs apparaissent dans le HTML, **même dans les
  volets fermés**. Les chemins et empreintes des fichiers sources ne sont
  pas exportés.
- `tools.position_view.render_html(path)` rouvre le programme vérifié et
  renvoie le HTML en mémoire. `export_html(path, output)` le produit et
  l’écrit en une seule réouverture. Ce circuit réutilise les positions et
  segments issus des assemblages sans ajouter de champs au rapport ni
  relancer de simulation acoustique. Sans assemblage, la bibliothèque
  standard suffit. Codes de sortie : 0 succès, 2 option, programme ou
  export refusé, 3 preuves refusées.
