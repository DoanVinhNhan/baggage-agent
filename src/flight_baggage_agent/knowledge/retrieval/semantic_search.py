"""Resolve items and actions separately. A generated question can only steer retrieval."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass

from flight_baggage_agent.application.ports.retriever import SearchOptions

from ..ontology.normalizer_vi import fold_vietnamese_accents
from .semantic_index import SemanticIndex


def _words(text):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFC", text).casefold()))


def _matches(names, originals):
    for name in names:
        label = _words(name)
        if len(label) < 3:
            continue
        if any(f" {label} " in f" {text} " for text in originals):
            return True
        # Only fold multi-word labels. Short single words can change meaning
        # entirely when stripped of accents.
        if " " in label and any(
            f" {fold_vietnamese_accents(label)} " in f" {text} " for text in originals
            if text.isascii()
        ):
            return True
    return False


@dataclass(frozen=True)
class Directions:
    node_ids: tuple[str, ...]
    concepts: tuple[str, ...]
    suggestions: tuple[str, ...]
    expansions: tuple[tuple[str, str], ...]


def _top(values):
    return sorted(values, key=lambda k: (-values[k], k))


def _overlaps(node, previous, explicit):
    key, other = node.path[-1], previous.path[-1]
    if key in previous.path or other in node.path:
        return True
    if len(node.path) != 4 or node.path[:3] != previous.path[:3]:
        return False
    # Separate sibling items only when the query explicitly names both.
    if key not in explicit or other not in explicit:
        return True
    a, b = _words(node.labels[-1]), _words(previous.labels[-1])
    return f" {a} " in f" {b} " or f" {b} " in f" {a} "


def lookup_nodes(index: SemanticIndex, terms, options: SearchOptions, *, vocabulary=None):
    """Look up short terms locally. A full alias beats overlapping fragments."""
    vocab = vocabulary or index.vocab
    originals = list(dict.fromkeys(filter(None, map(_words, terms))))
    exact = defaultdict(list)
    for key, node in vocab.nodes.items():
        if len(node.path) < 2:
            continue
        for name in node.names:
            label = _words(name)
            if label in originals:
                exact[label].append(key)
            # Single words can change meaning without accents.
            if " " in label and not label.isascii():
                folded = fold_vietnamese_accents(label)
                if folded in originals:
                    exact[folded].append(key)

    selected = {}
    counts = defaultdict(int)
    for term in originals:
        matches = exact[term] or resolve(index, [(term, None)], options, vocabulary=vocabulary).node_ids
        for key in matches:
            axis = vocab.nodes[key].path[0]
            if key not in selected and counts[axis] < options.nodes_per_axis:
                selected[key] = None
                counts[axis] += 1
    return tuple(selected)


def resolve(index: SemanticIndex, inputs, options: SearchOptions, *, vocabulary=None) -> Directions:
    """Max-pool across paraphrases so a repeated theme doesn't outvote the passenger."""
    vocab = vocabulary or index.vocab
    nodes = vocab.nodes
    lexical_ids = set(nodes) if vocabulary is not None else None
    dense_ids = lexical_ids.union(vocab.questions) if lexical_ids is not None else None
    lexical, dense, questions = {}, {}, {}
    originals = set()
    for text, vector in inputs:
        originals.add(_words(text))
        if options.ontology:
            scores = index.bm25.score_candidates(text, allowed_chunk_ids=lexical_ids)
            peak = max(scores.values(), default=1)
            for key, value in scores.items():
                lexical[key] = max(lexical.get(key, 0), value / peak)
        if vector is not None:
            for key, score in index.vectors.score_candidates(vector, allowed_chunk_ids=dense_ids).items():
                if key in nodes:
                    if options.ontology:
                        dense[key] = max(dense.get(key, 0), score)
                elif options.doc2query:
                    questions[key] = max(questions.get(key, 0), score)

    # Pool by owner, not by number of generated questions (different at each depth).
    best = defaultdict(float)
    for qid, score in questions.items():
        key = vocab.owners[qid]
        best[key] = max(best[key], score)
    # A match on a product never establishes what the passenger will do with it.
    # Require a separate anchor for an action. This includes a verbatim match to
    # an action question even if its phrasing differs from the label or aliases.
    explicit = {
        key for key, node in nodes.items()
        if options.ontology and node.path[0] == "A" and _matches(node.names, originals)
    }
    explicit.update(
        vocab.owners[qid] for qid in questions
        if nodes[vocab.owners[qid]].path[0] == "A"
        and _words(vocab.questions[qid]) in originals
    )
    scores = {}
    for key in lexical.keys() | dense.keys() | best.keys() | explicit:
        node = nodes[key]
        if len(node.path) < 2:
            continue
        if node.path[0] == "A" and key not in explicit:
            continue
        exact = key in explicit or (key in lexical and _matches(node.names, originals))
        similarity = max(dense.get(key, 0), best[key])
        # Broad matches on overlapping parent names should not nominate every child.
        if exact:
            explicit.add(key)
        elif dense.get(key, 0) < 0.50 and best[key] < 0.67:
            continue
        scores[key] = similarity + 0.12 * lexical.get(key, 0) + 0.23 * exact

    selected = []
    for axis in ("V", "A"):
        ranked = [key for key in _top(scores) if nodes[key].path[0] == axis]
        if not ranked:
            continue
        chosen = []
        for key in ranked:
            if scores[key] < scores[ranked[0]] - 0.18:
                break
            if any(_overlaps(nodes[key], nodes[k], explicit) for k in chosen):
                continue
            chosen.append(key)
            if len(chosen) == options.nodes_per_axis:
                break
        selected.extend(chosen)

    # Retrieve related questions from selected nodes AND their ancestors, screened
    # against the actual query. Topic tags alone never imply passenger intent.
    ancestors = {k for key in selected for k in nodes[key].path}
    # Item questions can describe unrelated purposes. Use them to rank their
    # owner, but only reuse the question when its action is also anchored.
    actions = [k for k in selected if nodes[k].path[0] == "A"]
    action_names = {
        name for k in ancestors if nodes[k].path[0] == "A" for name in nodes[k].names
    }
    ranked_questions = [
        qid for qid in _top(questions)
        if vocab.owners[qid] in ancestors and questions[qid] >= 0.64
        and _words(vocab.questions[qid]) not in originals
        and (vocab.owners[qid] in actions or (
            nodes[vocab.owners[qid]].path[0] == "V"
            and _matches(action_names, {_words(vocab.questions[qid])})
        ))
    ]
    allowed = []
    if ranked_questions:
        floor = questions[ranked_questions[0]] - 0.105
        allowed = [q for q in ranked_questions if questions[q] >= floor or (
            vocab.owners[q] in explicit and len(nodes[vocab.owners[q]].path) == 4
            and questions[q] >= best[vocab.owners[q]] - 0.01
        )]

    # Prefer one representative per owner, then allow another angle on that item.
    seen, primary, secondary = set(), [], []
    for qid in allowed:
        owner = vocab.owners[qid]
        (secondary if owner in seen else primary).append(qid)
        seen.add(owner)
    ordered = primary + secondary
    # Keep the passenger's explicit action in the pool even when several
    # more similar item questions all describe the same form of carriage.
    proposals = [(k, nodes[k].labels[-1]) for k in actions if len(nodes[k].path) == 4]
    proposals.extend((q, vocab.questions[q]) for q in ordered)
    if options.ontology:
        for key in selected:
            node = nodes[key]
            # Lift an individual item to its class. Keep the context in the indexed vector.
            parent = node.path[2] if len(node.path) == 4 else key
            label = nodes[parent].labels[-1]
            if _words(label) not in originals:
                proposals.append((parent, label))
    expansions = []
    for key, text in proposals:
        if len(expansions) == options.expansions:
            break
        if _words(text) not in originals:
            expansions.append((key, text))
            originals.add(_words(text))
    return Directions(
        tuple(selected),
        tuple(" › ".join(nodes[key].labels) for key in selected),
        tuple(vocab.questions[q] for q in ordered[:options.hints]),
        tuple(expansions),
    )
