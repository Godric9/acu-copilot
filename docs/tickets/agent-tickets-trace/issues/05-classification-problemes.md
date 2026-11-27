# 05: Classification en Problèmes, Redirection et hors périmètre

**What to build:** Un appel au modèle en sortie structurée découpe le Ticket en Problèmes et donne une Catégorie à chacun. Un Problème *code* ou *trace* reçoit un Diagnostic, un Problème *notation* donne une Redirection vers le Responsable d'atelier, et une demande *hors périmètre* donne un rappel de la règle des permanences. Le Brouillon regroupe les réponses de tous les Problèmes.

**Blocked by:** 02

**Status:** ready-for-human

- [ ] Un Ticket à plusieurs Problèmes est découpé en Problèmes avec leur Catégorie parmi *code*, *trace*, *notation*, *hors périmètre*
- [ ] Le mode *thinking* est désactivé pour l'appel de classification
- [ ] Un Problème *notation* produit une Redirection et aucun Diagnostic
- [ ] Un Problème *hors périmètre* produit un rappel des permanences
- [ ] Un Problème *trace* reçoit un Diagnostic qui nomme le test échoué
- [ ] Des tests à la couture 1 couvrent chaque Catégorie et un Ticket à plusieurs Problèmes
