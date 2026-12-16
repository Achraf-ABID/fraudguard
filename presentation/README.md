# Présentation de l'équipe (soutenance)

Une présentation interactive dans le navigateur : on avance avec les flèches, un clic sur un bloc ou un piège
ouvre une **page de détail cachée**, et Entrée ou Échap ramène à la slide d'origine. Tout reste dans la même fenêtre.

## La voir

```bash
python presentation/construire.py      # Python 3.11, rien à installer
```

Puis ouvrir `presentation/FraudGuard_presentation.html` dans Edge ou Chrome (double-clic). Le fichier contient
tout, images comprises : il marche sans serveur et sans Internet. Il n'est pas dans Git (on le reconstruit).

| Touche | Effet |
|---|---|
| → , Espace, Entrée | slide suivante (les pages de détail sont sautées) |
| ← | slide précédente |
| Entrée, Échap, une flèche | sur une page de détail : retour à la slide d'origine |
| ↑ ↓ | pages à choix (M5 : données, modèle, seuils) : choix précédent ou suivant |
| clic sur un graphique | l'agrandit au centre ; un clic, Échap ou Entrée le remet en place |
| N | notes de l'orateur (ce qu'on dit) |
| F | plein écran |

## Modifier sa partie

Chacun modifie **son fichier seulement** : pas de conflit entre nous.

| Fichier | Qui | Slides |
|---|---|---|
| `parties/00-ouverture.html` | toute l'équipe | couverture, architecture « qui fait quoi » |
| `parties/m1-elyas.html` | M1 | `m1-role`, `m1-flux` |
| `parties/m2-achraf.html` | M2 | `m2-role`, `m2-masquage` |
| `parties/m3-manel.html` | M3 | `m3-role`, `m3-dag` |
| `parties/m4-maroua.html` | M4 | `m4-role`, `m4-pages` |
| `parties/m5-karim.html` | M5 | `m5-contexte`, `m5-archi` et 11 pages de détail |
| `parties/y-conclusion.html` | toute l'équipe | `conclusion` : 3 leçons du projet, avec leur preuve |
| `parties/z-merci.html` | toute l'équipe | `merci` : dernière slide, logo animé |

Les slides s'affichent dans l'ordre des fichiers, puis dans l'ordre du fichier. Les textes de M1 à M4 ont été
préparés à partir de vos pull requests et de vos README : relisez-les, changez ce que vous voulez.

### Ce qu'il faut savoir

- **Une slide** = `<section class="slide m1" id="m1-xxx" data-kind="main"> … </section>` sur une scène de
  1920 × 1080 (marges de 128 px). `m1` à `m5` donnent la couleur du membre. Préfixer les `id` par son rôle
  (`m2-…`) : ils doivent être uniques.
- **Une page de détail cachée** : `data-kind="detail" data-parent="<id de la slide d'où l'on vient>"`. Elle n'apparaît
  qu'après un clic sur un élément qui porte `role="button" tabindex="0" data-go="<son id>"`. Un bouton retour :
  `<span role="button" tabindex="0" data-back>← Retour</span>`, dans `<div class="pied">`.
- **Les notes de l'orateur** : le texte du `<aside>` à la fin de la section (touche N).
- **Une image** : la mettre dans `images/` en PNG, puis `<img src="{{nom_sans_png}}" alt="ce qu'elle montre" width="…" height="…">`.
  Dans un `<div class="fig">`, elle s'agrandit d'un clic.
- **Une page à choix** : des éléments `role="button" tabindex="0" data-var="x"` (un seul avec la classe `choisie`) et,
  pour chacun, un panneau `data-g="x"` (les autres avec `hidden`) : voir `m5-d-modele` dans `parties/m5-karim.html`.
- **Les styles** : `style.css` est partagé. Classes prêtes : `cartes`/`carte` (grille de 6 cartes), `bx` (bloc de schéma),
  `encart`, `deux` + `col` (deux colonnes), `fig` + `leg` (figure et légende), `table`, `anim d1…d5` (apparition).
  Pour un style propre à sa partie, un `<style>` en tête de son fichier.
- **Les chiffres** : seulement ceux mesurés dans le dépôt (résultats, README, pull requests), jamais estimés.
- Les espaces insécables du français (avant « : », « % », dans 1 852 394…) sont ajoutés tout seuls.

### Vérifier avant la pull request

```bash
python presentation/construire.py
pytest tests/test_presentation.py      # id uniques, chaque clic mène à une slide qui existe, images présentes
```

## Les autres fichiers

| Fichier | Rôle |
|---|---|
| `modele.html` | la page : en-tête, scène, barre de navigation |
| `navigation.js` | flèches, clics, pages à choix, loupe sur les graphiques, notes, plein écran |
| `construire.py` | assemble le tout en une page (images en base64, typographie française) |
| `graphes.py` | redessine les graphes EDA de M5 depuis `ml/resultats/` (demande matplotlib) |
