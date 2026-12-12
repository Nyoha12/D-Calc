"""Read existing, independently anchored observations. Never import a solver."""
import argparse
import json
from pathlib import Path
import runpy
import sys

_api = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                          "didgeridoo_optimizer/pipeline/configuration_evidence.py"))
evaluate = _api["evaluate"]
digest = _api["digest"]


def _load(path):
    if not path.is_file() or path.stat().st_size > 1024**2:
        raise ValueError("JSON ordinaire de 1 Mio au maximum attendu")
    return _api["decode"](path.read_bytes())


def describe(report):
    labels = {"pass": "conforme", "fail": "non conforme", "unresolved": "indéterminé",
              "unsupported": "non pris en charge", "out_of_domain": "hors domaine",
              "contradictory_request": "demande contradictoire"}
    lines = ["Demande : " + report["request_sha256"],
             "Existence d’un candidat conforme : " + labels[report["status"]]]
    if report["status"] == "contradictory_request":
        return "\n".join(lines + [report["reason"]])
    for candidate in report["candidates"]:
        lines.append(candidate["candidate_or_assembly_id"] + " : " + labels[candidate["status"]])
        for cell in candidate["cells"]:
            lines.append("  " + cell["configuration_id"] + " / " + cell["scenario_id"] +
                         " : " + labels[cell["status"]])
            for row in cell["rows"]:
                item = row["selected"]
                detail = (f" ; marge {item['margin']:.6g} {item['margin_unit']}" if item else "")
                priority = "obligatoire" if row["hard"] else "facultatif"
                lines.append(f"    {row['requirement_id']} ({priority}) : {labels[row['status']]}{detail}")
    lines.append("Sélection unique : " + (report["selection"] or "indéterminée"))
    lines.append("Contrôle documentaire : la hauteur ne démontre ni l’accès au jeu ni le timbre.")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Conformité par configuration à partir de preuves acquises")
    parser.add_argument("--request", required=True, type=Path, help="demande figée JSON")
    parser.add_argument("--anchors", required=True, type=Path, help="ancrages de confiance JSON")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--diagnostic", action="store_true", help="détail des décisions et des preuves")
    modes.add_argument("--text", action="store_true", help="synthèse française au lieu du rapport JSON")
    args = parser.parse_args(argv)
    try:
        report = evaluate(_load(args.request), _load(args.anchors))
        if args.diagnostic:
            path = Path(__file__).resolve().with_name("configuration_diagnostic.py")
            output = runpy.run_path(str(path))["render_diagnostic"](report)
        else:
            output = describe(report) if args.text else json.dumps(report, ensure_ascii=False, allow_nan=False)
        if len(output.encode()) >= 8 * 1024**2:
            raise ValueError("rapport supérieur au budget de sortie")
        print(output)
        if report["status"] == "contradictory_request":
            return 2
        return 0 if report["status"] == "pass" else 1
    except _api["ERRORS"] as error:
        # Filesystem exceptions may include private archive paths.
        detail = "vérifier les documents, les ancrages et les budgets" if args.diagnostic else error
        print(f"Lecture refusée : {detail}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
