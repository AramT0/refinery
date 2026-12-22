from project.scoring import analyze_issues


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

def test_issue_with_several_impacts_counts_once():
    # S8510 in the shop sample: HIGH reliability and HIGH maintainability.
    _, counts = analyze_issues([issue(impacts=[
        {"softwareQuality": "RELIABILITY", "severity": "HIGH"},
        {"softwareQuality": "MAINTAINABILITY", "severity": "HIGH"}
    ])])

    assert counts["HIGH"] == 1
    assert sum(counts.values()) == 1

def test_issue_counts_at_its_most_severe_impact():
    _, counts = analyze_issues([issue(impacts=[
        {"softwareQuality": "MAINTAINABILITY", "severity": "LOW"},
        {"softwareQuality": "SECURITY", "severity": "BLOCKER"},
        {"softwareQuality": "RELIABILITY", "severity": "MEDIUM"}
    ])])

    assert counts["BLOCKER"] == 1
    assert sum(counts.values()) == 1

def test_unknown_impact_next_to_a_known_one():
    _, counts = analyze_issues([issue(impacts=[{"severity": "NEW_LEVEL"}, {"severity": "LOW"}])])

    assert counts["LOW"] == 1
    assert sum(counts.values()) == 1

def test_report_keeps_every_impact():
    # Claude still sees every quality an issue affects.
    impacts = [{"softwareQuality": "RELIABILITY", "severity": "HIGH"},
               {"softwareQuality": "MAINTAINABILITY", "severity": "HIGH"}]
    reports, _ = analyze_issues([issue(impacts=impacts)])

    assert reports[0]["impacts"] == impacts

def test_file_score_with_several_impacts():
    from project.scoring import score_file

    weights = {"BLOCKER": 20, "HIGH": 10, "MEDIUM": 5, "LOW": 2, "INFO": 0}
    result = score_file([
        issue(impacts=[{"severity": "HIGH"}, {"severity": "HIGH"}]),
        issue(impacts=[{"severity": "MEDIUM"}])
    ], weights, 96)

    assert result["total_penalty"] == 15
    assert result["score"] == 85
