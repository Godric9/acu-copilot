# 01: Essai à la main : qwen3:8b localise-t-il un bug ?

**What to build:** Avant de bâtir le critère de succès (ADR 0001) sur la localisation à ±2 lignes, vérifier à la main que `qwen3:8b` en est capable. Trois Tickets écrits à la main (code C avec un bug injecté connu, lignes numérotées, Trace associée) sont soumis au modèle avec une demande de Diagnostic en sortie structurée. Ce ticket est un essai jetable : il produit une note, pas du code du projet.

**Blocked by:** None (can start immediately)

**Status:** ready-for-human

- [ ] Trois Tickets d'essai écrits par le groupe, chacun avec son bug injecté et sa ligne attendue
- [ ] Chaque Ticket soumis au moins 3 fois, avec le mode *thinking* activé puis désactivé
- [ ] Une note courte dans le dépôt donne, pour chaque essai, la ligne trouvée, l'écart à la ligne attendue, la latence et les tokens
- [ ] La note conclut : critère à ±2 lignes tenable, à élargir, ou à remplacer (dans ce cas, revoir l'ADR 0001)
