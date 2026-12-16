# ACU — Assistant Copilot Unit

Agent qui aide les assistants d'une piscine de C à traiter les tickets des élèves : il localise le bug à partir du code et de la trace de la moulinette, puis rédige un brouillon de réponse fait d'indices, jamais de la correction. Un assistant humain valide chaque brouillon avant l'envoi.

Projet étudiant (EPITA SCIA, module agentique). Non affilié aux ACU ni à l'EPITA. Toutes les données sont synthétiques, et l'inférence est strictement locale (Ollama).

## Prérequis

- Docker et Docker Compose
- Sur Mac : [Ollama](https://ollama.com) installé sur la machine, avec les modèles `qwen3:8b` et `llama3.2` (secours)

## Lancer sur Mac

Le conteneur utilise l'Ollama de la machine hôte (les GPU Apple ne sont pas accessibles depuis Docker).

```bash
ollama pull qwen3:8b && ollama pull llama3.2
mkdir -p runs
docker compose build
docker compose up app
```

## Lancer sur Linux

Ollama tourne dans un conteneur (profil `linux`). Le premier lancement télécharge les deux modèles, environ 7 Go.

```bash
mkdir -p runs
docker compose --profile linux up -d ollama
docker compose exec ollama ollama pull qwen3:8b
docker compose exec ollama ollama pull llama3.2
OLLAMA_HOST=http://ollama:11434 docker compose up app
```

Le service Ollama tourne sur CPU par défaut : un Diagnostic peut alors prendre plusieurs minutes. Si des appels dépassent le délai, l'augmenter : `ACU_TIMEOUT_S=1200 docker compose up app`.

## Traiter un autre Ticket

Un Ticket est un mail au format `.eml`. Les fichiers `.c` et la `trace.xml` sont en pièces jointes quand la question porte sur le code ou la trace (voir `data/exemples/T-001.eml`) ; une question de notation peut n'avoir aucune pièce jointe. Son identifiant est le nom du fichier.

La nétiquette est vérifiée avant tout appel au modèle. `data/exemples/T-002.eml` ne la respecte pas : il produit un `rejection.md` au lieu d'un brouillon.

```bash
docker compose run --rm app process data/exemples/T-001.eml --variant base --run 2
docker compose run --rm app process data/exemples/T-002.eml
```

## Valider le brouillon

Le traitement s'arrête avant le brouillon final et affiche l'écran de validation. Un assistant reprend ensuite le ticket avec une décision (mêmes `--variant`, `--run` et `--out` que pour `process`) :

```bash
docker compose run --rm app review T-001                                # revoir l'écran de validation
docker compose run --rm app review T-001 --approve                      # valider
docker compose run --rm app review T-001 --edit runs/reponse.md         # remplacer par ce texte
docker compose run --rm app review T-001 --reject "mauvaise fonction"   # rejeter : rien à envoyer
```

Avec Docker, le fichier de `--edit` doit être dans `runs/`, le dossier partagé avec le conteneur. `process --auto-approve` valide sans relecture humaine : c'est réservé aux campagnes d'évaluation.

## Quand le modèle échoue

Un appel échoue s'il dépasse 300 secondes (`ACU_TIMEOUT_S`), si le serveur renvoie une erreur ou si la réponse ne respecte pas le format attendu. Chaque étape a droit à trois essais : deux avec `qwen3:8b`, puis un avec `llama3.2`. Chaque essai a sa ligne dans `costs.csv` (`attempt=2` et `attempt=3` dans `notes`) et dans le journal.

Si les trois essais échouent, le ticket continue quand même. L'écran de validation et le journal indiquent alors « résultat partiel » et les étapes à reprendre à la main.

## Sorties

Les sorties vont dans `runs/<variante>/run<n>/<id du ticket>/` :

| Fichier | Contenu |
|---|---|
| `netiquette_review.json` | les règles de nétiquette floues (objet, politesse, ton) que l'assistant doit relire ; jamais un rejet |
| `problems.json` | les problèmes du ticket avec leur catégorie (`code`, `trace`, `notation`, `out_of_scope`) et, pour chaque problème à déboguer, le diagnostic : fichier, fonction, ligne, type du bug et explication |
| `proposal.md` | le brouillon proposé par l'agent, en attente de validation |
| `decision.json` | la décision de l'assistant, avec son commentaire |
| `draft.md` | la réponse finale, écrite seulement après validation ou modification |
| `rejection.md` | le rejet nétiquette, à la place du diagnostic et du brouillon |
| `journal.md` | le journal lisible : étapes faites, en cours, à faire |
| `checkpoint.sqlite` | l'état du graphe en pause ; il contient le code de l'élève |
| `journal.jsonl` | un événement par étape, relié aux coûts par `call_id` |
| `runs/costs.csv` | une ligne par appel au modèle : tokens, latence, statut |

## Tests

Les tests tournent hors ligne, avec un faux serveur de modèle.

```bash
docker compose run --rm test
```

Sans Docker : `uv run pytest`.
