# 04: Nétiquette formelle et Rejet nétiquette

**What to build:** Un vérificateur déterministe, sans modèle, contrôle les règles formelles de la Nétiquette. Un Ticket non conforme produit un Rejet nétiquette qui cite chaque règle enfreinte et la raison, et le traitement s'arrête sans aucun appel au modèle. Un Ticket conforme continue son parcours. Les règles sont référencées par un identifiant et une paraphrase d'une ligne écrite par le groupe (ADR 0002). Dépendance externe : la liste des règles tirée de la Nétiquette officielle de l'intranet des Assistants.

**Blocked by:** 02 ; la liste officielle des règles de Nétiquette

**Status:** ready-for-human

- [ ] Chaque règle formelle a un identifiant et une paraphrase écrite par le groupe ; aucun texte officiel n'est copié
- [ ] Un Ticket non conforme produit un Rejet nétiquette qui liste les règles enfreintes, et le fichier de coûts ne reçoit aucune ligne pour ce Ticket
- [ ] Le Journal de traitement montre l'arrêt après la vérification
- [ ] Pour chaque règle, un Ticket conforme et un Ticket non conforme sont testés à la couture 1
- [ ] Les règles floues, si elles existent, passent par le modèle et leur échec va à l'Assistant au lieu de produire un rejet
