# 02: Premier parcours complet : un Ticket code traité de bout en bout

**What to build:** Le CLI traite un fichier Ticket qui contient un seul Problème de catégorie *code*. Un graphe LangGraph en workflow fixe lit le Ticket, demande un Diagnostic au modèle, rédige un Brouillon d'indices et écrit les sorties. Tous les appels passent par un Client modèle unique qui parle à Ollama, lit les compteurs d'usage du serveur et écrit une ligne dans le fichier de coûts. Le Journal de traitement enregistre chaque étape. Un serveur de modèle factice permet de tester ce parcours hors ligne à la couture 1.

**Blocked by:** None (can start immediately)

**Status:** ready-for-human

- [ ] La commande de traitement du CLI, lancée sur un Ticket d'exemple avec le vrai modèle, produit un Diagnostic (fichier, fonction, ligne, type d'erreur pris dans la liste fermée) et un Brouillon
- [ ] Le code de l'Élève est présenté au modèle avec ses lignes numérotées
- [ ] Chaque appel au modèle ajoute une ligne au fichier de coûts avec les 11 champs du sujet plus `variant` et `run`, et total = prompt + completion
- [ ] Le Journal de traitement (JSONL) contient un événement par étape, relié aux lignes de coûts par l'identifiant d'appel
- [ ] Le Brouillon ne contient pas de code corrigé
- [ ] Un test hors ligne à la couture 1, avec le serveur de modèle factice, vérifie le Diagnostic, le Brouillon, le Journal et les lignes de coûts
