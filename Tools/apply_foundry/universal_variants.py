"""Validate named universal design snapshots before approval or publication."""

from pathlib import Path
from typing import Any, Dict, List

from .contracts import approval_records, artifact_set_hash, assert_artifacts_current, published_manifest, universal_profile, validate_universal_order
from .errors import ContractError
from .io import read_json
from .paths import infer_work_context, safe_path, slug, validate_portable_relative


def registered_designs(work: Path) -> List[Dict[str, Any]]:
    context = infer_work_context(work, universal=True)
    validate_universal_order(read_json(work / "Universalauftrag.json"), work)
    registry = read_json(safe_path(work / "Variantenregister.json", work, must_exist=True, kind="file"))
    entries = registry.get("varianten") if isinstance(registry, dict) else None
    if not isinstance(entries, list) or not 1 <= len(entries) <= 16:
        raise ContractError("Variantenregister benötigt 1 bis 16 eindeutige Designentwürfe.")
    result: List[Dict[str, Any]] = []
    seen = set()
    folders = set()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not entry["name"].strip():
            raise ContractError("Designvariante besitzt keinen Namen.")
        label = entry["name"].strip()
        relative = validate_portable_relative(entry.get("ordner"), "Design-Entwurfsordner")
        folder = safe_path(work / relative, work, must_exist=True, kind="dir")
        if folder.parent != work / "Entwuerfe":
            raise ContractError("Designentwurf muss unmittelbar unter Entwuerfe liegen.")
        target = safe_path(work.parent.parent / ("Universal--" + slug(label)), context.applications_root, kind="dir")
        key = target.name.casefold()
        if key in seen or folder.name.casefold() in folders:
            raise ContractError("Designvarianten besitzen kollidierende Namen oder Entwurfsordner.")
        seen.add(key)
        folders.add(folder.name.casefold())
        result.append({"name": label, "work": folder, "target": target})
    return result


def _prepared_design(work: Path, entry: Dict[str, Any]) -> Dict[str, Any]:
    folder = entry["work"]
    order = read_json(safe_path(folder / "Universalauftrag.json", folder, must_exist=True, kind="file"))
    validate_universal_order(order, work)
    report_path = safe_path(folder / "Universal-Finalisierungsbericht.json", folder, must_exist=True, kind="file")
    report = read_json(report_path)
    if not isinstance(report, dict) or report.get("schemaVersion") != 2 or report.get("status") != "bereit_zur_sichtpruefung":
        raise ContractError("Designentwurf hat keine vollständige technische Vorbereitung.")
    records = approval_records(report)
    assert_artifacts_current(records, folder)
    request = report.get("approvalRequest")
    # Snapshots retain the original prepared set's logical work paths;
    # their actual file bytes are independently verified above at folder.
    if (not isinstance(request, dict) or not request.get("approvalId")
            or not isinstance(report.get("order"), dict) or len(report.get("screenshots") or []) != 2
            or artifact_set_hash(records, work) != request.get("artifactSetSha256")):
        raise ContractError("Design-Artefaktsatz stimmt nicht mit seiner Vorbereitung überein.")
    return {**entry, "order": order, "report": report, "report_path": report_path}


def design_variants(work: Path) -> List[Dict[str, Any]]:
    variants = [_prepared_design(work, entry) for entry in registered_designs(work)]
    if len({item["report"]["approvalRequest"]["approvalId"] for item in variants}) != len(variants):
        raise ContractError("Jedes Design benötigt eine eigene Freigabe-ID.")
    return variants


def design_variant(work: Path, name: str, *, prepared: bool = True) -> Dict[str, Any]:
    matches = [item for item in registered_designs(work) if item["name"] == name]
    if len(matches) != 1:
        raise ContractError("Designname ist im aktuellen Variantenregister nicht eindeutig vorhanden.")
    return _prepared_design(work, matches[0]) if prepared else matches[0]


def published_design(target: Path, root: Path, direction: Any = None) -> Dict[str, Any]:
    manifest = published_manifest(target, root)
    name = manifest.get("designvariante")
    selected = manifest.get("fachrichtung")
    profile = universal_profile(selected)
    if (manifest.get("auftragsart") != "universal_lebenslauf" or not isinstance(name, str) or not name.strip()
            or target.name != "Universal--" + slug(name) or (direction is not None and direction != selected)
            or manifest.get("zielrollen") != list(profile["zielrollen"])):
        raise ContractError("Manifest passt nicht zur gewählten Universal-Designvariante.")
    paths = {item["path"] for item in manifest["files"]}
    html = [path for path in paths if path.startswith("Intern/Lebenslauf - ") and path.endswith(".html")]
    if len(html) != 1 or paths != {html[0], "Intern/Sichtfreigabe.json", "Versand/" + Path(html[0]).with_suffix(".pdf").name}:
        raise ContractError("Universal-Designvariante benötigt genau einen freigegebenen HTML-/PDF-Satz.")
    return manifest
