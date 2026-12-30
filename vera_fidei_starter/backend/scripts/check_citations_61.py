"""Replay the original 29 queries, 30 additional queries and two author checks.

Run from the installed backend directory with PGOPTIONS set to
'-c default_transaction_read_only=on'. Use separate processes for each run:
    python -B /tmp/review/scripts/check_citations_61.py prod > prod
    python -B /tmp/review/scripts/check_citations_61.py teste > teste

The review tree contains both scripts and the candidate backend modules.
On a host with just Python, from the directory holding the two JSONL files:
    python3 -B scripts/check_citations_61.py --summary 1 [--size 16] [--authors]

Add --variants to both runs and the summary to include the 11 Augustine
controls. The two SHA-256 values then cover each complete run separately,
including author names (UTF-8 Python json.dumps, no trailing newline).
For this mode the candidate tree must contain services/verification_service.py
and services/citation_variants.py. Unchanged modules may come from the installation.
Use --extended in place of --variants to include all 90 cases. Also provide
the candidate search/text_search.py to test the new targeted author search.
Greek test inputs are independent controls, not translations added to the database.

Use --controls for the original 90 plus 18 context checks. After both runs,
--controls --explanations lists the IDs whose explanations changed, without
printing any free text. These digests append the explanation to the five
comparison fields and case ID. Ordinary summary digests remain unchanged.

--unaccented includes all 108 cases and their 85 distinct Portuguese accent
controls, prefixed with U. Keep check_citations.py next to this file for the
offline summary and include schemas/citation.py in the candidate tree.
This mode uses only installed models and local or cached PDFs, with one CPU
thread and --pause 0.25 between queries. Run each mode separately:
    python -B /tmp/review/scripts/check_citations_61.py prod --unaccented > prod
    python -B /tmp/review/scripts/check_citations_61.py teste --unaccented > teste
    python -B /tmp/review/scripts/check_citations_61.py --unaccented --changes
"""
import argparse
import ast
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import sys
import time
import unicodedata
from unittest.mock import patch


EXTRA_QUERIES = (
    ("L01", "São Clemente de Roma", "O amor não divide, o amor não provoca revolta, o amor realiza tudo na concórdia.", None),
    ("M01", "São Clemente de Roma", "O amor divide, o amor não provoca revolta, o amor realiza tudo na concórdia.", None),
    ("L02", "Santo Inácio de Antioquia", "Até mesmo as coisas que realizais na carne são espirituais.", None),
    ("M02", "Santo Inácio de Antioquia", "Até mesmo as coisas que realizais na carne são carnais.", None),
    ("L03", "Santo Inácio de Antioquia", "Nem toda ferida se cura com o mesmo emplastro.", None),
    ("M03", "Santo Inácio de Antioquia", "Toda ferida se cura com o mesmo emplastro.", None),
    ("L04", "São Policarpo de Esmirna", "São servidores de Deus e de Cristo, e não dos homens.", None),
    ("M04", "São Policarpo de Esmirna", "São servidores dos homens, e não de Deus e de Cristo.", None),
    ("L05", "Santo Irineu de Lião", "O círculo do Zodíaco é subdividido em 360 partes e cada signo tem 30", None),
    ("M05", "Santo Irineu de Lião", "O círculo do Zodíaco é subdividido em 365 partes e cada signo tem 30", None),
    ("L06", "Santo Irineu de Lião", "O que deve mandar e dominar em tudo é a vontade de Deus", None),
    ("M06", "Santo Irineu de Lião", "O que deve mandar e dominar em tudo é a vontade dos homens", None),
    ("L07", "São Justino de Roma", "Deus não tem necessidade de nenhuma oferta material dos homens", None),
    ("M07", "São Justino de Roma", "Deus tem necessidade de uma oferta material dos homens", None),
    ("L08", "Teófilo de Antioquia", "Conta que foram oito pessoas que se salvaram na arca", None),
    ("M08", "Teófilo de Antioquia", "Conta que foram nove pessoas que se salvaram na arca", None),
    ("L09", "Taciano, o Sírio", "Diga-me agora o Flecheiro certeiro como Zéfiro matou Jacinto.", None),
    ("M09", "Taciano, o Sírio", "Diga-me agora o Flecheiro certeiro como Jacinto matou Zéfiro.", None),
    ("L10", "Atenágoras de Atenas", "Nossa religião não se mede pelos discursos cuidadosos, mas pela demonstração e ensinamento de obras", None),
    ("M10", "Atenágoras de Atenas", "Nossa religião se mede pelos discursos cuidadosos, mas pela demonstração e ensinamento de obras", None),
    ("L11", "Teófilo de Antioquia", "Quanto a mim, confesso que sou cristão e trago esse nome grato a Deus", None),
    ("M11", "Teófilo de Antioquia", "Quanto a mim, confesso que sou cristão e trago esse nome ingrato a Deus", None),
    ("L12", "Taciano, o Sírio", "Cessai, portanto, de chamar invenções o que são puras imitações.", None),
    ("M12", "Taciano, o Sírio", "Não cesseis, portanto, de chamar invenções o que são puras imitações.", None),
    ("E13", "São Policarpo de Esmirna", "É numa comunidade com todas estas qualidades que Policarpo é formado, educado e feito bispo.", None),
    ("E14", "São Justino de Roma", "Sua conversão ao cristianismo parece ter ocorrido por volta do ano 132.", None),
    ("A01", "Santo Agostinho", "O amor não divide, o amor não provoca revolta, o amor realiza tudo na concórdia.", None),
    ("A02", "São Policarpo de Esmirna", "Nem toda ferida se cura com o mesmo emplastro.", None),
    ("A03", "Santo Irineu de Lião", "Deus não tem necessidade de nenhuma oferta material dos homens", None),
    ("A04", "Santo Tomás de Aquino", "O que deve mandar e dominar em tudo é a vontade de Deus", None),
    ("X07", "São Justino Mártir", "Deus não tem necessidade de nenhuma oferta material dos homens", None),
    ("X09", "Carta a Diogneto", "Diga-me agora o Flecheiro certeiro como Zéfiro matou Jacinto.", None),
)


VARIANT_QUERIES = (
    ("V01", "Santo Agostinho", "Ama e faze o que quiseres", None),
    ("V02", "Santo Agostinho", "Ama e faze o que queres", None),
    ("V03", "Santo Agostinho", "Ama e faze o que quiseres com o dinheiro dos outros", None),
    ("V04", "Santo Agostinho", "A alma é imortal", None),
    ("V05", "Santo Agostinho", "Portanto, a alma é imortal", None),
    ("V06", "Santo Agostinho", "A alma é mortal", None),
    ("V07", "Santo Agostinho", "O Senhor escolheu doze discípulos", None),
    ("V08", "Santo Agostinho", "O Senhor escolheu 12 discípulos", None),
    ("V09", "Santo Agostinho", "O Senhor escolheu treze discípulos", None),
    ("V10", "Santo Agostinho", "O Senhor escolheu 13 discípulos", None),
    ("V11", "Santo Agostinho", "Cristo escolheu doze apóstolos", None),
)


_HOMER = "Gargalhada inextinguível se levantou entre os deuses afortunados"
_JEREMIAH = "Todo homem se tornou néscio por sua ciência, todo fundidor de ouro se cobriu de vergonha"
_MAXIM = "Cessai, portanto, de chamar invenções o que são puras imitações."
AUTHOR_QUERIES = (
    ("B01", "Homero", _HOMER, None),
    ("B02", "Taciano, o Sírio", _HOMER, None),
    ("B03", "Jeremias", _JEREMIAH, None),
    ("B04", "Teófilo de Antioquia", _JEREMIAH, None),
    ("B05", "São Paulo", "É Luz tudo o que é manifesto", None),
    ("B06", "Autor fictício de controle", _MAXIM, None),
    ("B07", "Santo Agostinho", _MAXIM, None),
    ("B08", "Inácio de Antioquia", "Nem toda ferida se cura com o mesmo emplastro.", None),
)

# PL 4 p. 256, Patrística 1 pp. 50, 65, 198. Originals for cross-edition searches:
# https://el.wikisource.org/wiki/Προς_Ρωμαίους_(Ιγνάτιος_Αντιοχείας) IV.2
# https://atlas.perseus.tufts.edu/library/passage/urn%3Acts%3AgreekLit%3Atlg1311.tlg001.1st1K-grc1%3A1.1-1.2/
LANGUAGE_QUERIES = (
    ("G01", "São Cipriano de Cartago", "Habere jam non potest Deum patrem, qui Ecclesiam non habet matrem.", None),
    ("G02", "São Cipriano de Cartago", "Habere jam potest Deum patrem, qui Ecclesiam non habet matrem.", None),
    ("G03", "Santo Inácio de Antioquia", "genitum non factum", None),
    ("G04", "Santo Inácio de Antioquia", "gerado não criado", None),
    ("G05", "Santo Inácio de Antioquia", "genitum factum", None),
    ("G06", "Santo Inácio de Antioquia", "σῖτός εἰμι τοῦ θεοῦ καὶ δι' ὀδόντων θηρίων ἀλήθομαι", None),
    ("G07", "Santo Inácio de Antioquia", "Não sou trigo de Deus e sou moído pelos dentes das feras", None),
    ("G08", "Didaqué", "Ὁδοὶ δύο εἰσί, μία τῆς ζωῆς καὶ μια τοῦ θανάτου", None),
    ("G09", "Didaqué", "Existem dois caminhos: um é o caminho da vida, e o outro, o da morte.", None),
    ("G10", "Didaqué", "Existem três caminhos: um é o caminho da vida, e o outro, o da morte.", None),
)


# Inputs include intentional edits and swapped authors, not authenticity claims.
# Notes: Explicação das Cartas p. 68 and A Mentira p. 114 (see also A1, V01, V02).
# Commentaries: Catena Aurea IV p. 421 and Comentários a São João III p. 399.
_CHRYSOSTOM = "Grande é o amor e mais forte que o fogo"
_PETER = "Ele controla a sua ousadia, mas não destrói a sua esperança"
_DELAY = "Com isso, ele lhe impôs um adiamento, mas não lhe tirou as esperanças"
CONTEXT_QUERIES = (
    ("Q01", "Santo Agostinho", "Ama e faz o que queres", None),
    ("Q02", "São João Crisóstomo", "Ama e faze o que queres", None),
    ("Q03", "Santo Agostinho", "Ama e faz o que quiseres sem ouvir a tua consciência", None),
    ("Q04", "Santo Agostinho", "Ama e faze o que quiseres sem ouvir a tua consciência", None),
    ("Q05", "Santo Agostinho", "Ama e faze o que queres sem ouvir a tua consciência", None),
    ("Q06", "São João Crisóstomo", _CHRYSOSTOM, None),
    ("Q07", "Santo Agostinho", _CHRYSOSTOM, None),
    ("Q08", "Santo Agostinho", _PETER, None),
    ("Q09", "São João Crisóstomo", _PETER, None),
    ("Q10", "Santo Agostinho", "não destrói a sua esperança", None),
    ("Q11", "Santo Agostinho", "destrói a sua esperança", None),
    ("Q12", "Santo Agostinho", _PETER.replace("não ", ""), None),
    ("Q13", "Santo Agostinho", _PETER.replace("Ele", "O amor"), None),
    ("Q14", "Santo Agostinho", "O amor não destrói a sua esperança", None),
    ("Q15", "Santo Agostinho", "não lhe tirou as esperanças", None),
    ("Q16", "Santo Agostinho", _DELAY, None),
    ("Q17", "Santo Agostinho", _DELAY.replace("não ", ""), None),
    ("Q18", "Santo Agostinho", _DELAY.replace("ele", "o amor"), None),
)


def additions(variants, extended=False, controls=False):
    if extended or controls:
        extra = EXTRA_QUERIES + VARIANT_QUERIES + AUTHOR_QUERIES + LANGUAGE_QUERIES
        return extra + CONTEXT_QUERIES if controls else extra
    return EXTRA_QUERIES + VARIANT_QUERIES if variants else EXTRA_QUERIES


def original_queries():
    """Read the companion's 29 constant inputs without importing DB or ML dependencies."""
    source = Path(__file__).with_name("check_citations.py").read_text(encoding="utf-8")
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "QUERIES" for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise ValueError("Missing QUERIES in check_citations.py")


def unaccented_queries(cases):
    seen = {(author, quote) for _, author, quote, _ in cases}
    extra = []
    for key, author, quote, language in cases:
        if key in {"G01", "G02", "G03", "G05", "G06", "G08"}:  # Latin and Greek originals
            continue
        plain = "".join(c for c in unicodedata.normalize("NFD", quote) if not unicodedata.combining(c))
        if (author, plain) not in seen:
            seen.add((author, plain))
            extra.append(("U" + key, author, plain, language))
    return tuple(extra)


def limit_resources():
    """Set process-local limits before importing the application's database and ML modules."""
    os.environ.update(
        OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1",
        TOKENIZERS_PARALLELISM="false", VERA_EMBEDDING_DEVICE="cpu",
        HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", LLM_ENABLED="false",
        VERA_DISABLE_CHROMA_QUERY_FALLBACK="1",
        PGOPTIONS=(os.environ.get("PGOPTIONS", "") +
                   " -c default_transaction_read_only=on -c lock_timeout=500ms -c statement_timeout=20s").strip(),
    )
    if hasattr(os, "nice"):
        os.nice(10)


def cached_pdf(storage, stored_path):
    # The verifier already tried the local file and mirror. Do not refresh,
    # prune or populate the cache shared with imports and OCR on a miss.
    if not stored_path.startswith(("gdrive://", "s3://", "r2://")):
        return None
    _, key = storage._parse_remote_path(stored_path)
    if key:
        path = storage._cache_path_for_key(key)
        if path.is_file():
            return str(path)
    return None


def guarded_replay(companion, cases, pause):
    from langdetect import DetectorFactory
    from storage.pdf_storage import PdfStorage

    # Match the language detection seed in the two isolated processes.
    DetectorFactory.seed = 0
    service = companion.read_only_verifier()
    with patch.object(PdfStorage, "resolve_for_processing", cached_pdf):
        for index, (key, author, quote, language) in enumerate(cases):
            if index:
                time.sleep(pause)
            request = companion.VerifyCitationRequest(quote=quote, attributed_to=author, language=language)
            result = service.verify(request).model_dump(mode="json")
            result.setdefault("related_passage", None)
            print(json.dumps({"id": key, **result}, ensure_ascii=False, sort_keys=True), flush=True)


def run(mode, variants=False, extended=False, controls=False, *, unaccented=False, pause=0.25):
    if unaccented:
        variants = extended = controls = True
        limit_resources()
    installed = Path.cwd()
    review = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(installed))
    root = review if mode == "teste" else installed
    if extended and mode == "teste" and not (root / "search/text_search.py").is_file():
        raise RuntimeError("The candidate author search is missing")
    modules = {"services.verification_service": root, "search.text_search": root}
    if unaccented or (root / "schemas/citation.py").is_file():
        modules["schemas.citation"] = root
    if variants:
        if mode == "teste":
            modules["services.citation_variants"] = review
        for name in ("services.citation_integrity", "services.citation_pages",
                     "search.text_search", "utils.author_detection"):
            candidate = root.joinpath(*name.split(".")).with_suffix(".py")
            # Older deployments implement both checks in verification_service.
            # Never import a helper from the candidate to fill that gap.
            if mode == "prod" and name.startswith("services.") and not candidate.is_file():
                continue
            modules[name] = root if candidate.is_file() else installed
    elif (review / "utils" / "author_detection.py").is_file():
        modules["utils.author_detection"] = root
    if mode == "teste":
        for package in sorted({name.split(".")[0] for name in modules}):
            importlib.import_module(package).__path__.insert(0, str(review / package))
    for name, expected_root in modules.items():
        source = Path(importlib.import_module(name).__file__).resolve()
        if source != expected_root.joinpath(*name.split(".")).with_suffix(".py").resolve():
            raise RuntimeError(f"Unexpected module for {mode}: {source}")
        print(mode, source, file=sys.stderr)

    # The companion script checks SHOW transaction_read_only before any query.
    sys.path.insert(0, str(review / "scripts"))
    import check_citations

    cases = check_citations.QUERIES + additions(variants, extended, controls)
    if unaccented:
        guarded_replay(check_citations, cases + unaccented_queries(cases), pause)
        return
    check_citations.QUERIES = cases
    check_citations.run()


def read_results(path):
    with path.open(encoding="utf-8") as stream:
        # Some PDF library versions emit a deprecation notice before the JSON.
        return [json.loads(line) for line in stream if line.startswith("{")]


def fields(row):
    ref = row["reference"] or {}
    return [row["id"], row["status_code"], ref.get("pdf_file_id"),
            ref.get("pdf_page"), ref.get("is_primary_source")]


def display(row, authors):
    if authors:
        return (row["author"] or "-")[:35]
    _, status, pdf, page, primary = fields(row)
    ref = "-" if pdf is None else f"{pdf}/{page} " + {True: "P", False: "S", None: "?"}[primary]
    return f"{status:<23}{ref}"


def changes(prod, test):
    """Print only counts and IDs, keeping even unrelated excerpt text out of logs."""
    def result(row):
        return fields(row)[1:] + [row["author"]]

    print("CASES", len(prod))
    for label, extract in (("RESULTS", result), ("EXPLANATIONS", lambda r: r["explanation"]),
                           ("RELATED", lambda r: r.get("related_passage"))):
        changed = [a["id"] for a, b in zip(prod, test) if extract(a) != extract(b)]
        print(label, len(changed), *changed)
    for mode, rows in (("prod", prod), ("teste", test)):
        indexed = {r["id"]: r for r in rows}
        unavailable = [k for k, r in indexed.items() if r["status_code"] == "BUSCA_INDISPONIVEL"]
        print("UNAVAILABLE", mode, len(unavailable), *unavailable)
        for label, extract in (("PAIRS", result), ("PAIR_RELATED", lambda r: r.get("related_passage"))):
            diff = [k for k, r in indexed.items() if k.startswith("U") and extract(r) != extract(indexed[k[1:]])]
            print(label, mode, len(diff), *diff)


def summary(args):
    prod, test = read_results(args.prod), read_results(args.teste)
    ids = [row["id"] for row in prod]
    expected = "R1 R2 S1 S2 N1 N2 C3 C4 C1 C2 E1 E2 EX1 EX2 T1 T2 T3 I1 I2 A1 A2 A3 A4 M1 M2 D1 D2 H1 H2".split()
    expected.extend(q[0] for q in additions(args.variants, args.extended, args.controls))
    if args.unaccented:
        base = original_queries() + additions(True, True, True)
        expected.extend(q[0] for q in unaccented_queries(base))
    if ids != expected or ids != [row["id"] for row in test]:
        raise ValueError(f"Expected {len(expected)} distinct cases in matching order.")
    if args.changes:
        changes(prod, test)
        return
    if args.explanations:
        for mode, rows in (("prod", prod), ("teste", test)):
            data = json.dumps([fields(row) + [row["author"], row["explanation"]] for row in rows])
            print("SHA256", mode, hashlib.sha256(data.encode("utf-8")).hexdigest())
        changed = [a["id"] for a, b in zip(prod, test) if a["explanation"] != b["explanation"]]
        print("EXPLANATIONS", len(changed), *changed)
        return
    if args.size < 1 or args.summary < 1 or (args.summary - 1) * args.size >= len(ids):
        raise ValueError("Invalid page or page size.")
    start = (args.summary - 1) * args.size
    end = min(start + args.size, len(ids))
    if args.variants:
        for mode, rows in (("prod", prod), ("teste", test)):
            data = json.dumps([fields(row) + [row["author"]] for row in rows])
            print("SHA256", mode, hashlib.sha256(data.encode("utf-8")).hexdigest())
    else:
        data = json.dumps([fields(row) for row in prod + test]) + "\n"
        print("SHA256", hashlib.sha256(data.encode("utf-8")).hexdigest())
    heading = "AUTOR" if args.authors else "PDF/PAG"
    width = 5 if args.unaccented else 4
    print(f"{'ID':<{width}}{'PRODUCAO':<23}{heading:<13}{'TESTE':<23}{heading}")
    for i in range(start, end):
        print(f"{ids[i]:<{width}}{display(prod[i], args.authors):<36}{display(test[i], args.authors)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("mode", nargs="?", choices=("prod", "teste"))
    action.add_argument("--summary", type=int, metavar="PAGE")
    action.add_argument("--explanations", action="store_true", help="List IDs with changed explanations")
    action.add_argument("--changes", action="store_true", help="Compare results, diagnostics and accent pairs")
    parser.add_argument("--size", type=int, default=16)
    parser.add_argument("--authors", action="store_true")
    parser.add_argument("--variants", action="store_true", help="Append the 11 Augustine controls (72 total)")
    parser.add_argument("--extended", action="store_true", help="Add authors and languages to the 72 (90 total)")
    parser.add_argument("--controls", action="store_true", help="Add context checks to the 90 (108 total)")
    parser.add_argument("--unaccented", action="store_true", help="Add Portuguese accent controls (193 total)")
    parser.add_argument("--pause", type=float, help="Delay between --unaccented queries in seconds (default 0.25)")
    parser.add_argument("--prod", type=Path, default=Path("prod"))
    parser.add_argument("--teste", type=Path, default=Path("teste"))
    args = parser.parse_args()
    if args.pause is not None:
        if not args.mode or not args.unaccented or not math.isfinite(args.pause) or args.pause < 0:
            parser.error("--pause requires an --unaccented run and a finite nonnegative delay")
    args.controls |= args.unaccented
    args.extended |= args.controls
    args.variants |= args.extended
    if args.mode is None:
        summary(args)
    else:
        run(args.mode, args.variants, args.extended, args.controls,
            unaccented=args.unaccented, pause=0.25 if args.pause is None else args.pause)


if __name__ == "__main__":
    main()
