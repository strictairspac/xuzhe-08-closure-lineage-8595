from .inputs import Adjustment
from .storage import GraphStore


def apply(store: GraphStore, operation: Adjustment, links: set[tuple[str, str]]) -> dict:
    pair = (operation.parent, operation.child)
    record = operation.model_dump()
    record["updated_pairs"] = 0
    record["removed_pairs"] = []
    present = store.connected(*pair)
    if operation.action == "add":
        if present:
            record["status"] = "duplicate_link"
            return record
        if store.path_count(operation.child, operation.parent):
            record["status"] = "cycle_rejected"
            return record
        changes = store.change(*pair, add=True)
        links.add(pair)
    else:
        if not present:
            record["status"] = "missing_link"
            return record
        changes = store.change(*pair, add=False)
        links.remove(pair)

    record["status"] = "applied"
    record["updated_pairs"] = len(changes)
    record["removed_pairs"] = [
        [change["ancestor"], change["descendant"]] for change in changes if change["after"] == 0
    ]
    return record


def impacted(components, suspect, paths):
    return [
        {"code": component.code, "label": component.label, "paths": paths[component.code, suspect]}
        for component in sorted(components, key=lambda item: item.code)
        if component.category == "receiver" and component.code != suspect and (component.code, suspect) in paths
    ]
