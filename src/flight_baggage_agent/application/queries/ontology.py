"""Render the same capability-scoped vocabulary for both research pipelines."""

from flight_baggage_agent.application.ports.agent import Topic


def tree(topics: tuple[Topic, ...]) -> str:
    # Numbers are local to this immutable snapshot, never permanent ontology IDs.
    return "\n".join(
        "  " * (len(t.path) - 1) + f"{i} {t.path[-1]}" for i, t in enumerate(topics, 1)
    )


def selected_branches(topics: tuple[Topic, ...], numbers: tuple[int, ...], group: str | None, hints: int):
    """Keep paths only, with no sibling nodes or persistent changes to the catalog."""
    if not numbers and not group:
        raise ValueError("Chọn số nút hoặc mô tả nhóm suy ra trong group nếu cây chưa có nhóm phù hợp.")
    if any(n < 1 or n > len(topics) for n in numbers):
        raise ValueError("Chọn số nút trong cây hiện tại. Nếu chưa có nhóm phù hợp, để nodes rỗng.")
    chosen = [topics[n - 1] for n in dict.fromkeys(numbers)]
    # An item's examples can mention an action the passenger never asked about.
    suggestions = [q for t in chosen if t.path[0] == "Nghiệp vụ" for q in t.questions[:2]][:hints]
    return {
        "navigation_only": True,
        "paths": [list(t.path) for t in chosen],
        **({"group": group} if group else {}),
        **({"suggestions": suggestions} if suggestions else {}),
    }
