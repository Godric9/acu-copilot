# 06: Validation par l'Assistant et Journal lisible

**What to build:** Le graphe s'arrête avant l'écriture finale du Brouillon. L'Assistant voit l'écran de validation (Problèmes, Diagnostics, Brouillon) et reprend le Ticket avec une décision : valider, modifier ou rejeter, avec un commentaire. Un mode de validation automatique sert aux campagnes. Le Journal de traitement a un rendu Markdown lisible par un tiers qui montre les étapes faites, en cours et à faire.

**Blocked by:** 02

**Status:** ready-for-human

- [ ] Après traitement, le Ticket est en attente de validation et aucun Brouillon final n'est écrit
- [ ] La commande de reprise du CLI accepte valider, modifier (avec le texte modifié) et rejeter (avec un commentaire), et le résultat final reflète la décision
- [ ] Le mode `--auto-approve` valide sans intervention humaine
- [ ] Le rendu Markdown du Journal liste les étapes avec leur état (faite, en cours, à faire), les outils appelés et leurs résultats résumés
- [ ] Les trois décisions sont testées à la couture 1
