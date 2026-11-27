# 09: Robustesse : retry, modèle de secours, résultat partiel

**What to build:** Quand le modèle principal échoue (erreur, délai dépassé, sortie invalide), le Client modèle réessaie, puis bascule vers `llama3.2`. Si tout échoue, le Ticket reçoit un résultat partiel clairement marqué au lieu de rien. Le Journal de traitement et le fichier de coûts enregistrent chaque tentative.

**Blocked by:** 02

**Status:** ready-for-human

- [ ] Une sortie invalide ou une erreur déclenche un nouvel essai, dans une limite fixée
- [ ] Après les essais, le Client modèle bascule vers le modèle de secours, et la ligne de coûts porte le bon modèle
- [ ] Si tout échoue, le résultat est marqué partiel et l'Assistant voit où reprendre
- [ ] Le Journal compte les tentatives, ce qui alimente la métrique « nombre moyen de tentatives »
- [ ] Le serveur de modèle factice simule une panne, un délai dépassé et une sortie invalide, testés à la couture 1
