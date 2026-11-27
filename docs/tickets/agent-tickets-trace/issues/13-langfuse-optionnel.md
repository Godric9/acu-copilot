# 13: Langfuse en option

**What to build:** Langfuse auto-hébergé démarre seulement avec le profile d'observabilité du docker-compose. Une exécution de l'Agent y est visible. Le Journal de traitement et le fichier de coûts restent la source de vérité.

**Blocked by:** 03

**Status:** ready-for-human

- [ ] `docker compose up` sans profile ne démarre pas Langfuse
- [ ] `docker compose --profile observability up` démarre Langfuse et une exécution y apparaît avec ses étapes
- [ ] Sans Langfuse, l'Agent fonctionne normalement
- [ ] Les compteurs de tokens de Langfuse et du fichier de coûts sont comparés sur une exécution, et l'écart est noté
