"""Read-only selections over a common index. Handles keep global numbering."""

import json
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from flight_baggage_agent.application.ports.baggage import Capability

from .navigation import Navigation, chunk_digest
from .semantic_index import Vocabulary


@cache
def manifest():
    data = json.loads(files(__package__).joinpath("baggage-scopes.json").read_bytes())
    if data["version"] != 1:
        raise ValueError("Phiên bản phân phạm vi tài liệu chưa được hỗ trợ.")
    return data


@dataclass(frozen=True)
class Selection:
    chunks: frozenset[str]
    # Only complete units may expose their original summaries or influence ranking.
    complete: frozenset[str]

    @classmethod
    def build(cls, nav: Navigation, capability: Capability):
        if capability not in (Capability.CHECK, Capability.ALLOWANCE):
            raise ValueError("Phạm vi tài liệu chuyên biệt không hợp lệ.")
        policy = manifest()
        whole = set(policy[capability])
        chunks = set()
        for sid, group in nav.by_source.items():
            if sid in whole:
                chunks.update(c.chunk_id for c in group)
            elif rule := policy["mixed"].get(sid):
                # A re-chunked source must be reviewed before reusing numbered ranges.
                ranges = rule[capability]
                if ranges and chunk_digest(group) == rule["chunks_sha256"]:
                    chunks.update(c.chunk_id for c in group
                                  if any(lo <= c.chunk_index <= hi for lo, hi in ranges))
        complete = {sid for sid, group in nav.by_source.items()
                    if all(c.chunk_id in chunks for c in group)}
        complete.update(key for key, entry in nav.sections.items()
                        if all(c.chunk_id in chunks for c in nav.group(entry)))
        return cls(frozenset(chunks), frozenset(complete))


def select_vocabulary(vocab: Vocabulary, capability: Capability) -> Vocabulary:
    # Keep ancestors for rendering paths. Item examples may mention unrelated actions,
    # so only retain generated questions owned by a selected business action.
    def visible(path):
        if capability is Capability.CHECK:
            return (path[0] == "V" or len(path) == 1 or path[1] in {"AG01", "AG02", "AG04", "AG05"}
                    or (path[1] in {"AG06", "AG09"} and
                        (len(path) == 2 or path[2] in {"A029", "A032", "A045", "A046"})))
        return (len(path) == 1 or path[1] == "AG03" or
                (path[1] in {"AG06", "VG08"} and
                 (len(path) == 2 or path[2] in {"A029", "A030", "A034", "V044", "V048"})))

    nodes = {key: node for key, node in vocab.nodes.items() if visible(node.path)}
    owners = {qid: key for qid, key in vocab.owners.items()
              if key in nodes and nodes[key].path[0] == "A" and len(nodes[key].path) >= 3}
    return Vocabulary(nodes, {qid: vocab.questions[qid] for qid in owners}, owners)
