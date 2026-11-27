# 16: Réouverture et Problème annexe

**What to build:** Un Élève rouvre un Ticket déjà répondu. L'Agent traite les Problèmes d'origine en repartant d'un résumé de l'historique du Ticket (Problèmes, Diagnostics, Brouillons validés). Un nouveau Problème sans lien avec ceux d'origine est signalé comme Problème annexe sur l'écran de validation ; l'Assistant choisit de le traiter maintenant dans le même Ticket ou de proposer à l'Élève un nouveau Ticket.

**Blocked by:** 06

**Status:** ready-for-human

- [ ] Une Réouverture reprend le Ticket avec un résumé de son historique, et non tout l'historique brut
- [ ] Les Problèmes d'origine sont traités et leur Brouillon est présenté à l'Assistant
- [ ] Un Problème annexe est signalé, et le choix « traiter maintenant » relance le traitement puis représente le Brouillon complet
- [ ] Le choix « proposer un nouveau Ticket » ajoute au Brouillon une invitation à ouvrir un nouveau Ticket
- [ ] En validation automatique, le choix par défaut est « proposer un nouveau Ticket »
- [ ] L'historique est indexé par identifiant de Ticket, jamais par login
