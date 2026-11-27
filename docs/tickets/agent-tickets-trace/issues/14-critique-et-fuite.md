# 14: Critique et mesure de fuite de solution

**What to build:** Dans la configuration *+critique*, une critique vérifie que le Brouillon ne contient pas de code corrigé et s'appuie sur le Diagnostic, et renvoie le Brouillon en révision un nombre borné de fois. La campagne mesure le taux de fuite de solution de façon déterministe, à partir des lignes de la correction annotées dans chaque Ticket *code*.

**Blocked by:** 05, 08

**Status:** ready-for-human

- [ ] La configuration *+critique* est sélectionnable
- [ ] La boucle de révision s'arrête après un nombre maximal de tours
- [ ] Le Journal montre chaque verdict de la critique et chaque révision
- [ ] La campagne calcule le taux de fuite : un Brouillon fuit s'il contient une ligne de la correction (espaces normalisés) ou un bloc de code C de plus d'une ligne
- [ ] La campagne compare *+critique* et la configuration précédente sur le taux de fuite, le succès et les tokens
