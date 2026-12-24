"""Fuse only eligible passages. Never allocate references to unseen candidates."""

from collections import defaultdict


def passage_key(hit):
    return hit.source_id, hit.version, hit.chunk_id


def combine(results, eligible, shown, limit):
    """Weighted reciprocal ranks. Prefer a fresh passage to a duplicate on a later read."""
    # Each channel has a single vote per passage. Repeating a paraphrase
    # cannot change a passage's score. Direct hits win ties by insertion order.
    votes = defaultdict(dict)
    candidates = {}
    for query, result in results:
        channel = query.query_id.split("/", 1)[0]
        for rank, hit in enumerate(result.hits, 1):
            if eligible(hit, query):
                key = passage_key(hit)
                votes[key][channel] = max(votes[key].get(channel, 0), 1 / (4 + rank))
                candidates.setdefault(key, (query, result, hit))
    ranked = sorted(votes, key=lambda key: (key in shown, -sum(votes[key].values())))
    return [candidates[key] for key in ranked[:limit]]
