from scoring import analyze_issues


def issue(**fields):
    return {"rule": "python:S1", "message": "m", "status": "OPEN", **fields}

def test_legacy_severity_is_scored():
    _, counts = analyze_issues([
        issue(severity="CRITICAL"),
        issue(severity="MINOR", impacts=[])
    ])

    assert counts["HIGH"] == 1
    assert counts["LOW"] == 1

def test_impacts_win_over_legacy_severity():
    _, counts = analyze_issues([issue(severity="BLOCKER", impacts=[{"severity": "LOW"}])])

    assert counts["LOW"] == 1
    assert counts["BLOCKER"] == 0

def test_unknown_severity_ignored():
    _, counts = analyze_issues([issue(impacts=[{"severity": "NEW_LEVEL"}])])

    assert sum(counts.values()) == 0
