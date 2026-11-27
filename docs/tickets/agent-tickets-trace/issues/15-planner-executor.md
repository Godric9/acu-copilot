# 15: Planner–Executor

**What to build:** Dans la configuration *+planner*, le modèle produit pour chaque Ticket un plan d'étapes choisies dans une liste blanche. Le plan est validé avant exécution, puis exécuté étape par étape. Le Journal de traitement montre le plan et l'état de chaque étape. La campagne compare le planner au workflow fixe.

**Blocked by:** 06, 07

**Status:** ready-for-human

- [ ] La configuration *+planner* est sélectionnable, et le workflow fixe reste disponible
- [ ] Un plan qui contient une étape hors liste blanche est rejeté avant exécution
- [ ] Le Journal montre le plan, puis l'état de chaque étape (faite, en cours, à faire)
- [ ] La campagne compare workflow fixe et *+planner* × 3 lancers, avec moyenne et écart-type
