"""Offline CLI checks for the citation replay. No connection to the live catalog."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import check_citations_61 as replay


def test_production_replay_does_not_require_modules_added_by_the_branch(tmp_path, monkeypatch):
    # The installed verifier may predate the split into integrity and page helpers.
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


def test_unaccented_queries_keep_the_originals_and_only_add_new_portuguese_spellings():
    base = replay.original_queries() + replay.additions(True, True, True)
    variants = replay.unaccented_queries(base)
    assert len(base) == 108 and len(variants) == 85
    assert len({(author, quote) for _, author, quote, _ in base + variants}) == 193
    rows = {k: (a, q, lang) for k, a, q, lang in variants}
    assert rows["UH1"] == ("Santo Agostinho", "O amor nao destroi a esperanca", None)
    assert rows["UH2"][1] == "Destroi a esperanca"
    assert rows["UEX1"][2] == "Português"
    assert rows["UG07"][0] == "Santo Inácio de Antioquia"
    assert not ({"UA2", "UV03", "UG01", "UG06", "UG08"} & rows.keys())
    assert replay.unaccented_queries((
        ("G01", "A", "Dīlige", None), ("G06", "A", "σῖτός", None),
        ("a", "A", "Não", None), ("b", "A", "Nao", None),
        ("c", "B", "Não", None), ("d", "B", "Não", None),
    )) == (("Uc", "B", "Nao", None),)


def test_changes_report_compares_diagnostics_and_paired_variants_without_disclosing_text(tmp_path, results):
    base = replay.original_queries() + replay.additions(True, True, True)
    results.extend(dict(results[0], id=k) for k, *_ in replay.unaccented_queries(base))
    write_run(tmp_path / "prod", results)
    rows = {row["id"]: row for row in results}
    related = dict(kind="context", work="private", pdf_file_id=4072, pdf_page=421, excerpt="private")
    rows["H1"].update(related_passage=related)
    rows["UH1"].update(related_passage=related, explanation="changed analysis")
    rows["UH2"].update(status_code="TEXTO_DIVERGENTE")
    write_run(tmp_path / "teste", results)
    summary = run_cli(tmp_path, "--unaccented", "--changes")
    assert summary.returncode == 0, summary.stderr
    assert "CASES 193" in summary.stdout
    assert "RESULTS 1 UH2" in summary.stdout
    assert "EXPLANATIONS 1 UH1" in summary.stdout
    assert "RELATED 2 H1 UH1" in summary.stdout
    assert "PAIRS teste 1 UH2" in summary.stdout
    assert "private" not in summary.stdout and "changed analysis" not in summary.stdout
    write_run(tmp_path / "teste", results[:-1])
    bad = run_cli(tmp_path, "--unaccented", "--changes")
    assert bad.returncode and "193 distinct cases" in bad.stderr


def test_replay_only_uses_cached_remote_pdfs_and_keeps_related_fields(tmp_path, monkeypatch, capsys):
    class Storage:
        def _parse_remote_path(self, path):
            return None, path.split("://")[1]

        def _cache_path_for_key(self, key):
            return tmp_path / key

        def resolve_for_processing(self, path):
            pytest.fail("a cache miss must not trigger a download")

    monkeypatch.setitem(sys.modules, "storage.pdf_storage", SimpleNamespace(PdfStorage=Storage))
    cache = tmp_path / "existing"
    cache.write_bytes(b"cached")
    modified = cache.stat().st_mtime_ns
    storage = Storage()
    original_resolver = Storage.resolve_for_processing
    related = dict(kind="partial", excerpt="Ama", pdf_file_id=3990, pdf_page=68, work="Cartas")

    def verify(req):
        assert storage.resolve_for_processing("missing.pdf") is None
        assert storage.resolve_for_processing("gdrive://missing") is None
        assert storage.resolve_for_processing("gdrive://existing") == str(cache)
        return SimpleNamespace(model_dump=lambda mode: {"related_passage": related} if req.quote == "new" else {})

    companion = SimpleNamespace(read_only_verifier=lambda: SimpleNamespace(verify=verify),
                                VerifyCitationRequest=SimpleNamespace)
    sleep = Mock()
    monkeypatch.setattr(replay.time, "sleep", sleep)
    replay.guarded_replay(companion, [("a", "Agostinho", "old", None), ("b", "Agostinho", "new", None)], .2)
    first, second = map(json.loads, capsys.readouterr().out.splitlines())
    assert first["related_passage"] is None and second["related_passage"] == related
    assert Storage.resolve_for_processing is original_resolver
    assert cache.stat().st_mtime_ns == modified
    sleep.assert_called_once_with(.2)


def test_unaccented_mode_requires_candidate_schema_and_replays_distinct_cases(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setattr(replay, "limit_resources", Mock())
    run = Mock()
    monkeypatch.setattr(replay, "guarded_replay", run)
    companion = SimpleNamespace(QUERIES=replay.original_queries())
    monkeypatch.setitem(sys.modules, "check_citations", companion)
    candidate = Path(replay.__file__).resolve().parent.parent

    def module(name):
        return SimpleNamespace(__file__=candidate / (name.replace(".", "/") + ".py"), __path__=[])

    monkeypatch.setattr(replay.importlib, "import_module", module)
    replay.run("teste", unaccented=True, pause=0.25)
    obj, cases, pause = run.call_args.args
    assert obj is companion and len(cases) == 193 and pause == 0.25
    assert len(companion.QUERIES) == 29
    monkeypatch.setattr(replay.importlib, "import_module", lambda n: (
        SimpleNamespace(__file__=tmp_path / "schemas/citation.py") if n == "schemas.citation" else module(n)
    ))
    with pytest.raises(RuntimeError, match="Unexpected module"):
        replay.run("teste", unaccented=True)
    run.assert_called_once()


def test_guards_are_set_before_imports_and_keep_existing_database_options(monkeypatch):
    env = {"PGOPTIONS": "-c application_name=review"}
    monkeypatch.setattr(replay.os, "environ", env)
    monkeypatch.setattr(replay.os, "nice", Mock(), raising=False)
    replay.limit_resources()
    assert "application_name=review" in env["PGOPTIONS"]
    assert "default_transaction_read_only=on" in env["PGOPTIONS"]
    assert "lock_timeout=" in env["PGOPTIONS"] and "statement_timeout=" in env["PGOPTIONS"]
    assert env["LLM_ENABLED"] == "false" and env["HF_HUB_OFFLINE"] == "1"
    assert env["VERA_DISABLE_CHROMA_QUERY_FALLBACK"] == env["OMP_NUM_THREADS"] == "1"
