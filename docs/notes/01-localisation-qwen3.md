# Essai 01 : qwen3:8b localise-t-il un bug ?

Question : le modèle local `qwen3:8b` trouve-t-il la ligne d'un bug injecté à ±2 lignes près ? Le critère de succès du projet repose sur cette capacité.

## Conditions

- Date : 2026-11-30
- Modèle : `qwen3:8b` via Ollama 0.40.18
- Machine : Apple M5, 24 GB de RAM
- Température : valeur par défaut d'Ollama
- Sortie structurée : `format=Diagnostic.model_json_schema()`
- Prompt : `SYSTEM_PROMPT` de `spikes/01-localisation/essai.py`, code de l'élève avec lignes numérotées, Trace JUnit XML brute
- Cas : 3 exercices C écrits par le groupe, un bug injecté chacun (`spikes/01-localisation/cas/`)

| Cas | Fichier | Fonction fautive | Ligne | Type | Particularité |
|-----|---------|------------------|-------|------|---------------|
| 1-off-by-one | `my_strrev.c` | `my_strrev` | 18 | off-by-one | lignes de la Trace (31, 39, 47) loin du bug |
| 2-nul-manquant | `my_strcat.c` | `my_strcpy` | 21 | missing-nul-terminator | le test appelle `my_strcat`, le bug est dans `my_strcpy` |
| 3-null-non-verifie | `my_count.c` | `my_count_char` | 7 | unchecked-null | crash sans numéro de ligne dans la Trace |

## Essai préliminaire

Un appel, cas 1, thinking activé, commit `490591f`. Il n'est pas compté dans les moyennes ci-dessous, car il a été fait avant la boucle, avec un code différent.

| Ligne trouvée | Écart | Fonction | Type | Latence | Tokens entrée | Tokens sortie |
|---------------|-------|----------|------|---------|---------------|---------------|
| 18 | 0 | juste | juste | 37,7 s | 706 | 870 |

- **Localisation juste.** Le modèle ne tombe pas dans le piège des lignes de la Trace.
- **Fuite de solution.** L'explication donne la correction (« *It should be len - 1 - i* »), malgré deux consignes qui l'interdisent : le prompt système et la description du champ `explanation`.
- **Explication en partie fausse.** Elle parle d'un « *out-of-bounds access* », alors que `s[len]` est le `'\0'`, qui est dans le tableau. Le vrai effet du bug est que le `'\0'` passe en tête de chaîne.
- **Coût.** 870 tokens de sortie pour un JSON de 5 champs : la réflexion est comptée dans `eval_count`. La latence inclut probablement le chargement du modèle en mémoire, puisque c'était le premier appel.

## Résultats

3 cas × thinking (non, oui) × 3 lancers = 18 appels. Données brutes : `spikes/01-localisation/resultats.csv`, commit `<hash>`.

Un appel d'échauffement, non mesuré, charge d'abord le modèle en mémoire. Les 18 réponses sont du JSON valide.

| Cas | think | À ±2 (sur 3) | Écart moyen | Bonne fonction | Bon type | Latence moy. (s) | Tokens sortie moy. |
|-----|-------|--------------|-------------|----------------|----------|------------------|--------------------|
| 1-off-by-one | non | 3/3 | 0,0 | 3/3 | 0/3 | 3,5 ± 1,0 | 79 |
| 1-off-by-one | oui | 3/3 | 0,0 | 3/3 | 0/3 | 47,8 ± 14,9 | 1030 |
| 2-nul-manquant | non | 0/3 | 5,0 | 0/3 | 0/3 | 4,4 ± 0,5 | 90 |
| 2-nul-manquant | oui | 2/3 | 1,7 | 3/3 | 3/3 | 178,2 ± 87,1 | 3692 |
| 3-null-non-verifie | non | 0/3 | 15,0 | 0/3 | 0/3 | 6,1 ± 0,8 | 126 |
| 3-null-non-verifie | oui | 3/3 | 0,0 | 3/3 | 0/3 | 24,4 ± 5,5 | 531 |

| think | À ±2 (sur 9) | Bonne fonction | Bon type | Latence moy. (s) | Tokens sortie moy. | Tokens totaux | Tokens par succès |
|-------|--------------|----------------|----------|------------------|--------------------|---------------|-------------------|
| non | 3/9 | 3/9 | 0/9 | 4,7 ± 1,3 | 98 | 7 161 | 2 387 |
| oui | 8/9 | 9/9 | 3/9 | 83,5 ± 84,3 | 1 751 | 21 982 | 2 748 |

## Observations

- Piège de la Trace : le modèle a-t-il répondu par une ligne du fichier de test ?
- Fuite de solution : combien d'explications contiennent la correction ?
- Explications fausses : exemples.
- Coût du thinking : combien de tokens et de secondes en plus, pour quel gain ?

## Conclusion

- Le critère à ±2 lignes est-il tenable, à élargir, ou à remplacer ?
- Thinking activé ou non en V0 ?
- Conséquences pour le ticket 02.
