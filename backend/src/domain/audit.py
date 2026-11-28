from graphlib import TopologicalSorter


def independent_closure(codes: list[str], links: set[tuple[str, str]]) -> dict[tuple[str, str], int]:
    incoming = {code: set() for code in codes}
    outgoing = {code: set() for code in codes}
    for parent, child in links:
        incoming[child].add(parent)
        outgoing[parent].add(child)

    order = tuple(TopologicalSorter(incoming).static_order())
    paths = {}
    for source in order:
        counts = {source: 1}
        for node in order:
            count = counts.get(node, 0)
            if count:
                paths[source, node] = count
                for child in outgoing[node]:
                    counts[child] = counts.get(child, 0) + count
    return paths


def verify(store, codes: list[str], links: set[tuple[str, str]]) -> dict[tuple[str, str], int]:
    stored = store.snapshot()
    expected = independent_closure(codes, links)
    if stored != expected:
        raise RuntimeError("database closure differs from independent topological path counts")
    return stored
