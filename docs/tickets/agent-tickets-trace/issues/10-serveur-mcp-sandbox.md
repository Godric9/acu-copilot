# 10: Serveur MCP de la sandbox

**What to build:** Un vrai serveur MCP, dans un conteneur séparé, expose la compilation du code de l'Élève avec les flags EPITA et le lancement de ses tests. Le conteneur n'a pas de réseau, a des limites de CPU, de mémoire et de temps, et un système de fichiers en lecture seule sauf un dossier temporaire.

**Blocked by:** 03

**Status:** ready-for-human

- [ ] Le serveur expose les outils de compilation et de tests, découvrables par un client MCP
- [ ] La compilation utilise `-Wall -Wextra -Werror -std=c99`
- [ ] Un programme qui boucle à l'infini est arrêté par la limite de temps
- [ ] Un programme qui tente un accès réseau échoue
- [ ] Ces cas sont testés à la couture 2 avec le vrai gcc, dans le conteneur
- [ ] Le service est décrit dans le docker-compose
