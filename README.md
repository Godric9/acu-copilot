# ACU — Assistant Copilot Unit

Agent qui aide les assistants d'une piscine de C à traiter les tickets des élèves : il localise le bug à partir du code et de la trace de la moulinette, puis rédige un brouillon de réponse fait d'indices, jamais de la correction. Un assistant humain valide chaque brouillon avant l'envoi.

Projet étudiant (EPITA SCIA, module agentique). Non affilié aux ACU ni à l'EPITA. Toutes les données sont synthétiques, et l'inférence est strictement locale (Ollama).

## Prérequis

- Docker et Docker Compose
- Sur Mac : [Ollama](https://ollama.com) installé sur la machine, avec le modèle `qwen3:8b`

## Lancer sur Mac

Le conteneur utilise l'Ollama de la machine hôte (les GPU Apple ne sont pas accessibles depuis Docker).

```bash
ollama pull qwen3:8b
mkdir -p runs
docker compose build
docker compose up app
```

## Lancer sur Linux

Ollama tourne dans un conteneur (profil `linux`). Le premier lancement télécharge le modèle, environ 5 Go.

```bash
mkdir -p runs
docker compose --profile linux up -d ollama
docker compose exec ollama ollama pull qwen3:8b
OLLAMA_HOST=http://ollama:11434 docker compose up app
```

Le service Ollama tourne sur CPU par défaut : un Diagnostic peut alors prendre plusieurs minutes.

## Traiter un autre Ticket

Un Ticket est un mail au format `.eml`. Les fichiers `.c` et la `trace.xml` sont en pièces jointes quand la question porte sur le code ou la trace (voir `data/exemples/T-001.eml`) ; une question de notation peut n'avoir aucune pièce jointe. Son identifiant est le nom du fichier.

La nétiquette est vérifiée avant tout appel au modèle. `data/exemples/T-002.eml` ne la respecte pas : il produit un `rejection.md` au lieu d'un brouillon.

```bash
docker compose run --rm app process data/exemples/T-001.eml --variant base --run 2
docker compose run --rm app process data/exemples/T-002.eml
```

Les sorties vont dans `runs/<variante>/run<n>/<id du ticket>/` :

| Fichier | Contenu |
|---|---|
| `netiquette_review.json` | les règles de nétiquette floues (objet, politesse, ton) que l'assistant doit relire ; jamais un rejet |
| `problems.json` | les problèmes du ticket avec leur catégorie (`code`, `trace`, `notation`, `out_of_scope`) et, pour chaque problème à déboguer, le diagnostic : fichier, fonction, ligne, type du bug et explication |
| `draft.md` | le brouillon de réponse à l'élève |
| `rejection.md` | le rejet nétiquette, à la place du diagnostic et du brouillon |
| `journal.jsonl` | un événement par étape, relié aux coûts par `call_id` |
| `runs/costs.csv` | une ligne par appel au modèle : tokens, latence, statut |

## Tests

Les tests tournent hors ligne, avec un faux serveur de modèle.

```bash
docker compose run --rm test
```

Sans Docker : `uv run pytest`.
