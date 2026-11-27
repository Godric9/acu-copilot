# 03: Docker : le système tourne avec une seule commande

**What to build:** Le système s'installe et se lance de façon identique sur toute machine. `docker compose up` traite un Ticket d'exemple. Sur Mac, le conteneur de l'application joint l'Ollama de la machine hôte via une adresse configurable ; pour les correcteurs sur Linux, le compose décrit aussi un service Ollama. Les tests tournent dans un conteneur de test.

**Blocked by:** 02

**Status:** ready-for-human

- [ ] Un Dockerfile et un docker-compose construisent et lancent l'application
- [ ] L'adresse d'Ollama est une variable d'environnement ; sur Mac, l'application utilise l'Ollama de l'hôte
- [ ] Le compose contient un service Ollama utilisable sur Linux
- [ ] Un conteneur de test lance la suite pytest hors ligne et elle passe
- [ ] Le README donne les commandes de build, de lancement et de test pour Mac et pour Linux
