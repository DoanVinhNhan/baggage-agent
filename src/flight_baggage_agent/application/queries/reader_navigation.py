"""Read permissions for one transcript. The library owns all reference numbers."""

from .agent_sources import Sources, applicable, deduplicate_summaries
from .agent_tools import Read


class ReaderNavigation:
    def __init__(self, sources: Sources, visible: set[str]):
        self.sources = sources
        self.visible = visible
        self.opened = set()
        self.summarized = set()
        self.scopes = {}

    def grant(self, row, scopes):
        for key in ("ref", "doc_ref", "section_ref"):
            ref = row.get(key)
            if not ref:
                continue
            self.visible.add(ref)
            contexts = self.scopes.setdefault(ref, [])
            for query, leg in scopes:
                item = self.sources.candidates.get(ref)
                if item and not applicable(item.hit, query, leg, self.sources.trip):
                    continue
                if (query, leg) not in contexts:
                    contexts.append((query, leg))

    def observe(self, result):
        for field, children in (("documents", "outline"), ("sections", "chunks")):
            for row in result.get(field, ()):
                ref = row["ref"]
                self.opened.add(ref)
                self.summarized.add(ref)
                scopes = tuple(self.scopes[ref])
                self.grant(row, scopes)
                deduplicate_summaries(row, self.summarized)
                for child in row[children]:
                    self.grant(child, scopes)

        for row in result.get("matches", ()):
            if "text" not in row:
                continue
            ref = row["ref"]
            self.opened.add(ref)
            source = self.sources.refs[ref]
            scopes = tuple(self.scopes[ref])
            # A shared original can have different eligible neighbours on different legs.
            self.sources.attach_neighbours(row, source, scopes)
            self.grant(row, scopes)
            for side in ("previous", "next"):
                if side in row:
                    self.grant(row[side], scopes)
            deduplicate_summaries(row, self.summarized)

    def options(self, *, chunks_only=False):
        refs = []
        for ref in sorted(self.visible - self.opened, key=lambda r: (r[0], int(r[1:]))):
            if ref in self.sources.guides and not chunks_only:
                refs.append(ref)
            elif ref in self.sources.candidates:
                item = self.sources.candidates[ref]
                if ref in self.sources.refs or self.sources._make_room(len(item.hit.excerpt), check_only=True):
                    refs.append(ref)
        return {"read": refs} if refs else {}

    def read(self, args: Read, offered):
        if not set(args.refs) <= offered:
            raise ValueError("Chỉ đọc mã đã nhận trong lượt này.")
        fresh = tuple(ref for ref in args.refs if ref not in self.opened)
        if not fresh:
            return {"notice": "Không có nội dung mới."}
        return self.sources.read(Read(refs=fresh), offered=offered, scopes=self.scopes)
