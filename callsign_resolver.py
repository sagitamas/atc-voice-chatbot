"""
maps the spoken callsign in a transcript to the matching aircraft in the simulation (exact match only)
"""

import re
from dataclasses import dataclass, asdict

from phraseology import NATO, TELEPHONY

NUMBER_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "tree": "3",
    "four": "4", "five": "5", "fife": "5", "six": "6", "seven": "7",
    "eight": "8", "nine": "9", "niner": "9",
}
LETTER_WORDS = {v: k.lower() for k, v in NATO.items()} | {"alpha": "a", "juliet": "j", "xray": "x"}
"""
regular expression of a callsign:
    - 2-3 letters
    - 1 or more digits
    - 0 or more letters
"""
CALLSIGN_RE = re.compile(r"^([A-Z]{2,3})(\d+)([A-Z]*)$")


@dataclass
class CallsignMatch:
    callsign: str | None = None
    heard: str = ""
    error: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _split_letter_words(word: str) -> list[str] | None:
    """
    A word made of several phonetic-alphabet words written together, split into them
    ('echopapa' -> ['echo', 'papa'], as Whisper sometimes writes it); None if it is not one.
    """
    if word in LETTER_WORDS or not word.isalpha():
        return None
    def split(rest: str) -> list[str] | None:
        if not rest:
            return []
        for lw in LETTER_WORDS:
            if rest.startswith(lw):
                tail = split(rest[len(lw):])
                if tail is not None:
                    return [lw] + tail
        return None
    parts = split(word)
    return parts if parts and len(parts) > 1 else None


def compact(text: str) -> str:
    """
    Convert a transcript into a compact form to make a standard format for easier comparison
        -everything to lower case
        -remove hypen in case of xray
        -replace everything, which is not a letter, number or space with a space
        - cuts into a list of words
        - split phonetic words written together ('echopapa' -> 'echo', 'papa')
        - replace number words with digits
        - replace letter words with letters if they are after a digit or another nato word
        - join the list of words into a single string so basically remove all spaces
    """
    words = re.sub(r"[^a-z0-9 ]+", " ", text.lower().replace("x-ray", "xray")).split()
    words = [part for w in words for part in (_split_letter_words(w) or [w])]
    words = [NUMBER_WORDS.get(w, w) for w in words]
    out = []
    for i, w in enumerate(words):
        if w in LETTER_WORDS:
            prev_digit = bool(out) and out[-1][-1].isdigit()
            in_run = ((i > 0 and words[i - 1] in LETTER_WORDS) or
                      (i + 1 < len(words) and words[i + 1] in LETTER_WORDS))
            if prev_digit or in_run:
                w = LETTER_WORDS[w]
        out.append(w)
    return "".join(out)


def candidate_forms(callsign: str) -> list[str]:
    """
    Generate a list of possible forms of the callsign
    """
    cs = callsign.upper().strip()
    if not CALLSIGN_RE.match(cs):
        return [cs.lower()]
    names, tail = _split(cs)
    return sorted({n + tail for n in names}, key=len, reverse=True)


def _split(callsign: str) -> tuple[list[str], str]:
    """
    Decompose the callsign into the 3 part and return a list of possible forms of the prefix supplemented by the number and suffix
    """
    prefix, num, suffix = CALLSIGN_RE.match(callsign).groups()
    names = [prefix.lower()]
    if prefix in TELEPHONY:
        names.append(compact(TELEPHONY[prefix]))
    return names, num + suffix.lower()


def _exact_match(text: str, active_callsigns: list[str]) -> CallsignMatch | None:
    """
    Find the first exact match of a callsign in the list of callsigns
    """
    hits = []
    for cs in active_callsigns:
        for form in candidate_forms(cs):
            pos = text.find(form)
            if pos != -1 and not text[pos + len(form):pos + len(form) + 1].isdigit():
                hits.append((pos, -len(form), cs, form))
    if not hits:
        return None
    _, _, cs, form = min(hits)
    return CallsignMatch(callsign=cs, heard=form)


def resolve_callsign(text: str, active_callsigns: list[str]) -> CallsignMatch:
    """
    Resolve a callsign from the given text and list of active callsigns.
    """
    if not text or not text.strip():
        return CallsignMatch(error="Empty instruction")
    if not active_callsigns:
        return CallsignMatch(error="No active aircraft in the simulation (or it is unreachable)")
    t = compact(text)
    return (_exact_match(t, active_callsigns)
            or CallsignMatch(error="No callsign of an aircraft in the simulation was recognised"))
