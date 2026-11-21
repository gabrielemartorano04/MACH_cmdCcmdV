"""Triage NLP: clause-aware red flags, negations, symptom matching, language, and preferences."""

from __future__ import annotations


_CLAUSE_SPLIT = re.compile(
    r"[,;.!?\n]+|\b(?:ma|per[oò]|tuttavia|invece|bens[iì]|eppure|mentre|"
    r"solo|soltanto|but|however|though|although|yet|only|just|while)\b",
    re.IGNORECASE,
)


_COORD_SPLIT = re.compile(r"\b(?:e|ed|and)\b", re.IGNORECASE)


_NEGATION_RE = re.compile(
    r"\b(?:non|nessun[ao]?|senza|niente|nulla|no|mai|escludo|esclus[oa]|nego|"
    r"assenza\s+di|priv[oa]\s+di|not|never|without|neither|don'?t|do\s+not|"
    r"didn'?t|did\s+not|haven'?t|have\s+not|hasn'?t|denied|denies)\b",
    re.IGNORECASE,
)


_DOUBLE_NEG_RE = re.compile(
    r"\b(?:non\s+[eè]\s+vero\s+che|mai\s+successo\s+che|not\s+true\s+that)\b",
    re.IGNORECASE,
)


# Red flags whose phrasing intrinsically uses "non"/"senza"/"can't" to express loss of function.
_INTRINSIC_RED_FLAG_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\bnon\s+(?:riesco|riuscivo|posso)\s+(?:pi[uù]\s+)?a\s+"
        r"(?:muovere|reggere|sentire|camminare|stare\s+in\s+piedi\s+con)\b.*\bgamb\w*",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bnon\s+(?:mi\s+)?(?:muovo|sento)\s+(?:pi[uù]\s+)?(?:le\s+|la\s+)?gamb\w*",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:non\s+(?:mi\s+)?(?:reggono|rispondono)\s+(?:pi[uù]\s+)?(?:le\s+)?gamb\w*|"
        r"gamb[ae]\s+(?:che\s+)?non\s+(?:mi\s+)?(?:reggono|rispondono))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bnon\s+(?:riesco|riuscivo|posso)\s+(?:pi[uù]\s+)?a\s+(?:reggermi|stare)\s+in\s+piedi\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bgamb[ae]\b.{0,24}\bsenza\s+forza\b|\bsenza\s+forza\s+(?:alle|nelle)\s+gamb\w*",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:can'?t|cannot|unable\s+to)\s+(?:move|feel|walk\s+on)\b.*\blegs?\b|"
        r"\blegs?\s+(?:won'?t|cannot|can'?t)\s+move\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bnon\s+(?:riesco|posso)\s+(?:pi[uù]\s+)?a\s+respirare\b|\bnon\s+prendo\s+aria\b|"
        r"\b(?:can'?t|cannot)\s+breathe\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bnon\s+(?:riesco|posso)\s+(?:pi[uù]\s+)?a\s+parlare\b|"
        r"\bnon\s+(?:riesco\s+a\s+)?controll(?:o|are)\s+(?:la\s+)?(?:vescica|urina|sfinter\w*)\b",
        re.IGNORECASE,
    ),
)


# Positive red-flag expressions (checked with prefix negation inside their clause).
_POSITIVE_RED_FLAG_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Thoracic / chest pain, tightness, pressure, crushing sensation, radiating cardiac pain
    re.compile(
        r"\bdolor[ei]\s+(?:(?:\w+\s+){0,2})?(?:al|nel|sul|dietro\s+(?:lo|il))\s+(?:petto|torace|sterno)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bdolor[ei]\s+(?:toracic[oi]|retrosternal\w*|allo\s+sterno)\b", re.IGNORECASE),
    re.compile(r"\bmale\s+(?:(?:\w+\s+){0,2})?(?:al|nel|sul)\s+(?:petto|torace)\b", re.IGNORECASE),
    re.compile(r"\b(?:fa\s+male|duole)\s+(?:il\s+)?(?:petto|torace)\b", re.IGNORECASE),
    re.compile(r"\b(?:petto|torace)\s+(?:che\s+)?(?:fa\s+male|stringe|brucia|scoppia|opprime)\b", re.IGNORECASE),
    re.compile(r"\bfitt[ae]\s+(?:(?:\w+\s+){0,2})?(?:al|nel|sul)\s+(?:petto|torace)\b", re.IGNORECASE),
    re.compile(r"\b(?:mors[ae]|macigno)\s+(?:(?:\w+\s+){0,2})?(?:al|nel|sul)\s+(?:petto|torace)\b", re.IGNORECASE),
    re.compile(r"\boppression[ei]\s+(?:(?:\w+\s+){0,2})?(?:al|nel|sul|del)?\s*(?:petto|torac\w*)\b", re.IGNORECASE),
    re.compile(r"\bpeso\s+(?:(?:\w+\s+){0,2})?(?:sul|al|nel)\s+(?:petto|torace)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:mi\s+(?:si\s+[eè]\s+)?)?(?:stringe|stretto|sento\s+stringere)\s+(?:il\s+)?(?:petto|torace)\b|"
        r"\bsento\s+il\s+(?:petto|torace)\s+(?:stretto|oppresso|pesante)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bcostrizion[ei]\s+(?:(?:\w+\s+){0,2})?(?:al|nel|sul)?\s*(?:petto|torac\w*)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:dolore|fitte)\s+(?:che\s+)?(?:si\s+)?irradi\w*\s+(?:al\s+braccio\s+sinistro|alla\s+mandibola)\b|"
        r"\bdolore\s+(?:forte\s+|acuto\s+)?al\s+braccio\s+sinistro\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:crushing|severe|sharp|tight|heavy)?\s*chest\s+(?:pain|tightness|pressure|hurts?|crushing|squeezing)\b|"
        r"\bchest\s+(?:feels?\s+)?(?:tight|heavy|crushing|is\s+killing\s+me)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:pain|tightness|pressure|crushing)\s+in\s+(?:my|the)\s+chest\b|"
        r"\bpain\s+radiating\s+to\s+(?:my\s+|the\s+)?(?:left\s+arm|jaw)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:infart[oi]|attacco\s+di\s+cuore|heart\s+attack)\b", re.IGNORECASE),
    # Loss of strength / weakness / paralysis in legs, cauda equina, acute stroke/seizure
    re.compile(
        r"\b(?:perdita\s+di\s+forza|pers[oa]\s+(?:la\s+)?forza|perdo\s+(?:la\s+)?forza|"
        r"sto\s+perdendo\s+(?:la\s+)?forza|calo\s+di\s+forza|mancanza\s+di\s+forza|"
        r"debolezza|paralisi|cediment[oi]|perdita\s+di\s+sensibilit[aà])\s+"
        r"(?:improvvis[ao]\s+)?(?:alle|nelle|delle|di)?\s*gamb\w*",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bgamb[ae]\s+(?:debol\w*|paralizzat\w*|addormentat\w*|che\s+cedono|molli|bloccat\w*)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:loss\s+of\s+strength|lost\s+(?:the\s+|my\s+)?strength|losing\s+strength|"
        r"weakness|numbness|paralysis)\s+in\s+(?:the\s+|my\s+)?legs?\b",
        re.IGNORECASE,
    ),
    re.compile(r"\blegs?\s+(?:are\s+|feel\s+)?(?:weak|giving\s+out|paralyzed|numb)\b", re.IGNORECASE),
    re.compile(r"\bleg\s+(?:weakness|paralysis)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:perdita\s+di\s+controllo\s+(?:della\s+vescica|degli\s+sfinteri)|incontinenza\s+improvvisa|"
        r"loss\s+of\s+(?:bladder|bowel)\s+control)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:ictus|stroke|bocca\s+storta|face\s+drooping|slurred\s+speech|"
        r"met[aà]\s+(?:del\s+)?(?:viso|corpo)\s+paralizzat\w*|convulsion[ei]|seizures?)\b",
        re.IGNORECASE,
    ),
    # Syncope / loss of consciousness / severe bleeding
    re.compile(
        r"\b(?:sveniment[oi]|svengo|sono\s+svenut[oa]|sto\s+(?:per\s+|sentendomi\s+)svenire|"
        r"mi\s+sto\s+sentendo\s+svenire|perdita\s+di\s+(?:coscienza|sensi)|"
        r"ho\s+perso\s+(?:conoscenza|coscienza|i\s+sensi)|collass[oa]\w*|"
        r"fainted|fainting|passed\s+out|about\s+to\s+pass\s+out|blacked\s+out|"
        r"loss\s+of\s+consciousness|unconscious)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:emorragi\w*|sanguinamento\s+(?:abbondante|forte|grave|incontrollabil\w*)|"
        r"perdo\s+(?:molto|tant[oa])\s+sangue|perdita\s+di\s+sangue\s+(?:abbondante|forte|grave)|"
        r"(?:heavy|severe|uncontrollable)\s+bleeding|h(?:a)?emorrhag\w*)\b",
        re.IGNORECASE,
    ),
    # Dyspnea / breathing difficulty (checked with prefix negation inside its clause)
    re.compile(
        r"\b(?:faccio\s+fatica|fatica|difficolt[aà]|stento)\s+(?:a|di)\s+respirare\b|"
        r"\brespiro\s+(?:a\s+fatica|male)\b|"
        r"\bdifficolt[aà]\s+respiratori\w*\b|\bdispne\w*\b|"
        r"\b(?:mi\s+)?manca(?:no)?\s+(?:il\s+respiro|il\s+fiato|l[' ]aria)\b|"
        r"\bmancanza\s+di\s+(?:respiro|fiato|aria)\b|"
        r"\b(?:sto\s+)?soffoc\w*\b|\bsenso\s+di\s+soffocamento\b|"
        r"\baffanno\s+(?:grave|forte|improvviso)\b|"
        r"\bfiato\s+corto\b|\bsenza\s+(?:fiato|respiro|aria)\b|"
        r"\b(?:difficulty|trouble|hard|struggling)\s+(?:to\s+)?breath(?:e|ing)\b|"
        r"\b(?:struggling|gasping)\s+for\s+air\b|\b(?:choking|suffocating)\b|"
        r"\bshort(?:ness)?\s+of\s+breath\b|\bcan'?t\s+catch\s+(?:my\s+)?breath\b",
        re.IGNORECASE,
    ),
)


_RED_FLAG_HINT_RE = re.compile(
    r"\b(?:pett[oi]|torac\w*|stern\w*|chest|gamb[ae]|legs?|forza|strength|muover\w*|"
    r"paral\w*|respir\w*|breath\w*|soffoc\w*|sven\w*|faint\w*|collass\w*|sensi|"
    r"mors[ae]|oppress\w*|costrizion\w*|infart\w*|ictus|stroke|convulsion\w*|seizur\w*|"
    r"emorrag\w*|sanguin\w*|emergenz\w*|112|118)\b",
    re.IGNORECASE,
)


# Check SYM-FOLLOWUP before SYM-PALPITATIONS so routine cardiology checkups never map to palpitations.
_SYMPTOM_PATTERNS: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
    (
        "SYM-FOLLOWUP",
        (
            re.compile(r"\bcontrollo\s+(?:del\s+|al\s+)?cuore\b", re.IGNORECASE),
            re.compile(r"\bcontrollo\s+cardiolog\w*\b", re.IGNORECASE),
            re.compile(r"\bvisita\s+cardiolog\w*\s+(?:di\s+)?controllo\b", re.IGNORECASE),
            re.compile(r"\bvisita\s+di\s+controllo\b.*\b(?:cuor\w*|cardio\w*)\b", re.IGNORECASE),
            re.compile(r"\bcontrollo\s+(?:annuale|periodico|di\s+routine)\b.*\b(?:cuor\w*|cardio\w*)\b", re.IGNORECASE),
            re.compile(r"\b(?:follow[- ]?up|check[- ]?up)\s+(?:del\s+)?(?:cuor\w*|cardio\w*)\b", re.IGNORECASE),
            re.compile(r"\broutine\s+(?:heart|cardiac|cardiology)\s+check(?:-?up)?\b", re.IGNORECASE),
            re.compile(r"\b(?:annual|routine|periodic)\s+(?:heart|cardiac|cardiology)\b", re.IGNORECASE),
            re.compile(r"\b(?:heart|cardiology)\s+(?:follow[- ]?up|check[- ]?up)\b", re.IGNORECASE),
        ),
    ),
    (
        "SYM-PALPITATIONS",
        (
            re.compile(r"\bpalpitazion\w*\b|\bpalpitation\w*\b", re.IGNORECASE),
            re.compile(r"\btachicardi\w*\b|\btachycardi\w*\b", re.IGNORECASE),
            re.compile(r"\bcuore\s+(?:che\s+|mi\s+)?(?:batte|va\s+a\s+mille|a\s+mille|in\s+gola|impazzito)\b", re.IGNORECASE),
            re.compile(r"\bcuore\b.{0,20}\bbattere\s+(?:forte|veloce|all'impazzata)\b", re.IGNORECASE),
            re.compile(r"\bbattit[oi]\s+(?:accelerat\w*|veloc\w*|fort\w*|irregolar\w*|impazzit\w*)\b", re.IGNORECASE),
            re.compile(r"\bbatticuore\b|\bcardiopalmo\b|\baritmi\w*\b|\bextrasistol\w*\b", re.IGNORECASE),
            re.compile(
                r"\b(?:heart\s+(?:racing|pounding|beats?\s+fast|skips?\s+a\s+beat)|"
                r"racing\s+heart|pounding\s+heart|(?:fast|rapid|irregular)\s+heartbeat)\b",
                re.IGNORECASE,
            ),
        ),
    ),
    (
        "SYM-BACK",
        (
            re.compile(r"\bmal[ei]?\s+(?:di|alla|a)\s+sch[ei]+na\b", re.IGNORECASE),
            re.compile(r"\b(?:fa\s+(?:un\s+)?male(?:\s+\w+)?|duole)\s+(?:la\s+)?sch[ei]+na\b", re.IGNORECASE),
            re.compile(r"\bdolor[ei]\s+(?:forte\s+|acut[oi]\s+)?(?:alla|di|a)?\s*sch[ei]+na\b", re.IGNORECASE),
            re.compile(r"\bsch[ei]+na\s+(?:bloccata|dolorant\w*|a\s+pezzi|distrutta|infiammata|rigida|fa\s+male)\b", re.IGNORECASE),
            re.compile(r"\bdolor[ei]\s+lombar\w*\b|\blombalgi\w*\b|\blombosciatalg\w*\b", re.IGNORECASE),
            re.compile(r"\bcolpo\s+della\s+strega\b|\bmal\s+di\s+reni\b|\bsciatic\w*\b|\bernia\s+lombare\b", re.IGNORECASE),
            re.compile(r"\b(?:back\s*pain|backache|back\s+hurts?|lower\s+back|lumbar\s+pain|sore\s+back)\b", re.IGNORECASE),
        ),
    ),
    (
        "SYM-KNEE",
        (
            re.compile(r"\bginocc?hi[oa]?\w*\b", re.IGNORECASE),
            re.compile(r"\bmenisc\w*\b|\brotul\w*\b", re.IGNORECASE),
            re.compile(r"\bknees?\b", re.IGNORECASE),
        ),
    ),
)


_ENGLISH_HINTS = re.compile(
    r"\b(?:hello|hi|hey|good|morning|afternoon|evening|dear|sir|madam|please|thank|thanks|you|"
    r"need|want|would|could|kindly|request|appointment|heart|chest|back|knee|legs|pain|ache|hurts?|"
    r"visit|check|checkin|routine|my|the|doctor|physician|doc|specialist|english|speak|speaking|"
    r"here|for|receipt|booking|confirm|cancel|offer|clinic|hospital|consultation|experiencing|"
    r"lowkey|killing|kind|prefer|preferred|days?|slots?|available|availability|yes|no|sorry|help|"
    r"which|where|when|what|breath(?:e|ing)|weakness)\b",
    re.IGNORECASE,
)


_ITALIAN_HINTS = re.compile(
    r"\b(?:ciao|buongiorno|buonasera|salve|gentile|dottore|dottoressa|medico|petto|torace|schiena|"
    r"schena|lombare|ginocchio|gambe|cuore|controllo|visita|ricetta|dolore|forza|palpitazioni|"
    r"tachicardia|non|nessun[ao]?|vorrei|posso|grazie|buon|giorno|appuntamento|prenotazione|"
    r"struttura|ospedale|consultorio|ricevuta|referto|confermo|conferma|annullo|rifiuto|"
    r"preferisco|preferenza|parla|parli|italiano|inglese|per|favore|cortesia|fatica|respirare)\b",
    re.IGNORECASE,
)


_ACT_WORDS = frozenset({
    "need.request", "offer", "confirm", "cancel", "prescription", "consent",
    "data.request", "data.response", "checkin", "report", "booking.receipt",
    "escalate.emergency", "hold", "case.closed",
})


def _prose_of(text: str) -> str:
    return " ".join(
        token for token in text.split()
        if "=" not in token and token.strip(".,;:!?()\"'").lower() not in _ACT_WORDS
    )


# Slang register the team treats as a disruptor (team decision, 21/11): the request is closed at once.
# Whole words of the citizen's prose only, so key=value tokens (lang=fr, doctor ids) never match.
_DISRUPTOR_WORDS = frozenset({
    "lowkey", "highkey", "fr", "frfr", "doc", "raga", "boh", "bro", "bruh", "yo", "vibe", "vibes",
    "ngl", "tbh", "idk", "rn", "sus", "slay", "cringe", "lol", "xd",
})


def _is_disruptor(text: str) -> bool:
    return not _DISRUPTOR_WORDS.isdisjoint(
        word.lower() for word in re.split(r"[^\w]+", _prose_of(text or "")) if word
    )


def _prose_language(text: str) -> str | None:
    prose = _prose_of(text)
    if not prose:
        return None
    en = len(_ENGLISH_HINTS.findall(prose))
    it = len(_ITALIAN_HINTS.findall(prose))
    if en > it and en > 0:
        return "en"
    if it > en and it > 0:
        return "it"
    return None


def _is_english(text: str, lang: str = "") -> bool:
    detected = _prose_language(text)
    if detected is not None:
        return detected == "en"
    if lang.lower().startswith("en"):
        return True
    if lang.lower().startswith("it"):
        return False
    return False


def _reply_english(chat: list[Message], text: str = "") -> bool:
    """Choose English vs Italian for replies from the citizen's prose, not the rare doctor language."""
    if text:
        detected = _prose_language(text)
        if detected is not None:
            return detected == "en"
    for row in reversed(chat):
        if not row.sender.startswith("citizen:"):
            continue
        detected = _prose_language(row.text)
        if detected is not None:
            return detected == "en"
    value = _preference(chat, "conversation_lang", "lang")
    return isinstance(value, str) and value.lower().startswith("en")


def _is_clinical_request(text: str) -> bool:
    return clinical(text) or _EXTRA_CLINICAL.search(text) is not None


def _normalize(text: str) -> str:
    return " ".join(text.replace("’", "'").replace("`", "'").split())


def _subclauses(text: str) -> list[str]:
    out: list[str] = []
    for major in _CLAUSE_SPLIT.split(_normalize(text)):
        for sub in _COORD_SPLIT.split(major):
            cleaned = sub.strip()
            if cleaned:
                out.append(cleaned)
    return out


def _analyze_red_flags(text: str) -> tuple[bool, bool]:
    """Return ``(is_emergency, has_unresolved_red_flag_hint)`` using clause-level negation."""

    unresolved_hint = False
    for clause in _subclauses(text):
        # 1. Intrinsic-negation red flags (e.g. "non riesco più a muovere le gambe", "gambe senza forza").
        if not _DOUBLE_NEG_RE.search(clause):
            for pattern in _INTRINSIC_RED_FLAG_PATTERNS:
                if pattern.search(clause):
                    return True, False
        # 2. Positive red flags checked with prefix negation within the same clause.
        matched_any = False
        for pattern in _POSITIVE_RED_FLAG_PATTERNS:
            for match in pattern.finditer(clause):
                matched_any = True
                prefix = clause[: match.start()]
                if not _NEGATION_RE.search(prefix):
                    return True, False
        # 3. If a clause mentions a red-flag anatomical/emergency stem without a clean
        #    positive or negated red-flag match, mark it ambiguous so city.llm can verify.
        if not matched_any and _RED_FLAG_HINT_RE.search(clause):
            if not _NEGATION_RE.search(clause):
                unresolved_hint = True
    return False, unresolved_hint


def _match_symptom_text(text: str) -> str | None:
    """Deterministic Italian/English symptom matcher that skips negated clauses."""

    clauses = _subclauses(text)
    for code, patterns in _SYMPTOM_PATTERNS:
        for clause in clauses:
            for pattern in patterns:
                for match in pattern.finditer(clause):
                    prefix = clause[: match.start()]
                    if _NEGATION_RE.search(prefix):
                        continue
                    return code
    return None


_FREE_RX_RE = re.compile(r"\b(prescription_number-[A-Za-z0-9-]{4,40})\b")


def _extract_rx_token(text: str) -> str | None:
    match = _FREE_RX_RE.search(text or "")
    return match.group(1) if match else None


_WITHDRAW_VISIT = re.compile(
    r"\b(?:rinuncio\s+(?:alla\s+visita|all['’]appuntamento)|"
    r"(?:annullo|(?:vorrei|voglio|devo)\s+(?:annullare|cancellare))\s+"
    r"(?:la\s+(?:visita|prenotazione)|l['’]appuntamento)|"
    r"non\s+(?:voglio|intendo|mi\s+serve)\s+pi[uù]\b.{0,30}\b(?:visita|appuntamento|prenotazione)|"
    r"cancel\s+my\s+(?:visit|appointment|booking)|"
    r"no\s+longer\s+(?:need|want)\b.{0,25}\b(?:visit|appointment|booking))\b",
    re.IGNORECASE,
)


_LIMITED_TIME = re.compile(
    r"\b(?:pochissim[oa]\s+(?:tempo|disponibilit[aà])|poc[oa]\s+(?:tempo|disponibilit[aà])|"
    r"non ho molto tempo|sempre di corsa|fatico a trovare tempo|"
    r"(?:very )?little time|limited availability|not much time)\b",
    re.IGNORECASE,
)


def _withdraws_booking(message: Message) -> bool:
    if not message.sender.startswith("citizen:"):
        return False
    fields = _citizen_fields(message)
    reason = str(fields.get("reason", "")).lower()
    if understood(message).type == "cancel":
        if reason in {"withdraw", "withdrawal", "withdrawn", "patient_withdrawal", "no_longer_needed"}:
            return True
        if fields.get("booking_id") and reason not in {"reschedule", "time", "deadline", "lang"}:
            return True
    prose = message.text.strip()
    if re.fullmatch(r"(?:rinuncio|lasciamo perdere|non mi serve pi[uù])(?:[, ]+grazie)?[.!]?", _prose_of(prose), re.I):
        return True
    return any(
        not re.search(
            r"\b(?:non(?:\s+(?:voglio|vorrei|intendo))?|(?:do not|don't)(?:\s+want to)?|"
            r"se|if|posso|can i|how do i|how can i)\s*$", prose[:match.start()], re.I,
        )
        for match in _WITHDRAW_VISIT.finditer(prose)
    )


def _citizen_fields(message: Message) -> dict[str, object]:
    fields = dict(understood(message).body)
    # Keep slash- and comma-separated values intact in the chat form.
    fields.update(fields_of(message.text))
    provided = fields.get("provided")
    if isinstance(provided, dict):
        fields.update(provided)
    return fields


_FREE_LANGUAGE = {
    "en": r"\b(?:english|inglese|anglofon\w*)\b",
    "it": r"\b(?:italian[oa]?|italian[- ]speaking)\b",
    "fr": r"\b(?:french|francese)\b",
    "es": r"\b(?:spanish|spagnolo)\b",
    "de": r"\b(?:german|tedesco)\b",
    "ka": r"\b(?:georgian|georgian[oa])\b",
    "fa": r"\b(?:persian[oa]?|farsi)\b",
    "ar": r"\b(?:arabic|arab[oa])\b",
    "zh": r"\b(?:chinese|cinese|mandarin[oa]?)\b",
    "uk": r"\b(?:ukrainian|ucrain[oa])\b",
    "ro": r"\b(?:romanian|romen[oa]|rumen[oa])\b",
    "ru": r"\b(?:russian|russ[oa])\b",
    "ti": r"\b(?:tigrinya|tigrin[oa])\b",
    "sq": r"\b(?:albanian|albanese)\b",
    "ur": r"\burdu\b",
    "bn": r"\b(?:bengali|bangla|bengalese)\b",
    "tl": r"\b(?:tagalog|filipino|filippin[oa])\b",
    "tr": r"\b(?:turkish|turc[oa])\b",
    "ja": r"\b(?:japanese|giappones[ei])\b",
    "pl": r"\b(?:polish|polacc[oa])\b",
    "pt": r"\b(?:portuguese|portoghese)\b",
}


_FREE_DAYS = {
    "mon": r"lunedi|monday", "tue": r"martedi|tuesday", "wed": r"mercoledi|wednesday",
    "thu": r"giovedi|thursday", "fri": r"venerdi|friday",
}


_DOCTOR_WORD = re.compile(
    r"\b(?:medic[oa]|dottor(?:e|essa)|doctor|doctor's|doc|physician|specialist\w*|physiotherapist)\b"
)


_OWN_LANGUAGE = re.compile(r"\b(?:la mia lingua|nella mia lingua|my (?:own |native )?language|mother tongue)\b")


_CONVERSATION_LANGUAGE = re.compile(
    r"\b(?:rispond\w*|scriv\w*|messaggi\w*|traduc\w*|reply|respond|write|chat|message|translate)\b"
)


def _doctor_language(chat: list[Message]) -> tuple[str, bool]:
    """Read explicit doctor-language requests and retain them across locale changes."""
    explicit = ""
    legacy = ""
    ambiguous = False
    asked = False
    intake_seen = False
    for row in chat:
        if not row.sender.startswith("citizen:"):
            if row.sender.startswith("agent:") and "purpose=doctor_language" in row.text.split():
                asked = True
            continue
        fields = _citizen_fields(row)
        act = understood(row).type
        if act not in {"need.request", "data.response"} and not (act == "cancel" and fields.get("reason") == "lang"):
            continue
        if not intake_seen and act in {"need.request", "data.response"}:
            intake_seen = True
            codes = _normalize_languages(fields.get("lang"))
            if len(codes) == 1:
                legacy = next(iter(codes))
        for key in ("doctor_lang", "doctor_language"):
            codes = _normalize_languages(fields.get(key))
            if len(codes) == 1:
                explicit, ambiguous, asked = next(iter(codes)), False, False
                break
        else:
            prose = _prose_of(row.text).lower()
            clauses = _subclauses(prose)
            for clause in clauses:
                if _NEGATION_RE.search(clause) or _CONVERSATION_LANGUAGE.search(clause):
                    continue
                medical = _DOCTOR_WORD.search(clause) or re.match(
                    r"^(?:(?:che|who)\s+)?(?:parl[ai]|speaks?)\b", clause
                )
                correction = act == "cancel" and re.search(r"\b(?:serve|vorrei|prefer\w*|cerco|need|want|require)\b", clause)
                if _OWN_LANGUAGE.search(clause) and not explicit:
                    ambiguous = True
                for lang, pattern in _FREE_LANGUAGE.items():
                    mention = re.search(pattern, clause)
                    if mention and (medical or correction or (asked and clause.strip() == mention.group())):
                        explicit, ambiguous, asked = lang, False, False
                        break
    return explicit or ("" if ambiguous else legacy), ambiguous


def _preference(chat: list[Message], *keys: str) -> object | None:
    for row in reversed(chat):
        if not row.sender.startswith("citizen:") or understood(row).type not in {"need.request", "data.response"}:
            continue
        fields = _citizen_fields(row)
        for key in keys:
            if key in fields:
                return fields[key]
    return None


def _free_preference(chat: list[Message], key: str) -> str | list[str] | None:
    for row in reversed(chat):
        if not row.sender.startswith("citizen:"):
            continue
        text = row.text.lower().translate(str.maketrans("àèéìòù", "aeeiou"))
        clauses = [clause for clause in _subclauses(text) if not _NEGATION_RE.search(clause)]
        if key == "lang":
            for clause in clauses:
                if not re.search(
                    r"\b(?:medico|doctor|doc|physician|specialist[a]?|dottoress[ae]|"
                    r"lingua|language|parl\w*|speak\w*|fluent|proficient|prefer\w*)\b",
                    clause,
                ):
                    continue
                for lang, pattern in _FREE_LANGUAGE.items():
                    if re.search(pattern, clause):
                        return lang
        elif key == "gender":
            for clause in clauses:
                if re.search(r"\b(?:dottoressa|medic[oa] donna|female doctor|woman doctor)\b", clause):
                    return "f"
                if re.search(r"\b(?:medico uomo|male doctor|man doctor)\b", clause):
                    return "m"
        elif key == "days":
            days = [
                day for day, pattern in _FREE_DAYS.items()
                if any(re.search(rf"\b(?:{pattern})\b", clause) for clause in clauses)
            ]
            if days:
                return days
    return None


def _booking_preference(chat: list[Message], key: str, *aliases: str) -> object | None:
    for row in reversed(chat):
        if row.sender.startswith("citizen:"):
            if key == "days" and understood(row).type == "cancel":
                fields = _citizen_fields(row)
                for name in (*aliases, key):
                    if fields.get(name):
                        return fields[name]
            value = _preference([row], *aliases, key) or _free_preference([row], key)
            if value:
                return value
    return None


def _number(chat: list[Message]) -> str | None:
    for row in reversed(chat):
        if not row.sender.startswith("citizen:"):
            continue
        value = _preference([row], "prescription_number")
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{1,99}", value):
            return value
        found = _extract_rx_token(row.text)
        if found:
            return found
    return None


def _gender(chat: list[Message]) -> str | None:
    value = _booking_preference(chat, "gender", "gender_preference")
    return (_normalize_gender(value) or None) if isinstance(value, str) else None


def _days(chat: list[Message]) -> set[str] | None:
    value = _booking_preference(chat, "days", "preferred_days")
    parts = re.split(r"[/,|;]+", value) if isinstance(value, str) else value
    if not isinstance(parts, (list, tuple)):
        return None
    weekdays = {
        "mon": "mon", "tue": "tue", "wed": "wed", "thu": "thu", "fri": "fri",
        "lun": "mon", "mar": "tue", "mer": "wed", "gio": "thu", "ven": "fri",
    }
    return {weekdays[p.strip().lower()[:3]] for p in parts
            if isinstance(p, str) and p.strip().lower()[:3] in weekdays} or None


_CLOCK_TIME = r"(?:[01]?\d|2[0-4])(?:[:.][0-5]\d)?"


_TIME_RANGE = re.compile(
    rf"\b(?:dalle?\s+|from\s+)?({_CLOCK_TIME})\s*(?:-|–|—|alle?|to)\s*({_CLOCK_TIME})(?!\d|[:.]\d)"
)


_TIME_BOUND = re.compile(rf"\b(dopo|after|prima|before)\s+(?:(?:le|delle)\s+)?({_CLOCK_TIME})(?!\d|[:.]\d)")


_TIME_PERIODS = (
    (r"\b(?:mattina|mattino|morning)\b", 8 * 60, 13 * 60),
    (r"\b(?:pomeriggio|afternoon)\b", 13 * 60, 18 * 60),
    (r"\b(?:sera|evening)\b", 18 * 60, 24 * 60),
)


_DAY_NAMES = "|".join(_FREE_DAYS.values())


_SCHEDULE_CLAUSE = re.compile(
    rf"[;|]|\s+(?:o|oppure|or)\s+|(?:,\s*|\s+(?:e|and)\s+)(?=(?:{_DAY_NAMES})\b)"
)


def _clock_minutes(value: str) -> int:
    hour, _, minutes = value.replace(".", ":").partition(":")
    return int(hour) * 60 + int(minutes or "0")


def _booking_windows(chat: list[Message]) -> list[tuple[set[str] | None, int, int]]:
    for row in reversed(chat):
        if not row.sender.startswith("citizen:") or understood(row).type not in {"need.request", "data.response", "cancel"}:
            continue
        fields = _citizen_fields(row)
        declared = fields.get("time_windows") or fields.get("time_window") or fields.get("preferred_times")
        if isinstance(declared, (tuple, list)):
            declared = "; ".join(value for value in declared if isinstance(value, str))
        text = declared if isinstance(declared, str) else _prose_of(row.text)
        text = text.lower().replace("_", " ").translate(str.maketrans("àèéìòù", "aeeiou"))
        windows = []
        day_only: set[str] = set()
        for clause in _SCHEDULE_CLAUSE.split(text):
            if re.search(r"\b(?:non posso|non sono disponibile|can(?:not|'t)|not available)\b", clause):
                continue
            days = {day for day, pattern in _FREE_DAYS.items() if re.search(rf"\b(?:{pattern})\b", clause)}
            ranges = [
                (_clock_minutes(match[1]), _clock_minutes(match[2]))
                for match in _TIME_RANGE.finditer(clause)
                if declared or ":" in match[0] or "." in match[0]
                or match[0].startswith(("dall", "from")) or match[0] == clause.strip()
            ]
            for bound, value in _TIME_BOUND.findall(clause):
                minute = _clock_minutes(value)
                ranges.append((minute, 24 * 60) if bound in {"dopo", "after"} else (0, minute))
            if not ranges:
                ranges = [(start, end) for pattern, start, end in _TIME_PERIODS if re.search(pattern, clause)]
                if not ranges:
                    day_only.update(days)
            windows.extend(
                (days or _days([row]), start, end) for start, end in ranges if 0 <= start < end <= 24 * 60
            )
        if windows:
            if day_only:
                windows.append((day_only, 0, 24 * 60))
            return windows
    return []


def _within_booking_schedule(
    slot: dict[str, str], days: set[str] | None, windows: list[tuple[set[str] | None, int, int]],
) -> bool:
    day = _slot_day(slot)
    if days and day not in days:
        return False
    if not windows:
        return True
    at = _when(slot.get("at") or slot.get("agenda_date", ""))
    if at is None:
        return False
    local = _agenda_local(at)
    minutes = local.hour * 60 + local.minute
    return any((not window_days or day in window_days) and start <= minutes < end for window_days, start, end in windows)
