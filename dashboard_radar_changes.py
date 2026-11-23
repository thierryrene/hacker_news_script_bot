"""Snapshots leves para comparar estados já observados no Radar."""

MAX_VERSIONS = 84


def append_version(previous, report):
    states = {
        s["id"]: {"status": s["status"], "sources": sorted({item["id"] for item in s["sources"]})}
        for s in report.get("signals", [])
    }
    versions = [v for v in previous if v["at"] < report["generated_at"]]
    return (versions + [{"at": report["generated_at"], "signals": states}])[-MAX_VERSIONS:]


def changes_since(versions, signals, since):
    base = next((v for v in reversed(versions) if v["at"] <= since), None)
    if base is None:
        return None
    changes = []
    for signal in signals:
        before = base["signals"].get(signal["id"])
        if before is None:
            changes.append({"id": signal["id"], "title": signal["title"], "new": True})
        else:
            new_sources = len({s["id"] for s in signal["sources"]} - set(before["sources"]))
            if new_sources or signal["status"] != before["status"]:
                changes.append({"id": signal["id"], "title": signal["title"],
                                "new_sources": new_sources, "previous_status": before["status"],
                                "status": signal["status"]})
    return changes
