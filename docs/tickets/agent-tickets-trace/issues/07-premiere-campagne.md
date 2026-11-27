# 07: 5 Tickets annotés et première campagne d'évaluation

**What to build:** Le groupe écrit 5 Tickets synthétiques annotés avec leur vérité terrain. La campagne d'évaluation exécute le jeu pour une configuration et un nombre de lancers, en validation automatique, compare chaque sortie à la vérité terrain selon les règles de succès de la spec, et écrit un fichier de métriques. Le premier lancement réel sur la configuration *base* donne les chiffres de référence.

**Blocked by:** 05, 06

**Status:** ready-for-human

- [ ] 5 Tickets synthétiques couvrent au moins *code*, *trace* et *notation*, chacun annoté (Problèmes, Catégories, Diagnostic attendu, lignes de la correction pour *code*)
- [ ] Les exercices sont écrits par le groupe, sans contenu interne EPITA (ADR 0002)
- [ ] La campagne calcule, avec moyenne et écart-type : taux de succès, latence moyenne, tokens par scénario, coût estimé par scénario, tokens par succès, taux de pannes, nombre moyen de tentatives
- [ ] Un test à la couture 3, sur 2 ou 3 Tickets avec le serveur de modèle factice, vérifie le fichier de métriques
- [ ] Une campagne réelle *base* × 3 lancers est exécutée et ses chiffres sont conservés dans le dépôt
- [ ] Le verdict de Nétiquette est compté dans le succès dès que le ticket 04 est livré
