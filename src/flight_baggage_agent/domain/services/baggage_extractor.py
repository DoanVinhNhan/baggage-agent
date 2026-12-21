"""Extract bag-level observations separately from the list of contents."""

import re

from ..models.attribute import Length, Quantity, Weight
from ..models.baggage import BaggageCollection, BaggagePiece, Dimensions
from ..models.intent import Intent, ItemLocation
from ..models.item import Item
from .attribute_binder import observation
from .intent_classifier import baggage_kind
from .item_extractor import Mention
from .measurement_parser import BAG, NUMBER, measures, number, quantity, weight_scope
from .text import fold

_SIZE = re.compile(
    rf"(?<![\w.-])({NUMBER})\s*[x×*]\s*({NUMBER})\s*[x×*]\s*({NUMBER})\s*(cm|mm)\b"
)


def dimensions(text: str) -> Dimensions | None:
    value = fold(text)
    match = _SIZE.search(value)
    sizes = {}
    if match and all(number(match[i]) > 0 for i in (1, 2, 3)):
        for i, key in enumerate(("length_cm", "width_cm", "height_cm"), start=1):
            sizes[key] = Length(
                value=number(match[i]) / (10 if match[4] == "mm" else 1),
                state="provided",
                raw_value=text[match.start(i) : match.end(i)],
                source="user",
            )
    for m in measures(text):
        if (
            m.unit == "cm"
            and m.value > 0
            and re.search(r"\btong (?:ba|3) chieu(?: la)?\s*$", value[: m.start])
        ):
            sizes["linear_cm"] = Length(**observation(m))
    return Dimensions(**sizes) if sizes else None


def extract_baggage(
    text: str,
    intent: Intent | None,
    items: tuple[Item, ...],
    mentions: list[Mention],
    unresolved: list[str],
) -> BaggageCollection | None:
    if intent and not intent.whole_baggage:
        return None
    value = fold(text)
    bags = list(BAG.finditer(value))
    if not bags and not (intent and intent.whole_baggage):
        return None
    # A second mention in the question ("... ; vali này có đạt?") isn't another piece.
    bags = [
        b
        for i, b in enumerate(bags)
        if i == 0
        or not re.match(r"\s+(?:nay|do|hien tai|co du|co nam)", value[b.end() :])
    ]
    count = quantity(text[: bags[0].start()]) if len(bags) == 1 else Quantity()
    totals = []
    pieces = []
    for i in range(max(1, len(bags))):
        start = bags[i].start() if bags else 0
        end = bags[i + 1].start() if i + 1 < len(bags) else len(text)
        section = text[start:end]
        weights = []
        for m in measures(section):
            if m.unit != "kg":
                continue
            scope = weight_scope(fold(section[: m.start]))
            if m.value <= 0:
                unresolved.append(m.raw)
            elif scope == "total":
                totals.append(Weight(**observation(m)))
            elif scope == "piece":
                weights.append(Weight(**observation(m)))
        size = dimensions(section)
        if not bags and not weights and not size:
            continue
        if count.value and count.value > 1:
            # No per-piece measurements or distribution can be inferred from a group total.
            unresolved.extend(w.raw_value for w in weights)
            continue
        packed = ()
        kind = intent.baggage_type if intent else baggage_kind(section)
        if bags and re.search(r"\b(?:co|gom|dung|chua|trong)\b", fold(section)):
            packed = tuple(
                x.item_id
                for x, m in zip(items, mentions)
                if bags[i].end() <= m.start < end
                and x.location != ItemLocation.ON_PERSON
                and (
                    kind is None or x.location is None or x.location.value == kind.value
                )
            )
        pieces.append(
            BaggagePiece(
                baggage_id=f"bag-{i + 1}",
                baggage_type=kind,
                weight_kg=_resolve_weight(weights, unresolved),
                dimensions=size,
                item_ids=packed,
            )
        )
    return BaggageCollection(
        pieces=tuple(pieces),
        declared_count=count,
        declared_weight_kg=_resolve_weight(totals, unresolved),
    )


def _resolve_weight(weights: list[Weight], unresolved: list[str]) -> Weight:
    if len({w.value for w in weights}) == 1:
        return weights[0]
    unresolved.extend(w.raw_value for w in weights)
    return Weight()
