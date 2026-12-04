"""Plan and settle rehearsal batches for several ensembles together.

A plan considers every free window matching each ensemble's search need and
solves the shared assignment so that as many ensembles as possible receive a
window, and ties are broken by the highest total recommendation score.
Planning never claims a window.  Submission re-validates the whole plan
against the slots as they are at that moment; if the counter desk or another
batch has taken a window, the batch is re-planned from current availability
and the caller must confirm the new version.
"""
from runtime.errors import BusinessError
from domain import contracts, input_fields as parse, matching, reservations, rooms, suggestions

MAX_BANDS = 15
SEARCH_FIELDS = ("day", "starts", "ends", "group_size", "minimum_duration", "district")


def need_from_band(body, position):
    if not isinstance(body, dict):
        raise BusinessError(f"Ensemble {position + 1} must be an object", 400)
    try:
        need = suggestions.Need.read({field: body[field] for field in SEARCH_FIELDS})
        group_name = parse.words(body["group_name"], "ensemble name", maximum=70)
    except KeyError as missing:
        raise BusinessError(f"Ensemble {position + 1} is missing {missing.args[0]}", 400) from None
    return need, group_name


def need_from_result(row):
    return suggestions.Need(
        row["day"], row["lower_minute"], row["upper_minute"], row["group_size"],
        row["minimum_duration"], row["district"], 15,
    )


def build_options(conn, needs, contract):
    """Enumerate candidates, snapshot each search, and feed the assignment."""
    band_rows, options = [], {}
    for position, (need, group_name) in enumerate(needs):
        candidates, _fallback = suggestions.bookable_windows(conn, need, contract)
        result_id = conn.execute(
            "INSERT INTO availability_results(day,group_size,district,lower_minute,upper_minute,minimum_duration,contract,epoch)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (need.day, need.group_size, need.district, need.starts, need.ends, need.minimum_duration,
             contract["name"], contract["epoch"]),
        ).lastrowid
        conn.executemany(
            "INSERT INTO availability_choices VALUES(?,?,?,?,?,?)",
            [(result_id, item["opening"], item["score"], slot["revision"],
              slot["room_revision"], item["reading"]) for item, slot in candidates],
        )
        band_rows.append({"position": position, "group_name": group_name, "result": result_id,
                          "candidates": candidates})
        options[position] = [(item["opening"], item["score"]) for item, _slot in candidates]
    assignments, total_score = matching.best_assignment(options)
    return band_rows, assignments, total_score


def save_plan(conn, reference, contract, band_rows, assignments, total_score):
    conn.execute(
        "INSERT INTO batch_plans(reference,version,state,contract,epoch,total_score)"
        " VALUES(?,1,'proposed',?,?,?)",
        (reference, contract["name"], contract["epoch"], total_score),
    )
    conn.executemany(
        "INSERT INTO batch_bands(plan,position,group_name,result) VALUES(?,?,?,?)",
        [(reference, row["position"], row["group_name"], row["result"]) for row in band_rows],
    )
    chosen = {position: (opening, score) for position, opening, score in assignments}
    rows = []
    for row in band_rows:
        if row["position"] not in chosen:
            continue
        opening, score = chosen[row["position"]]
        item, slot = next((item, slot) for item, slot in row["candidates"] if item["opening"] == opening)
        rows.append((reference, 1, row["position"], opening, score,
                     slot["revision"], slot["room_revision"], item["reading"]))
    conn.executemany(
        "INSERT INTO batch_assignments(plan,version,position,opening,score,opening_revision,room_revision,reading)"
        " VALUES(?,?,?,?,?,?,?,?)",
        rows,
    )


def get_plan(conn, reference):
    row = conn.execute("SELECT * FROM batch_plans WHERE reference=?", (reference,)).fetchone()
    return parse.require_row(row, "Batch plan")


def serialize(conn, plan):
    bands = conn.execute(
        "SELECT position,group_name,result FROM batch_bands WHERE plan=? ORDER BY position",
        (plan["reference"],),
    ).fetchall()
    assignments = conn.execute(
        "SELECT a.position,b.group_name,a.opening,a.score,a.commitment "
        "FROM batch_assignments a JOIN batch_bands b ON b.plan=a.plan AND b.position=a.position "
        "WHERE a.plan=? AND a.version=? ORDER BY a.position",
        (plan["reference"], plan["version"]),
    ).fetchall()
    placed = {row["position"] for row in assignments}
    return {
        "plan": plan["reference"],
        "version": plan["version"],
        "state": plan["state"],
        "contract": plan["contract"],
        "epoch": plan["epoch"],
        "total_score": plan["total_score"],
        "assignments": [dict(row) for row in assignments],
        "unassigned": [{"position": row["position"], "group_name": row["group_name"], "result": row["result"]}
                       for row in bands if row["position"] not in placed],
    }


def plan_batch(conn, body, _role):
    reference = parse.identifier(body["plan"], "batch plan")
    bands = body.get("bands")
    if not isinstance(bands, list) or not 1 <= len(bands) <= MAX_BANDS:
        raise BusinessError(f"A batch must contain between 1 and {MAX_BANDS} ensembles", 400)
    if conn.execute("SELECT 1 FROM batch_plans WHERE reference=?", (reference,)).fetchone():
        raise BusinessError("This batch plan reference has already been used")
    needs = [need_from_band(band, position) for position, band in enumerate(bands)]
    contract = contracts.active(conn)
    band_rows, assignments, total_score = build_options(conn, needs, contract)
    save_plan(conn, reference, contract, band_rows, assignments, total_score)
    return serialize(conn, get_plan(conn, reference))


def replan(conn, plan):
    contract = contracts.active(conn)
    bands = conn.execute(
        "SELECT position,group_name,result FROM batch_bands WHERE plan=? ORDER BY position",
        (plan["reference"],),
    ).fetchall()
    needs = []
    for band in bands:
        result = suggestions.recorded(conn, band["result"])
        needs.append((need_from_result(result), band["group_name"]))
    band_rows, assignments, total_score = build_options(conn, needs, contract)
    version = plan["version"] + 1
    chosen = {position: (opening, score) for position, opening, score in assignments}
    rows = []
    for row in band_rows:
        if row["position"] not in chosen:
            continue
        opening, score = chosen[row["position"]]
        item, slot = next((item, slot) for item, slot in row["candidates"] if item["opening"] == opening)
        rows.append((plan["reference"], version, row["position"], opening, score,
                     slot["revision"], slot["room_revision"], item["reading"]))
    conn.executemany(
        "INSERT INTO batch_assignments(plan,version,position,opening,score,opening_revision,room_revision,reading)"
        " VALUES(?,?,?,?,?,?,?,?)",
        rows,
    )
    conn.execute(
        "UPDATE batch_plans SET version=?,state='proposed',contract=?,epoch=?,total_score=? WHERE reference=?",
        (version, contract["name"], contract["epoch"], total_score, plan["reference"]),
    )
    return get_plan(conn, plan["reference"])


def assignment_still_valid(conn, plan, entry):
    result = suggestions.recorded(conn, entry["result"])
    choice = conn.execute(
        "SELECT * FROM batch_assignments WHERE plan=? AND version=? AND position=?",
        (plan["reference"], plan["version"], entry["position"]),
    ).fetchone()
    slot = rooms.opening(conn, choice["opening"])
    active = contracts.active(conn)
    if (active["name"], active["epoch"]) != (result["contract"], result["epoch"]):
        raise BusinessError("Feature contract changed; search again")
    if slot["revision"] != choice["opening_revision"] or slot["room_revision"] != choice["room_revision"]:
        raise BusinessError("Opening or room revision changed; search again")
    need = need_from_result(result)
    if not suggestions.suitable(slot, need):
        raise BusinessError("Opening no longer fits the selected rehearsal")
    feature = contracts.assessment(conn, active, slot["room"], result["day"])
    if feature["state"] != "eligible" or feature.get("reading") != choice["reading"]:
        raise BusinessError("Acoustic evidence changed; search again")
    if suggestions.occupied(conn, slot["code"]):
        raise BusinessError("This window has already been claimed by a rehearsal")


def submit(conn, body, actor):
    reference = parse.identifier(body["plan"], "batch plan")
    plan = get_plan(conn, reference)
    if plan["state"] == "settled":
        return {"status": "settled", **serialize(conn, plan)}
    version = parse.whole(body["version"], "plan version", 1, 10**9)
    if version != plan["version"]:
        raise BusinessError("A newer plan version exists; inspect the batch and confirm it")
    entries = conn.execute(
        "SELECT a.position,a.opening,b.group_name,b.result FROM batch_assignments a "
        "JOIN batch_bands b ON b.plan=a.plan AND b.position=a.position "
        "WHERE a.plan=? AND a.version=? ORDER BY a.position",
        (reference, plan["version"]),
    ).fetchall()
    try:
        for entry in entries:
            assignment_still_valid(conn, plan, entry)
    except BusinessError as drift:
        refreshed = replan(conn, plan)
        return {"status": "replan_required", "reason": str(drift), **serialize(conn, refreshed)}
    for entry in entries:
        commitment_ref = f"{reference}-{entry['position'] + 1:02d}"
        reservations.insert_hold(
            conn, commitment_ref, entry["result"], entry["opening"], entry["group_name"], actor,
        )
        conn.execute(
            "UPDATE batch_assignments SET commitment=? WHERE plan=? AND version=? AND position=?",
            (commitment_ref, reference, plan["version"], entry["position"]),
        )
    conn.execute(
        "UPDATE batch_plans SET state='settled',settled_version=? WHERE reference=? AND version=?",
        (plan["version"], reference, plan["version"]),
    )
    return {"status": "settled", **serialize(conn, get_plan(conn, reference))}


def inspect(conn, body, _role):
    return serialize(conn, get_plan(conn, parse.identifier(body["plan"], "batch plan")))
