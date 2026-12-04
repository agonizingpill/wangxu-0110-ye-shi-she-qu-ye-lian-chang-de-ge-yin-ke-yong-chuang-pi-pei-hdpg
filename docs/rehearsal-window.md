# Rehearsal windows and commitments

An opening advertises a physical room on a civil date. Time is expressed in minutes from local midnight. Two intervals from the same room cannot overlap. A commitment uses the entire advertised window even if the desired activity finishes early.

Search snapshots store the room and opening revisions that were current at ranking. Holding a result requires its acoustic reading and active epoch to match. Confirming repeats the same checks. Releasing retains the acknowledgment and both operator events.

Unbound or stale acoustic reports create an explicit review item and can never enter the available choices. Closing an unconfirmed opening invalidates its holds. A confirmed rehearsal requires supervisor release before closure.

## Batch planning for several ensembles

`plan-batch` accepts up to fifteen ensemble needs, each using the same search fields as `search`. It snapshots every currently free, eligible window for every ensemble and solves the shared assignment as a whole: the plan first maximises the number of ensembles that receive a window, then maximises the summed recommendation score among plans of that size. One window is offered to at most one ensemble, and planning never holds a window. The response lists `assignments` and the `unassigned` ensembles that could not be placed.

A proposed plan carries a `version`. `submit-batch` re-runs the contract, revision, suitability, acoustic and occupancy checks against the slots as they are at submission time. If every assignment still holds, all reservations are inserted atomically in one transaction and the plan becomes `settled`; the generated commitments are named `<plan>-<position>`. If any intended window has been claimed at the counter or otherwise changed, nothing is held: the batch is re-planned from current availability, the version is incremented, and the response is `replan_required` with the fresh plan that the caller must confirm before submitting again. Submitting an older version is rejected.

Batch submission and counter reservations run concurrently under the same write transaction and the `one_night_slot` unique index, so the first transaction to reach a window wins and a window can never be double booked. Retrying a settled submission, with the same `Idempotency-Key` or a new one, returns the stored plan and never creates duplicate orders.
