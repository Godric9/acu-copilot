"""
Formal Netiquette rules for the Trace queue: deterministic checks, no model.

Each rule has an id and a one-line paraphrase written by the group (ADR 0002):
no sentence of the official text is copied. Only obligations are checked; a
recommendation never rejects a Ticket. Checks read the subject, the headers and
the body, never the attached code or the trace.
"""

import re
import textwrap
from dataclasses import dataclass
from email.utils import parseaddr

from acu.schemas import Ticket

RULES = {
    "N01": "L'objet est formé de deux tags collés, d'une espace, puis d'un résumé.",
    "N02": "L'objet, tags compris, tient en 80 caractères au plus.",
    "N03": "Aucune ligne du message ne dépasse 80 colonnes.",
    "N04": "Aucune ligne ne finit par une espace, sauf le séparateur de signature.",
    "N05": "Le message finit par une signature, après une ligne vide puis une ligne « -- ».",
    "N06": "Le séparateur de signature n'apparaît qu'une seule fois.",
    "N07": "La signature tient en 4 lignes de 72 colonnes et ne commence pas par une ligne vide.",
    "N08": "Chaque ligne citée commence par un chevron par niveau, suivi d'une espace.",
    "N09": "Une citation est séparée du texte autour par une ligne vide.",
    "N10": "On répond sous la citation : le message ne se termine pas par un bloc cité.",
    "N11": "Le message part en texte brut, sans partie HTML.",
    "N12": "L'expéditeur est identifiable : login, prénom et nom, ou adresse de l'école.",
}

# Rules that need judgement: the model checks them, and a failure goes to the Assistant, never to a Rejet.
FUZZY_RULES = {
    "F01": "Le résumé de l'objet est un groupe nominal court (pas une phrase, pas une suite de mots-clés) qui ne répète pas les tags.",
    "F02": "Le message s'ouvre sur une formule d'appel et se ferme sur un remerciement ou une formule de politesse, avant la signature.",
    "F03": "Le corps est découpé en paragraphes qui suivent la logique du propos.",
    "F04": "Le ton reste courtois, sans langage déplacé ; quelques fautes d'écriture sont tolérées.",
    "F05": "Les citations se limitent à ce qui sert la réponse et ne reprennent ni salutations ni signature.",
}

SIGNATURE_SEPARATOR = "-- "
# The tag pattern is a technical format, not prose: it cannot be paraphrased.
SUBJECT = re.compile(r"(?:\[[A-Z0-9+_/-]{1,10}\]){2} \S")
REPLY_PREFIX = re.compile(r"(?i:re:)\s*")
QUOTE_LINE = re.compile(r">+( |$)")
LOGIN = re.compile(r"[a-z][a-z0-9-]*\.[a-z][a-z0-9-]*")
PLAIN_TEXT_MAILS = {"text/plain", "multipart/mixed", "multipart/signed"}


@dataclass(frozen=True)
class Violation:
    """One broken rule, with the reason the student will read."""

    rule: str
    reason: str


def _lines(numbers: list[int]) -> str:
    """Name at most three line numbers, so a long list stays readable."""
    shown = ", ".join(str(n) for n in numbers[:3])
    more = f" et {len(numbers) - 3} autres" if len(numbers) > 3 else ""
    return f"ligne{'s' if len(numbers) > 1 else ''} {shown}{more}"


def split_subject(subject: str) -> tuple[str, str]:
    """Split a subject into its tags and its summary, "Re:" left out: ("[A][B]", "Résumé")."""
    reply = REPLY_PREFIX.match(subject)
    if reply:
        subject = subject[reply.end() :]
    tags = re.match(r"(?:\[[^\]]*\])*", subject).group()
    return tags, subject[len(tags) :].strip()


def _check_subject(subject: str) -> list[Violation]:
    # A reply keeps the subject and adds "Re:": the prefix is the mail client's, not the student's.
    reply = REPLY_PREFIX.match(subject)
    if reply:
        subject = subject[reply.end() :]
    found = []
    if not SUBJECT.match(subject):
        found.append(Violation("N01", f"l'objet « {subject} » ne commence pas par deux tags puis un résumé"))
    if len(subject) > 80:
        found.append(Violation("N02", f"l'objet fait {len(subject)} caractères"))
    return found


def _check_lines(lines: list[str]) -> list[Violation]:
    found = []
    too_long = [i for i, line in enumerate(lines, 1) if len(line) > 80]
    if too_long:
        found.append(Violation("N03", f"{_lines(too_long)} au-delà de 80 colonnes"))
    trailing = [i for i, line in enumerate(lines, 1) if line != SIGNATURE_SEPARATOR and line != line.rstrip(" \t")]
    if trailing:
        found.append(Violation("N04", f"espace en fin de {_lines(trailing)}"))
    return found


def _check_signature(lines: list[str]) -> list[Violation]:
    separators = [i for i, line in enumerate(lines) if line == SIGNATURE_SEPARATOR]
    if not separators:
        return [Violation("N05", "aucune ligne « -- » ne sépare la signature")]
    found = []
    if len(separators) > 1:
        found.append(Violation("N06", f"le séparateur apparaît {len(separators)} fois"))
    last = separators[-1]
    signature = lines[last + 1 :]
    if last == 0 or lines[last - 1] != "":
        found.append(Violation("N05", "il manque une ligne vide avant le séparateur de signature"))
    elif not signature:
        found.append(Violation("N05", "la signature est vide"))
    if len(signature) > 4 or any(len(line) > 72 for line in signature) or (signature and signature[0] == ""):
        found.append(Violation("N07", f"la signature fait {len(signature)} lignes ou dépasse 72 colonnes"))
    return found


def _check_quotes(lines: list[str]) -> list[Violation]:
    """Quote rules apply to the text above the signature, where the student answers."""
    found = []
    if SIGNATURE_SEPARATOR in lines:
        last = len(lines) - lines[::-1].index(SIGNATURE_SEPARATOR) - 1
        if any(line.startswith(">") for line in lines[last:]):
            found.append(Violation("N10", "la citation est sous la signature, la réponse est au-dessus"))
        lines = lines[:last]
    quoted = [i for i, line in enumerate(lines) if line.startswith(">")]
    if not quoted:
        return found
    badly_marked = [i + 1 for i in quoted if not QUOTE_LINE.match(lines[i])]
    if badly_marked:
        found.append(Violation("N08", f"chevron sans espace après, {_lines(badly_marked)}"))

    # A block starts where the line above is not quoted. The line above may be the
    # attribution line ("... a écrit :"), which stays attached to its quote.
    unseparated = []
    for i in quoted:
        before = lines[i - 1] if i > 0 else ""
        after = lines[i + 1] if i + 1 < len(lines) else ""
        if not before.startswith(">") and before != "" and not before.rstrip().endswith(":"):
            unseparated.append(i + 1)
        if not after.startswith(">") and after != "":
            unseparated.append(i + 1)
    if unseparated:
        found.append(Violation("N09", f"citation collée au texte, {_lines(unseparated)}"))

    answered = any(line.strip() and not line.startswith(">") for line in lines[quoted[-1] + 1 :])
    if not answered and not any(v.rule == "N10" for v in found):
        found.append(Violation("N10", "le message se termine par la citation, la réponse est au-dessus"))
    return found


def _check_mail(ticket: Ticket) -> list[Violation]:
    found = []
    first_leaf = next((t for t in ticket.mime_types if not t.startswith("multipart/")), "")
    if ticket.mime_types[0] not in PLAIN_TEXT_MAILS or first_leaf != "text/plain" or "text/html" in ticket.mime_types:
        found.append(Violation("N11", f"le mail est en {ticket.mime_types[0]}, pas en texte brut"))
    # shortcut: a PGP signature is accepted without checking it is valid, upgrade if signed Tickets appear
    name, address = parseaddr(ticket.sender)
    local, _, domain = address.partition("@")
    identified = (
        domain == "epita.fr"
        or domain.endswith(".epita.fr")
        or len(name.split()) >= 2
        or LOGIN.fullmatch(name) is not None
        or LOGIN.fullmatch(local) is not None
    )
    if not identified:
        found.append(Violation("N12", f"l'expéditeur « {ticket.sender} » ne donne ni login, ni nom, ni adresse de l'école"))
    return found


def check(ticket: Ticket) -> list[Violation]:
    """
    Check every formal rule on a Ticket.

    Returns:
        list[Violation]: The broken rules, sorted by id; empty when the Ticket is compliant.
    """
    lines = ticket.body.rstrip("\n").split("\n")
    found = (
        _check_subject(ticket.subject)
        + _check_lines(lines)
        + _check_signature(lines)
        + _check_quotes(lines)
        + _check_mail(ticket)
    )
    return sorted(found, key=lambda v: v.rule)


def review_facts(body: str) -> dict[str, str]:
    """
    Return what the fuzzy rules look at, so the model judges the words instead of searching for them.

    The signature is left out. Quoted lines are apart from the student's own text.
    """
    text = body.split(f"\n{SIGNATURE_SEPARATOR}\n")[0]
    lines = [line for line in text.splitlines() if line.strip()]
    own = [line for line in lines if not QUOTE_LINE.match(line)]
    return {
        "first_line": own[0] if own else "",
        "last_line": own[-1] if own else "",
        "paragraphs": str(len(re.findall(r"(?:^|\n\s*\n)\s*\S", text))),
        "quoted_text": "\n".join(line for line in lines if QUOTE_LINE.match(line)),
    }


def rejection_message(violations: list[Violation]) -> str:
    """
    Write the Rejet nétiquette sent to the student: each broken rule, then the reason.

    The message follows the Netiquette itself: greeting, lines under 72 columns, signature.
    """
    items = []
    for v in violations:
        items.append(textwrap.fill(f"- {v.rule} : {RULES[v.rule]}", width=72, subsequent_indent="  "))
        items.append(textwrap.fill(f"Ici : {v.reason}.", width=72, initial_indent="  ", subsequent_indent="  "))
    return "\n".join(
        [
            "Bonjour,",
            "",
            "Ton ticket ne respecte pas la nétiquette : il n'a pas été traité.",
            "Corrige les points suivants, puis renvoie-le.",
            "",
            *items,
            "",
            "Bon courage.",
            "",
            SIGNATURE_SEPARATOR,
            "ACU Copilot",
        ]
    )
