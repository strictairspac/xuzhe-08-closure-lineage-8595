from sqlalchemy import Engine

from .audit import verify
from .inputs import Payload
from .revisions import apply, impacted
from .storage import GraphStore


def compute(payload: Payload, db: Engine) -> dict:
    codes = [part.code for part in payload.components]
    links = {(row.parent, row.child) for row in payload.baseline}
    steps = []
    with db.begin() as connection:
        store = GraphStore(connection, codes)
        for parent, child in sorted(links):
            store.change(parent, child, add=True)
        paths = verify(store, codes, links)
        baseline = impacted(payload.components, payload.suspect, paths)
        for operation in payload.adjustments:
            record = apply(store, operation, links)
            paths = verify(store, codes, links)
            record["affected_receivers"] = impacted(payload.components, payload.suspect, paths)
            steps.append(record)

    return {
        "repair_ticket": payload.repair_ticket,
        "suspect": payload.suspect,
        "baseline_affected": baseline,
        "adjustment_results": steps,
        "affected_receivers": impacted(payload.components, payload.suspect, paths),
        "retained_links": [{"parent": a, "child": b} for a, b in sorted(links)],
        "non_reflexive_pairs": len(paths) - len(codes),
        "verified_by_topological_order": True,
    }
