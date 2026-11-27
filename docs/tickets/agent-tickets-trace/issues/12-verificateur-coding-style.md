# 12: Vérificateur de coding style

**What to build:** Le serveur MCP expose un outil déterministe qui vérifie 4 règles mesurables du coding style : `fun.length`, `fun.arg.count`, `decl.single`, `file.trailing`. Un Problème *trace* lié au coding style cite l'identifiant de la règle dans le Brouillon.

**Blocked by:** 10

**Status:** ready-for-human

- [ ] L'outil renvoie, pour un fichier C, les violations des 4 règles avec la ligne concernée
- [ ] Les règles sont référencées par leur identifiant et une paraphrase écrite par le groupe (ADR 0002)
- [ ] Chaque règle a un cas conforme et un cas non conforme testés à la couture 2
- [ ] Un Brouillon pour une erreur de coding style cite l'identifiant de la règle
