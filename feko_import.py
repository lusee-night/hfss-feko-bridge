"""Validate a bundle and run its import in installed CADFEKO."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from bridge import BridgeError, finite, read_json
from validate_bridge import compare_report, validate_bundle

ROOT = Path(__file__).resolve().parent
DEFAULT_CADFEKO = Path(r"C:\Program Files\Altair\2026.1\feko\bin\cadfeko.exe")


def lua_string(value):
    data = str(value).encode("utf-8")
    return '"' + "".join(chr(byte) if 32 <= byte <= 126 and byte not in (34, 92)
                         else f"\\{byte:03d}" for byte in data) + '"'


def launch(executable, manifest_path, out, tolerance, timeout):
    out.mkdir(parents=True, exist_ok=False)
    project = out / "converted.cfx"
    report = out / "import-report.json"
    options = {"manifest": manifest_path, "bundle": manifest_path.parent, "script_dir": ROOT,
               "output": project, "report": report}
    options = {key: str(path.as_posix()) for key, path in options.items()}
    job = out / "run-import.lua"
    with job.open("x", encoding="ascii", newline="\n") as handle:
        handle.write("bridge_job = {\n")
        for key, value in options.items():
            handle.write(f"    {key} = {lua_string(value)},\n")
        handle.write(f"    tolerance_metres = {tolerance!r},\n")
        handle.write("}\ndofile(" + lua_string((ROOT / "feko_import.lua").as_posix()) + ")\n")
    log = out / "cadfeko.log"
    with log.open("xb") as handle:
        process = subprocess.run([str(executable), "--non-interactive", "--run-script", str(job)],
                                 cwd=out, stdout=handle, stderr=subprocess.STDOUT, timeout=timeout)
    if not report.is_file():
        raise BridgeError(f"CADFEKO did not write an import report. Exit {process.returncode}. See {log}")
    result = read_json(report)
    if process.returncode or not project.is_file() or result["status"] != "saved":
        raise BridgeError(f"CADFEKO did not finish the import: {result.get('error', 'see log')}\nSee {log}")
    return project, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--out", type=Path, required=True, help="Fresh directory for CFX and import report")
    parser.add_argument("--cadfeko", type=Path, default=DEFAULT_CADFEKO)
    parser.add_argument("--allow-incomplete", action="store_true",
                        help="Save a review model even when the report lists unresolved source features")
    parser.add_argument("--tolerance-metres", type=float, default=1e-6)
    parser.add_argument("--timeout-seconds", type=int, default=600)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        manifest_path = args.manifest.resolve()
        manifest = validate_bundle(manifest_path)
        out = args.out.resolve()
        if out.exists() or not out.is_relative_to(ROOT) or out.is_relative_to(ROOT / "inputs"):
            raise BridgeError("Choose a fresh output directory inside the workspace and outside inputs.")
        if not finite(args.tolerance_metres) or args.tolerance_metres <= 0 or args.timeout_seconds <= 0:
            raise BridgeError("Tolerance and timeout must be positive")
        manual = [item for item in manifest["warnings"] if item["severity"] == "manual"]
        if args.dry_run:
            print(json.dumps({"exported_objects": sum(o["status"] == "exported" for o in manifest["objects"]),
                              "output": str(out), "manual_items": manual}, indent=2))
            return 2 if manual else 0
        if manual and not args.allow_incomplete:
            raise BridgeError("Bundle has manual items. Review the manifest or use --allow-incomplete for a CAD review model.")
        executable = args.cadfeko.resolve()
        if not executable.is_file():
            raise BridgeError(f"CADFEKO executable not found: {executable}")
        project, report = launch(executable, manifest_path, out, args.tolerance_metres, args.timeout_seconds)
        compare_report(manifest, report, args.tolerance_metres)
        print(f"Saved {project} and audited {len(report['poses'])} measured pose(s).")
        return 2 if manual else 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        print(f"Import stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
