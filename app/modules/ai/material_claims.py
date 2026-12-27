"""Deterministic source annotations for layered analysis. Offsets are half-open."""

import re

TIME = re.compile(
    r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)|(?:本|下|上)周[一二三四五六日天]?|今天|明天|近期|尽快|\bnext (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|week|month|year)\b",
    re.I,
)
WORDS = "zero one two three four five six seven eight nine ten".split()
LEVEL = re.compile(r"\b([A-Za-z]{2,8})\s+level\s+higher than\s+(" + "|".join(WORDS) + r")\b", re.I)


def restore_bound(title, body):
    """Restore the strict comparator and spoken number, never whitelist loose digits."""
    if not isinstance(title, str):
        return title
    found = list(LEVEL.finditer(body))
    if len(found) != 1 or re.search(r"\b(?:not|never|unless)\b", body, re.I):
        return title
    m = found[0]
    n = WORDS.index(m[2].lower())
    return re.sub(
        r"\b"
        + re.escape(m[1])
        + rf"\s*(?:等级|级别|level)?\s*(?:{n}\s*级?以上|(?:高于|大于|>)\s*{n}(?![\d.])\s*级?)",
        lambda _: m[0],
        title,
        flags=re.I,
    )


def verified_claims(text, card, chunks=()):
    claims = []
    for ev in card.get("evidences") or []:
        a, b = ev.get("start"), ev.get("end")
        if (
            type(a) is not int
            or type(b) is not int
            or not 0 <= a < b <= len(text)
            or text[a:b] != ev.get("quote")
        ):
            return []
        quote = text[a:b]
        times = []
        for m in TIME.finditer(quote):
            expr = m[0]
            times.append(
                dict(
                    raw=expr,
                    start=a + m.start(),
                    end=a + m.end(),
                    kind="absolute"
                    if expr[0].isdigit()
                    else "vague"
                    if expr in ("近期", "尽快")
                    else "relative",
                )
            )
        locations = [
            dict(chunk=c.index, start=a - c.start_offset, end=b - c.start_offset)
            for c in chunks
            if c.start_offset <= a and b <= c.start_offset + len(c.text)
        ]
        claims.append(
            dict(
                start=a,
                end=b,
                quote=quote,
                locations=locations,
                times=times,
                role_terms=[
                    r["term"]
                    for r in card.get("role_bindings", [])
                    if r.get("quote_index") == len(claims) + 1 and r.get("term") and r["term"] in quote
                ],
            )
        )
    return claims


def annotate(text, cards, chunks):
    invalid = set()
    for card in cards:
        claims = verified_claims(text, card, chunks)
        card["source_claims"] = claims
        card["title_origin"] = (
            "verbatim" if any(card["title"] in x["quote"] for x in claims) else "derived"
        )
        if not claims:
            invalid.add(card["candidate_id"])
            card.update(
                layer="isolated",
                status="rejected",
                default_selected=False,
                layer_reason="引文不能按原文区间逐字核验。",
            )
    for card in cards:
        if card.get("related_primary") in invalid:
            card.pop("related_primary")
            card["layer_reason"] = "关联主项未通过原文核验，请独立复核。"
    return invalid
