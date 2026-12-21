"""Normalize one text turn. No storage, retrieval, LLM or airline decisions."""

import re
import unicodedata
from itertools import pairwise

from ..decisions.follow_up import MissingInformation
from ..models.input import AgentInput, NormalizedInput
from ..models.intent import ItemLocation
from .attribute_binder import bind_item
from .baggage_extractor import extract_baggage
from .intent_classifier import baggage_kind, classify_intent
from .item_extractor import DEVICE, POWER, Classifier, ItemExtractor, Mention
from .missing_attributes import find_missing
from .text import SEPARATOR, fold
from .travel_context import passenger_context, travel_context


def _unknowns(text: str, known: list[Mention]) -> list[Mention]:
    """Retain unrecognized list entries without treating journey clauses as objects."""
    value = fold(text)
    bounds = [(m.start(), m.end()) for m in SEPARATOR.finditer(value)]
    found = []
    for (_, left), (right, _) in zip(
        [(0, 0), *bounds], [*bounds, (len(text), len(text))]
    ):
        if any(m.start < right and m.end > left for m in known):
            continue
        part = value[left:right]
        if not part.strip():
            continue
        if any(
            m.end <= left
            and any(c.category_id in {DEVICE, POWER} for c in m.classifications)
            for m in known
        ) and re.match(
            r"\s*pin (?:khong |chua |co )?(?:the )?(?:thao roi|gan lien|bi phong)\b",
            part,
        ):
            continue
        # A question about fees, route, packaging, etc. isn't a second item.
        if re.search(
            r"\b(?:toi bay|toi di|hanh trinh|chuyen bay|qua canh|noi chuyen|"
            r"can dap ung|can bao|can bao ve|da boc|co dinh|thong so|dau cuc|"
            r"moi (?:chai|binh|lo)|tat ca|toan bo|hang co|tinh phi|nhap canh|"
            r"gioi han|tre so sinh|han muc|co nam trong|can phai|co bao gom|"
            r"duoc nhap|vali|va li|ba lo|balo|tui xach|kich thuoc|tong|can kiem tra|hanh ly nay|"
            r"(?:vn|vj)\s?\d{2,4})\b",
            part,
        ) and not re.search(
            r"\b(?:dung|chua|gom|vali(?: xach tay| ky gui| cabin)? co(?! nam| du| dat))\s+\w",
            part,
        ):
            continue
        lead = re.match(
            r"\s*(?:(?:toi|minh|cho hoi|muon|mang|theo|co duoc|co|ky gui|ki gui|xach tay|"
            r"hanh ly|cua toi|vali|va li|ba lo|balo|cabin|chua|gom|dung|mot|cai|chiec|con|them|"
            r"\d+(?!\s*(?:kg|g|cm|mm|lit|ml|v|ah|mah|wh)\b)|"
            r"\d+(?:[.,]\d+)?\s*(?:wh|mah|ml|kg|lit))\s+)*",
            part,
        )
        start = left + lead.end()
        tail = re.search(
            r"\s+(?:co duoc|duoc khong|duoc|trong|len may bay|ky gui|ki gui|xach tay|"
            r"can|co can|tren|dat trong|de trong|bay|thi|da dong kin|dong trong)\b",
            value[start:right],
        )
        end = start + tail.start() if tail else right
        label = text[start:end].strip(" \t!?.:")
        key = fold(label)
        if not label or not re.search("[a-z]", key):
            continue
        if re.search(
            r"^(?:hanh ly|vietjet|vietnam airlines|ky gui|xach tay|hang|tui nhua|"
            r"can|de|khong|duoc|neu|da|cach|co|tren|moi|chong|phai|cho|"
            r"kich|bao ve|bay|trong|tren nguoi|quy dinh|xin|theo|du|co the)\b",
            key,
        ) or re.match(r"^\d+(?:[.,]\d+)?\s*(?:wh|mah|v|ml|kg|cm|lit|do)\b", key):
            continue
        start = text.index(label, start, end)
        found.append(Mention(start, start + len(label), label, ()))
    return found


def _partition(text: str, mentions: list[Mention]) -> list[tuple[int, int]]:
    """Split between neighboring mentions, keeping commas inside decimal numbers."""
    value = fold(text)
    edges = [0]
    for current, following in pairwise(mentions):
        between = value[current.end : following.start]
        separators = list(SEPARATOR.finditer(between))
        edges.append(
            current.end + separators[-1].end() if separators else following.start
        )
    return list(zip(edges, [*edges[1:], len(text)]))


class InputNormalizer:
    """Inject an OntologyMatcher-compatible catalog once, then normalize individual turns."""

    def __init__(self, matcher: Classifier) -> None:
        self.extractor = ItemExtractor(matcher)

    def missing_information(
        self, result: NormalizedInput
    ) -> tuple[MissingInformation, ...]:
        """Candidate gaps for later rule selection, not a list of mandatory questions."""
        return find_missing(result, self.extractor.categories)

    def normalize(self, request: AgentInput) -> NormalizedInput:
        text = unicodedata.normalize("NFC", request.raw_text)
        known = self.extractor.extract(text)
        unknown = _unknowns(text, known)
        mentions = sorted([*known, *unknown], key=lambda m: m.start)
        intent = classify_intent(text, len(mentions), request.intent_hint)
        unresolved = []
        items = []
        for idx, (mention, (left, right)) in enumerate(
            zip(mentions, _partition(text, mentions)), 1
        ):
            if not mention.classifications or any(
                c.needs_confirmation for c in mention.classifications
            ):
                unresolved.append(text[mention.start : mention.end])
            kind = baggage_kind(text[left:right]) or (
                intent.baggage_type if intent else None
            )
            location = ItemLocation(kind.value) if kind else None
            if not kind and re.search(r"\bmang tren nguoi\b", fold(text[left:right])):
                location = ItemLocation.ON_PERSON
            items.append(
                bind_item(
                    mention,
                    f"item-{idx}",
                    text,
                    left,
                    right,
                    location,
                    unresolved,
                )
            )
        if not intent or (not items and not intent.whole_baggage):
            unresolved.append(request.raw_text)
        baggage = extract_baggage(text, intent, tuple(items), mentions, unresolved)
        return NormalizedInput(
            original_input=request,
            intent=intent,
            items=tuple(items),
            baggage=baggage,
            trip=travel_context(request, text),
            passenger=passenger_context(request, text),
            unresolved_mentions=tuple(dict.fromkeys(unresolved)),
        )
