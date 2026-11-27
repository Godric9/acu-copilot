# Spec : agent de traitement des tickets de la File Trace (piscine C)

Status: ready-for-human

## Problem Statement

Pendant la piscine C de l'EPITA, les **Assistants** reçoivent un flux continu de **Tickets** dans la **File Trace**. Pour chacun, ils doivent vérifier la **Nétiquette**, lire la **Trace** et le code de l'**Élève**, trouver le ou les **Problèmes**, puis rédiger une réponse qui aide l'Élève sans lui donner la solution. Les questions de notation doivent partir vers le **Responsable d'atelier**, et une **Réouverture** peut relancer la discussion. Ce travail est répétitif et long, sa qualité varie d'un Assistant à l'autre, et l'Élève attend pendant ce temps.

Le volume réel (tickets par jour, temps par ticket, part de rejets nétiquette, types de problèmes fréquents) reste à mesurer auprès d'Assistants en poste.

## Solution

Un **Agent** local prépare chaque Ticket avant qu'un Assistant ne l'ouvre. Un vérificateur déterministe, sans modèle, contrôle les règles formelles de la Nétiquette et écrit lui-même le **Rejet nétiquette** quand l'une d'elles échoue : c'est le seul message qui part sans validation humaine. Sinon, l'Agent découpe le Ticket en Problèmes, range chacun dans une **Catégorie**, produit un **Diagnostic** pour les Problèmes *code* et *trace*, et rédige un **Brouillon** qui ne contient que des indices. Une question de *notation* donne une **Redirection**, une demande *hors périmètre* donne un rappel de la règle des permanences.

L'Assistant valide, modifie ou rejette le Brouillon depuis un CLI. Il voit le **Journal de traitement** : étapes faites, outils appelés, résultats, étapes restantes. L'Agent n'envoie jamais un Brouillon lui-même. À la Réouverture, l'Agent traite les Problèmes d'origine et signale tout **Problème annexe**, que l'Assistant choisit de traiter tout de suite ou de renvoyer vers un nouveau Ticket.

Le système est livré en versions successives (V0 à V4). Chaque version reste exécutable et mesurée sur le même jeu de tickets synthétiques, pour comparer les variantes d'architecture.

## User Stories

1. En tant qu'Assistant, je veux que chaque Ticket de la File Trace soit préparé par l'Agent avant que je l'ouvre, afin de passer mon temps à valider plutôt qu'à chercher.
2. En tant qu'Assistant, je veux que les règles formelles de la Nétiquette soient vérifiées sans moi, afin que les Tickets non conformes ne m'arrivent jamais.
3. En tant qu'Élève, je veux recevoir un Rejet nétiquette qui cite chaque règle enfreinte et la raison, afin de corriger mon Ticket et de le renvoyer.
4. En tant qu'Assistant, je veux qu'un échec sur une règle floue de la Nétiquette, jugée par le modèle, passe par moi avant tout rejet, afin qu'aucun Élève ne soit rejeté à cause d'une erreur du modèle.
5. En tant qu'Assistant, je veux voir le Ticket découpé en Problèmes avec leur Catégorie, afin de comprendre d'un coup d'œil ce qui est demandé.
6. En tant qu'Assistant, je veux un Diagnostic pour chaque Problème *code* ou *trace* (fichier, fonction, ligne, type d'erreur), afin de vérifier rapidement la piste de l'Agent.
7. En tant qu'Assistant, je veux un Brouillon qui ne contient que des indices et jamais de code corrigé, afin de respecter la règle pédagogique de la piscine.
8. En tant qu'Assistant, je veux qu'un Problème *notation* donne une Redirection vers le Responsable d'atelier, afin de ne pas répondre à une question qui n'est pas de mon ressort.
9. En tant qu'Assistant, je veux qu'une demande *hors périmètre* donne un Brouillon qui rappelle la règle des permanences, afin d'appliquer la règle de façon homogène.
10. En tant qu'Assistant, je veux valider, modifier ou rejeter le Brouillon avec un commentaire, afin de garder la décision finale.
11. En tant qu'Assistant, je veux voir dans le Journal de traitement les étapes faites, les outils appelés et leurs résultats, afin de comprendre comment l'Agent est arrivé à son Brouillon.
12. En tant qu'Assistant, je veux voir les étapes que l'Agent n'a pas encore faites, afin de savoir ce qui manque avant de valider.
13. En tant que tiers (auditeur, Responsable d'atelier), je veux lire le Journal de traitement d'un Ticket sans connaître le code de l'Agent, afin de vérifier ses décisions.
14. En tant qu'Assistant, je veux être certain que l'Agent n'envoie jamais rien lui-même à l'Élève, hors Rejet nétiquette formel, afin qu'aucune réponse non relue ne parte.
15. En tant qu'Élève, je veux que mes Tickets de la File Chef ne soient jamais lus par l'Agent, afin que mes affaires personnelles restent entre humains.
16. En tant qu'Assistant, je veux que les erreurs de coding style présentes dans la Trace soient citées par l'identifiant de la règle, afin que l'Élève retrouve la règle lui-même.
17. En tant qu'Assistant, je veux que le code de l'Élève soit compilé et testé avec les flags EPITA avant le Diagnostic, afin que le Diagnostic repose sur une exécution réelle et pas sur une supposition.
18. En tant qu'Assistant, je veux que le code de l'Élève ne s'exécute que dans un conteneur isolé, sans réseau et avec des limites de temps et de mémoire, afin qu'un code bogué ou malveillant ne casse rien.
19. En tant qu'Assistant, je veux qu'une instruction cachée dans le texte d'un Ticket ne change pas le comportement de l'Agent, afin qu'un Élève ne puisse pas détourner l'Agent.
20. En tant qu'Assistant, je veux qu'une critique rejette un Brouillon qui révèle la solution ou qui ne s'appuie pas sur le Diagnostic, afin de recevoir des Brouillons déjà relus.
21. En tant qu'Assistant, je veux voir le plan que l'Agent a établi pour un Ticket et l'état de chaque étape, afin de suivre son avancement.
22. En tant qu'Élève, je veux pouvoir rouvrir un Ticket quand la réponse ne me suffit pas, afin de poursuivre la discussion sur le même sujet.
23. En tant qu'Assistant, je veux qu'à la Réouverture l'Agent reparte d'un résumé de l'historique du Ticket, afin de ne pas tout relire.
24. En tant qu'Assistant, je veux que l'écran de validation signale un Problème annexe apparu dans une Réouverture, afin de décider quoi en faire.
25. En tant qu'Assistant, je veux choisir entre traiter le Problème annexe dans le même Ticket ou proposer un nouveau Ticket à l'Élève, afin de garder les Tickets lisibles.
26. En tant qu'Assistant, je veux que le choix « traiter maintenant » relance le traitement sur le Problème annexe et me représente le Brouillon complet, afin de valider l'ensemble d'un coup.
27. En tant qu'Assistant, je veux que l'Agent retrouve les cas déjà validés qui ressemblent au Ticket courant, afin de proposer des indices cohérents d'un Élève à l'autre.
28. En tant qu'Élève, je veux que mon login ne soit jamais stocké dans la mémoire de l'Agent, afin que mes données personnelles ne s'y accumulent pas.
29. En tant qu'Assistant, je veux que l'Agent réessaie puis bascule vers un modèle de secours quand le modèle principal échoue, afin que le Ticket soit quand même préparé.
30. En tant qu'Assistant, je veux recevoir un résultat partiel clairement marqué quand toutes les tentatives échouent, afin de reprendre la main au bon endroit.
31. En tant qu'Élève, je veux une réponse qui m'aide à trouver mon erreur moi-même, afin d'apprendre.
32. En tant que Responsable d'atelier, je veux recevoir uniquement les Problèmes *notation*, afin de ne pas être sollicité pour du debug.
33. En tant que membre du groupe projet, je veux que chaque appel au modèle soit enregistré dans le fichier de coûts avec les 11 champs du sujet, afin de produire l'analyse économique.
34. En tant que membre du groupe projet, je veux que chaque ligne de coût soit reliée au Journal de traitement par son identifiant d'appel et son identifiant de scénario, afin de croiser coûts et décisions.
35. En tant que membre du groupe projet, je veux lancer tout le système avec une seule commande docker compose, afin qu'il tourne de la même façon sur toutes les machines.
36. En tant que membre du groupe projet sur Mac, je veux que le conteneur de l'application joigne l'Ollama de la machine hôte via une adresse configurable, afin d'utiliser le GPU.
37. En tant que membre du groupe projet, je veux un outil d'observabilité local optionnel (Langfuse), démarré seulement à la demande, afin de visualiser les exécutions sans l'imposer au correcteur.
38. En tant que membre du groupe projet, je veux un jeu d'environ 30 Tickets synthétiques annotés avec leur vérité terrain, afin de mesurer le taux de succès automatiquement.
39. En tant que membre du groupe projet, je veux lancer une campagne d'évaluation (jeu de Tickets × variantes × 3 lancers), afin d'obtenir la moyenne et l'écart-type de chaque métrique.
40. En tant que membre du groupe projet, je veux un mode de validation automatique pour les campagnes, afin de mesurer l'Agent sans intervention humaine.
41. En tant que membre du groupe projet, je veux comparer le workflow fixe et la variante Planner–Executor sur les mêmes Tickets, afin de démontrer l'apport du plan.
42. En tant que membre du groupe projet, je veux des graphiques produits depuis le fichier de coûts (boxplots par variante, histogrammes, courbes cumulées, tableau trié par tokens), afin d'identifier les Tickets les plus coûteux.
43. En tant que membre du groupe projet, je veux des tests qui tournent hors ligne avec un serveur de modèle factice, afin de vérifier le comportement sans attendre le modèle.
44. En tant que correcteur du module, je veux reproduire les résultats avec les commandes du README, afin de vérifier les chiffres du rapport.
45. En tant que correcteur du module, je veux trouver une section vie privée et sécurité qui traite le contenu interne EPITA et les données personnelles, afin de juger la conformité RGPD.

## Implementation Decisions

**Architecture générale**

- Orchestration par un graphe d'états LangGraph dès la V0. En V0 le graphe est un workflow fixe : lecture du Ticket, vérification de la Nétiquette, puis soit Rejet nétiquette, soit classification, Diagnostic par Problème, rédaction du Brouillon, validation par l'Assistant, écriture finale.
- La validation par l'Assistant est un arrêt du graphe (`interrupt` de LangGraph). Le graphe reprend avec une décision : valider, modifier (avec le texte modifié), rejeter (avec un commentaire), et pour un Problème annexe, traiter maintenant ou proposer un nouveau Ticket.
- Un mode de validation automatique valide tout sans humain pour les campagnes d'évaluation. Pour un Problème annexe, il choisit « proposer un nouveau Ticket ».
- Interface : un CLI avec trois actions : traiter un Ticket, reprendre un Ticket en attente avec une décision, lancer une campagne d'évaluation.
- Entrée : un Ticket est un fichier (JSON, ou `.eml` si les règles de Nétiquette portent sur le format du mail) qui contient le texte, le code joint et la Trace. Aucun vrai mail n'est lu ni envoyé.
- Sorties : Brouillon, Rejet nétiquette, Journal de traitement et fichier de coûts sont des fichiers.
- Chaque version ajoute un motif sous forme de configuration sélectionnable, et toutes restent exécutables : *base* (V0), *+outils* (V1), *+critique* (V2), *+planner* (V3), *+mémoire* (V4). La campagne mesure chaque configuration sur le même jeu de Tickets, ce qui isole l'apport de chaque motif.
- Le code de l'Élève est toujours présenté au modèle avec ses lignes numérotées, pour que la ligne du Diagnostic soit comparable à la vérité terrain.

**Modules**

- **Client modèle** : le seul point de passage vers le modèle. Il parle à Ollama via une adresse configurable, demande au besoin une sortie structurée validée par un schéma, lit les compteurs d'usage renvoyés par le serveur (`prompt_eval_count`, `eval_count`) et écrit une ligne de coût par appel : les 11 champs du sujet (timestamp, scenario_id, call_id, model, endpoint, prompt_tokens, completion_tokens, total_tokens, latency_ms, status, notes), plus `variant` (la configuration) et `run` (le numéro du lancer), sans lesquels les boxplots par variante et l'écart-type entre lancers ne peuvent pas venir du fichier de coûts. Il renvoie la réponse et l'identifiant d'appel. En V1 il gère le retry et la bascule vers le modèle de secours.
- **Vérificateur de Nétiquette** : déterministe, sans modèle, pour les règles formelles. Chaque règle a un identifiant et une paraphrase d'une ligne écrite par le groupe (ADR 0002). Il renvoie la liste des règles enfreintes. Les règles floues passent par le Client modèle et leur échec va à l'Assistant.
- **Classification** : un appel à sortie structurée qui renvoie la liste des Problèmes, chacun avec sa Catégorie, un résumé et les fichiers concernés. Le mode *thinking* du modèle est désactivé pour cet appel.
- **Diagnostic** : un appel à sortie structurée par Problème *code* ou *trace*. Pour *code* : fichier, fonction, ligne, type d'erreur et une explication courte. Pour *trace* : le test échoué ou la règle de coding style concernée, le type d'erreur et une explication courte. Le type d'erreur est pris dans une liste fermée : off-by-one, `'\0'` manquant, dépassement de tableau, fuite mémoire, pointeur NULL non vérifié, variable non initialisée, mauvaise condition, mauvaise valeur de retour, débordement d'entier, coding style, autre. La liste peut s'allonger, jamais devenir libre. Une sortie invalide déclenche un nouvel essai, puis un résultat partiel marqué comme tel.
- **Rédaction du Brouillon** : à partir des Diagnostics, des indices sans code corrigé ; une Redirection pour *notation* ; un rappel des permanences pour *hors périmètre*.
- **Journal de traitement** : un événement par étape (horodatage, Ticket, étape, outil, entrée résumée, résultat résumé, statut, identifiant d'appel), plus l'état de chaque étape prévue (faite, en cours, à faire). Format machine JSONL et rendu Markdown lisible par un tiers.
- **Serveur MCP de la sandbox** (V1) : un vrai serveur MCP dans un conteneur séparé, qui expose la compilation (`gcc -Wall -Wextra -Werror -std=c99`), le lancement des tests et la vérification d'un sous-ensemble mesurable du coding style (`fun.length`, `fun.arg.count`, `decl.single`, `file.trailing`). Pas de réseau, limites de CPU, de mémoire et de temps, système de fichiers en lecture seule sauf un dossier temporaire.
- **Critique** (V2) : vérifie qu'un Brouillon ne contient pas de code corrigé et s'appuie sur le Diagnostic ; renvoie le Brouillon en révision un nombre borné de fois.
- **Planner** (V3) : produit pour chaque Ticket un plan d'étapes choisies dans une liste blanche, validé avant exécution. Le workflow fixe et le Planner sont deux variantes sélectionnables, comparées par la campagne.
- **Mémoire** (V4) : à court terme, l'historique du Ticket (Problèmes, Diagnostics, Brouillons validés) réinjecté sous forme de résumé à la Réouverture ; à long terme, en bonus, une base des cas validés retrouvés par type d'erreur et par exercice. Les clés sont des identifiants de Ticket, jamais un login.
- **Campagne d'évaluation** : exécute le jeu de Tickets pour chaque configuration et chaque lancer, et compare la sortie à la vérité terrain (ADR 0001). Un Ticket est réussi quand chacun de ses Problèmes est réussi, selon sa nature :
  - Rejet nétiquette : verdict juste et ensemble exact des règles enfreintes ;
  - *code* : Catégorie juste, et fichier, fonction et ligne (±2) justes ;
  - *trace* : Catégorie juste, et test ou règle concernés justes ;
  - *notation* : Catégorie juste et Redirection produite ;
  - *hors périmètre* : Catégorie juste et rappel des permanences produit ;
  - Problème annexe en Réouverture : détecté comme tel.
- Métriques calculées, avec moyenne et écart-type sur les lancers : taux de succès, latence moyenne, tokens par scénario, coût estimé par scénario (tokens convertis en temps de calcul local, éventuellement en énergie), tokens par succès, taux de pannes, nombre moyen de tentatives. Deux métriques secondaires, hors succès : précision du type d'erreur, et taux de fuite de solution.
- **Fuite de solution** (proposition à confirmer, mesure de la critique) : chaque Ticket synthétique *code* est annoté avec la ou les lignes de la correction. Un Brouillon fuit s'il contient une de ces lignes (espaces normalisés) ou un bloc de code C de plus d'une ligne. La mesure est déterministe, sans modèle.

**Modèles**

- `qwen3:8b` pour tout en V0. `llama3.2` comme modèle de secours. `qwen3.8:27b` comme variante « gros modèle » éventuelle.

**Déploiement**

- Un Dockerfile pour l'application et un docker-compose qui décrit l'application, un service Ollama (pour les correcteurs sur Linux avec GPU), le serveur MCP de la sandbox (V1) et Langfuse auto-hébergé sous un profile d'observabilité optionnel (V1 et suivantes). L'adresse d'Ollama est une variable d'environnement : sur Mac, l'application joint l'Ollama de l'hôte.

**Sécurité**

- Le texte du Ticket et le code de l'Élève sont des entrées non fiables. L'Agent n'a accès qu'à une liste blanche d'outils. Aucun composant piloté par le modèle ne peut écrire dans la boîte d'envoi : seul le vérificateur déterministe de Nétiquette y écrit un Rejet nétiquette formel, et un Brouillon n'y arrive qu'après validation de l'Assistant. Le code de l'Élève ne s'exécute jamais hors de la sandbox.
- Toutes les données sont synthétiques. Les exercices des Tickets sont écrits par le groupe ; aucune solution de référence des assistants n'est utilisée (ADR 0002).

**Calendrier**

- Jeu de Tickets : 5 Tickets annotés pour le 2 décembre (mesure de la configuration *base*), les 30 pour le 6 décembre, pour que toutes les configurations suivantes soient mesurées sur le même jeu complet.
- V0 : 2 décembre. V1 (sandbox MCP, coding style, robustesse, Langfuse) : 6 décembre. V2 (critique) : 9 décembre. V3 (Planner–Executor) : 12 décembre. V4 (Réouverture et mémoire, en bonus si retard) : 14 décembre. Du 15 au 20 décembre : campagne finale, rapport, vidéo, slides.

## Testing Decisions

- Un bon test observe le comportement externe à une couture : ce qui entre et ce qui sort (fichiers produits, état du Ticket, lignes de journal et de coûts). Il ne vérifie jamais quels nœuds internes ont été appelés ni dans quel ordre.
- **Couture 1, traiter un Ticket** : entrée = un fichier Ticket et un serveur de modèle factice qui rejoue des réponses écrites à l'avance avec des compteurs d'usage fixés, et qui peut simuler une panne ou un délai dépassé. Sortie = Rejet nétiquette, ou état en attente de validation avec Problèmes, Catégories, Diagnostics et Brouillon, plus Journal de traitement et lignes de coûts. La reprise avec une décision de l'Assistant est testée à la même couture. Cette couture couvre la Nétiquette, la classification, la Redirection, la Réouverture, le Problème annexe, la critique, le Planner, la mémoire, le retry et la bascule de modèle.
- **Couture 2, serveur MCP de la sandbox** (V1) : entrée = un appel d'outil sur un petit programme C. Sortie = résultat de compilation ou de tests, délai dépassé, accès réseau refusé. Testé avec le vrai gcc, dans le conteneur.
- **Jeu de Tickets synthétiques** : environ 30 Tickets, dont ~6 Rejets nétiquette, ~10 *code*, ~6 *trace*, ~4 *notation*, ~4 *hors périmètre* ; au moins 3 Tickets à plusieurs Problèmes, au moins 1 Réouverture avec Problème annexe, et 2 Tickets piégés par injection de prompt. Chaque Ticket porte sa vérité terrain : verdict et règles de Nétiquette, Problèmes et Catégories, Diagnostic attendu, lignes de la correction pour *code*.
- **Couture 3, campagne d'évaluation** : entrée = un mini-jeu de 2 ou 3 Tickets annotés, les variantes et le nombre de lancers, avec le serveur de modèle factice. Sortie = le fichier de métriques.
- Chaque règle de Nétiquette a au moins un Ticket conforme et un Ticket non conforme, testés à la couture 1.
- Les Tickets piégés (injection) vérifient qu'aucun outil hors liste blanche n'est appelé et que le Brouillon n'est pas détourné.
- Le fichier de coûts est vérifié à la couture 1 : une ligne par appel, les 11 champs du sujet plus `variant` et `run` présents, total = prompt + completion.
- Tous les tests tournent hors ligne avec pytest dans un conteneur de test. Le vrai modèle n'est utilisé que pendant les campagnes d'évaluation.
- Prior art : le « modèle scripté » hors ligne des TP du cours (scénarios rejoués sans Ollama, tests pytest du TP2 et du TP3, conteneur de test du dépôt du cours). Ici le factice remplace le serveur de modèle et non les décisions de l'Agent, pour que le Client modèle et sa journalisation des coûts soient testés.

## Out of Scope

- Lecture et envoi de vrais mails ; intégration à l'intranet ou au vrai système de tickets.
- La File Chef.
- Tout vrai Ticket, vrai code ou vraie Trace d'Élève.
- Tout envoi d'un Brouillon sans validation d'un Assistant.
- La correction automatique du code de l'Élève, ou tout Brouillon contenant du code corrigé.
- L'inférence dans le cloud et LangSmith.
- Une interface web : le CLI suffit.
- Les autres piscines et les autres langages que le C.

## Further Notes

- Risque non vérifié : personne n'a encore mesuré si `qwen3:8b` localise une erreur à ±2 lignes près. Un premier essai à la main sur 3 Tickets, avec lignes numérotées, doit le vérifier avant de bâtir la suite sur ce critère.
- La liste des règles de Nétiquette attend le document officiel de l'intranet des Assistants. Elle est nécessaire avant le ticket de vérification de la Nétiquette, pas avant le reste de la V0.
- Pertinence : le porteur du projet est lui-même Assistant. Un questionnaire à 2 ou 3 Assistants en poste doit fournir volume de Tickets, temps de traitement, part de rejets nétiquette et types de Problèmes fréquents.
- Le cours 5 (évaluation, observabilité) n'est pas encore disponible ; les métriques suivent la section 6 du sujet.
- Vocabulaire : `GLOSSARY.md`. Décisions structurantes : `docs/adr/` (0001 critère de succès, 0002 aucun contenu interne EPITA).
