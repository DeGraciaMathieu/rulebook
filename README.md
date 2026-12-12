# rulebook

Extrait l'intégralité des règles d'un PDF de jeu de société (texte **et**
images/icônes), puis permet de poser des questions de règles dans un chat en
terminal.

## Comment ça marche

Pas de RAG ni de base vectorielle : les livrets de règles tiennent largement
dans le contexte du modèle, et c'est ce qui rend l'outil précis.

1. **Ingestion** (`rulebook ingest`) — le PDF est envoyé tel quel à
   Claude Opus 5.5, qui voit chaque page comme texte + image (donc lit les
   icônes, schémas et exemples illustrés). Deux passes :
   - *Passe 1* : extraction exhaustive et structurée des règles en markdown,
     avec une section dédiée aux icônes et les pages sources `[p. X]`.
   - *Passe 2* : relecture du PDF contre l'extraction — corrections, règles
     portées uniquement par les images, cas limites, erreurs fréquentes.

   Résultat dans `games/<jeu>/` : `rules.md`, `edge-cases.md`, `meta.json`.

2. **Chat** (`rulebook chat`) — la base de connaissances complète est chargée
   dans le prompt système avec du *prompt caching* : la première question paie
   le chargement, les suivantes lisent le cache (~10 % du prix). Le modèle
   répond en arbitre, en citant la règle et sa page.

## Prérequis

- `uv` (déjà présent sur la machine).
- Une clé API Anthropic : `export ANTHROPIC_API_KEY=...` ou `ant auth login`.

## Usage

```bash
cd ~/Projects/Lab/rulebook
uv sync                                        # une fois

uv run rulebook ingest ~/Downloads/regles-narak.pdf --name "Les Ruines Perdues de Narak"
uv run rulebook list
uv run rulebook chat les-ruines-perdues-de-narak
```

Dans le chat : `/reset` efface la conversation, `/quit` (ou Ctrl-D) quitte.

### Chat web local

```bash
uv run rulebook serve          # http://127.0.0.1:8321
```

Même moteur que le chat terminal, dans le navigateur : sélecteur de jeu,
réponses en streaming avec rendu markdown, historique côté page (bouton
« Réinitialiser »). Le serveur lit `games/` en direct — une nouvelle ingestion
est visible au rechargement de la page, sans redémarrer.

### Mode vérification `--pdf`

```bash
uv run rulebook chat les-ruines-perdues-de-narak --pdf
```

Ajoute le PDF original au contexte : le modèle peut revérifier directement dans
le livret quand la référence écrite ne suffit pas. Premier tour plus cher
(tout le PDF en entrée), puis mis en cache.

## Coûts (ordre de grandeur)

Avec Claude Opus 5.5 (4 $ / M tokens en entrée, 20 $ en sortie) :

- Ingestion d'un livret de 30–40 pages : ≈ 1 à 2 $ (deux passes complètes).
- Question de chat : quelques centimes (la base de règles est servie depuis le
  cache après la première question).

Le nombre de tokens consommés est affiché après chaque appel.

Un repli serveur (`fallbacks: "default"`) est activé : si un classifieur de
sûreté refuse une requête, elle est rejouée automatiquement sur un modèle de
repli dans le même appel. Supprime `FALLBACKS` dans `rulebook/config.py` pour
le désactiver.

## Limites

- PDF de 600 pages / 500 Mo maximum (limites API) — très au-delà de tout
  livret de règles.
- Le PDF téléversé reste stocké côté API (Files API) et est réutilisé par le
  mode `--pdf` ; il peut être supprimé via l'API si besoin.
