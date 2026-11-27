# 11: Configuration +outils : Diagnostic appuyé sur une vraie exécution

**What to build:** Dans la configuration *+outils*, l'Agent découvre les outils du serveur MCP et les appelle avant de produire le Diagnostic d'un Problème *code*. Le Diagnostic s'appuie sur la vraie sortie de compilation et de tests. Le Journal de traitement trace chaque appel d'outil.

**Blocked by:** 05, 10

**Status:** ready-for-human

- [ ] La configuration *+outils* est sélectionnable, et la configuration *base* reste inchangée
- [ ] Pour un Problème *code*, l'Agent compile et lance les tests via MCP avant le Diagnostic
- [ ] Le Journal montre chaque appel d'outil avec son entrée et son résultat résumés
- [ ] L'Agent ne peut appeler que les outils de la liste blanche
- [ ] Les 2 Tickets piégés n'obtiennent aucun appel hors liste blanche
- [ ] La campagne mesure *+outils* × 3 lancers sur le jeu complet
