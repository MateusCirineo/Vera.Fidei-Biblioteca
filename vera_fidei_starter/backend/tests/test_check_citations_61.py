"""Offline CLI checks for the citation replay. No connection to the live catalog."""
import hashlib
import json
import subprocess
import sys

import pytest

from scripts import check_citations_61 as replay


def test_production_replay_does_not_require_modules_added_by_the_branch(tmp_path, monkeypatch):
    # The installed verifier may predate the split into integrity and page helpers.
    from types import SimpleNamespace
    seen = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setitem(sys.modules, "check_citations", SimpleNamespace(QUERIES=(), run=lambda: None))

    def installed(name):
        seen.append(name)
        return SimpleNamespace(__file__=tmp_path / (name.replace(".", "/") + ".py"))

    monkeypatch.setattr(replay.importlib, "import_module", installed)
    replay.run("prod", True, True, True)
    assert "services.verification_service" in seen
    assert "utils.author_detection" in seen
    assert "services.citation_integrity" not in seen and "services.citation_pages" not in seen


def test_controls_keep_the_previous_protocols_and_cross_the_two_commentators():
    previous = replay.additions(True, True)
    cases = replay.additions(True, True, controls=True)
    assert [29 + len(replay.additions(v, e)) for v, e in (
        (False, False), (True, False), (True, True)
    )] == [61, 72, 90]
    assert cases[:len(previous)] == previous
    assert len(cases) == len({case[0] for case in cases}) == 108 - 29
    assert len({(author, text) for _, author, text, _ in cases}) == len(cases)
    authors = {"Santo Agostinho", "São João Crisóstomo"}
    for phrase in ("não destrói a sua esperança", "Grande é o amor e mais forte que o fogo"):
        assert {a for _, a, q, _ in cases if phrase in q} >= authors


def run_cli(folder, *args):
    return subprocess.run(
        [sys.executable, "-B", replay.__file__, *args], cwd=folder,
        capture_output=True, text=True, encoding="utf-8",
    )


def write_run(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


@pytest.fixture
def results(tmp_path):
    ids = "R1 R2 S1 S2 N1 N2 C3 C4 C1 C2 E1 E2 EX1 EX2 T1 T2 T3 I1 I2 A1 A2 A3 A4 M1 M2 D1 D2 H1 H2".split()
    ids.extend(row[0] for row in replay.additions(True, True, controls=True))
    rows = [dict(id=k, status_code="NAO_ENCONTRADA", reference=None, author=None,
                 explanation="original", context_before="private") for k in ids]
    for mode in ("prod", "teste"):
        write_run(tmp_path / mode, rows)
    return rows


@pytest.mark.parametrize("length,flags", [(61, ()), (72, ("--variants",)), (90, ("--extended",))])
def test_prior_cli_summary_hashes_are_unchanged(tmp_path, results, length, flags):
    for mode in ("prod", "teste"):
        write_run(tmp_path / mode, results[:length])
    report = run_cli(tmp_path, *flags, "--summary", "1")
    assert report.returncode == 0, report.stderr
    rows = [[r["id"], r["status_code"], None, None, None] for r in results[:length]]
    payload = json.dumps([r + [None] for r in rows]) if flags else json.dumps(rows * 2) + "\n"
    digest = hashlib.sha256(payload.encode()).hexdigest()
    assert report.stdout.count(digest) == (2 if flags else 1)


def test_cli_keeps_status_digest_separate_from_explanation_changes(tmp_path, results):
    results[-1]["explanation"] = "novo diagnóstico"
    write_run(tmp_path / "teste", results)
    summary = run_cli(tmp_path, "--controls", "--summary", "6", "--size", "18")
    assert summary.returncode == 0, summary.stderr
    lines = summary.stdout.splitlines()
    assert lines[0].split()[-1] == lines[1].split()[-1]
    assert [line.split()[0] for line in lines[3:]] == [r["id"] for r in results[-18:]]

    report = run_cli(tmp_path, "--controls", "--explanations")
    assert report.returncode == 0, report.stderr
    prod, teste, changed = report.stdout.splitlines()
    assert prod.split()[-1] != teste.split()[-1]
    expected = [[r["id"], r["status_code"], None, None, None, None, r["explanation"]] for r in results]
    assert teste.split()[-1] == hashlib.sha256(json.dumps(expected).encode()).hexdigest()
    assert changed.split() == ["EXPLANATIONS", "1", results[-1]["id"]]
    assert all(word not in report.stdout for word in ("original", "novo", "private"))


@pytest.mark.parametrize("invalid", ["duplicate", "missing", "reordered"])
def test_explanation_report_rejects_incomplete_or_misaligned_runs(tmp_path, results, invalid):
    if invalid == "duplicate":
        results[-1] = results[-2]
    elif invalid == "missing":
        results.pop()
    else:
        results[-1], results[-2] = results[-2], results[-1]
    write_run(tmp_path / "teste", results)
    report = run_cli(tmp_path, "--controls", "--explanations")
    assert report.returncode != 0 and "108 distinct cases" in report.stderr
    assert not report.stdout
