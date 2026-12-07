"""Synthetic approval, publication and cleanup contracts for CV design variants."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from Tests.Python.test_linux_core_contracts import SyntheticProject
from Tools.apply_foundry.commands_core import _resolve_universal_input, handle_freigabe, handle_universal_neu, handle_universal_status
from Tools.apply_foundry.commands_browser import _publish_design_variants, _universal_paths
from Tools.apply_foundry.contracts import approval_records, artifact_set_hash, published_manifest
from Tools.apply_foundry.errors import ContractError, UnsafePathError
from Tools.apply_foundry.io import artifact_record, read_json, sha256_file, write_atomic_json, write_atomic_text
from Tools.apply_foundry.universal_variants import design_variants


class DesignVariantTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = SyntheticProject(Path(temporary.name))
        handle_universal_neu(self.project.context, {
            "datum": "2026-08-23", "fachrichtung": "systemadministration",
            "bewerbungen_root": self.project.applications,
        })
        self.work = self.project.applications / "_Universal-Lebenslauf/_Arbeitsdateien/2026-08-23--Systemadministration"
        order = read_json(self.work / "Universalauftrag.json")
        entries = []
        for i, name in enumerate(("Ocean", "Violet"), 1):
            base = self.work / "Entwuerfe" / name
            write_atomic_json(base / "Universalauftrag.json", order)
            for suffix in ("html", "pdf"):
                write_atomic_text(base / "Kandidat" / ("Lebenslauf - Person.Test." + suffix), "Synthetischer Designinhalt " + name)
            write_atomic_json(base / "Layoutcheck/Layoutcheck-Bericht.json", {"runtime": {"synthetic": True}})
            for page in (1, 2):
                write_atomic_text(base / "Layoutcheck" / (str(page) + ".png"), "Synthetischer Screenshotvertrag")
            report = {
                "schemaVersion": 2, "status": "bereit_zur_sichtpruefung", "workId": self.work.name,
                "sources": order["sourceInputs"], "personalReview": "png_sichtpruefung", "layoutWarnings": [],
                "order": artifact_record(base / "Universalauftrag.json", base),
                "candidate": [artifact_record(p, base) for p in (base / "Kandidat").iterdir()],
                "screenshots": [artifact_record(p, base) for p in (base / "Layoutcheck").glob("*.png")],
                "reports": [artifact_record(base / "Layoutcheck/Layoutcheck-Bericht.json", base)],
            }
            report["approvalRequest"] = {"approvalId": "FR-%012X" % i,
                                         "artifactSetSha256": artifact_set_hash(approval_records(report), self.work)}
            write_atomic_json(base / "Universal-Finalisierungsbericht.json", report)
            entries.append({"name": name, "ordner": "Entwuerfe/" + name})
        write_atomic_json(self.work / "Variantenregister.json", {"varianten": entries})
        self.paths = _universal_paths(self.work, {})
        self.classic = self.paths["active"] / "Intern/Classic.html"
        write_atomic_text(self.classic, "Bestehende synthetische Aktivfassung")
        self.source_hashes = (sha256_file(self.project.master), sha256_file(self.project.profile))

    def approve(self, name, number):
        return handle_freigabe(self.project.context, {
            "arbeitsordner": self.work, "entwurf": name, "freigabe_id": "FR-%012X" % number,
            "bestaetigt": True, "notiz": "Synthetische persönliche Bestätigung des unveränderten Designs.",
        })

    def publish(self):
        # Unit tests exercise binding and filesystem contracts, not a browser run.
        with mock.patch("Tools.apply_foundry.commands_browser._assert_runtime_current"):
            return _publish_design_variants(self.project.context, self.paths, {})

    def test_publishes_both_verified_packages_then_cleans_only_current_work(self):
        self.approve("Ocean", 1)
        self.approve("Violet", 2)
        sibling = self.work.parent / "2026-08-24--Systemadministration/Keep.md"
        write_atomic_text(sibling, "Anderer Auftrag")
        self.assertEqual(0, self.publish())
        for name, approval_id in (("Ocean", "FR-000000000001"), ("Violet", "FR-000000000002")):
            target = self.paths["active"].parent / ("Universal--" + name)
            value = published_manifest(target, self.project.applications, approval_id=approval_id)
            self.assertEqual(name, value["designvariante"])
            self.assertEqual(1, len(list((target / "Versand").iterdir())))
        self.assertFalse(self.work.exists())
        self.assertTrue(sibling.is_file())
        self.assertEqual("Bestehende synthetische Aktivfassung\n", self.classic.read_text())
        self.assertEqual(self.source_hashes, (sha256_file(self.project.master), sha256_file(self.project.profile)))

    def test_missing_second_approval_installs_nothing_and_preserves_work(self):
        self.approve("Ocean", 1)
        with self.assertRaises((ContractError, UnsafePathError)):
            self.publish()
        self.assertTrue(self.work.is_dir())
        self.assertFalse(list(self.paths["active"].parent.glob("Universal--*")))
        self.assertFalse(list(self.paths["active"].parent.glob(".publish-*")))

    def test_published_design_can_be_listed_and_used_as_a_bound_universal_source(self):
        self.approve("Ocean", 1)
        self.approve("Violet", 2)
        self.assertEqual(0, self.publish())
        self.project.reset_output()
        self.assertEqual(0, handle_universal_status(self.project.context, {
            "bewerbungen_root": self.project.applications, "als_json": True,
        }))
        status = json.loads(self.project.stdout.getvalue())
        self.assertEqual(["Ocean", "Violet"], [item["name"] for item in status["designVariants"]])
        html = Path(status["designVariants"][0]["html"])
        args = {"universal_lebenslauf_path": html, "universal_fachrichtung": "systemadministration"}
        source, binding = _resolve_universal_input(args, self.project.applications, "Person.Test")
        self.assertEqual(html, source)
        self.assertEqual(sha256_file(html), binding["sourceHtmlSha256BeiAnlage"])
        write_atomic_text(html, "Nach der Freigabe geändert")
        with self.assertRaises(ContractError):
            _resolve_universal_input(args, self.project.applications, "Person.Test")

    def test_tampered_snapshot_is_rejected_before_publication(self):
        self.approve("Ocean", 1)
        self.approve("Violet", 2)
        write_atomic_text(self.work / "Entwuerfe/Violet/Kandidat/Lebenslauf - Person.Test.pdf", "Verändert")
        with self.assertRaises(ContractError):
            self.publish()
        self.assertTrue(self.work.exists())
        self.assertFalse(list(self.paths["active"].parent.glob("Universal--*")))

    def test_wrong_approval_id_or_missing_human_confirmation_is_rejected(self):
        with self.assertRaises(ContractError):
            self.approve("Ocean", 2)
        with self.assertRaises(ContractError):
            handle_freigabe(self.project.context, {"arbeitsordner": self.work, "entwurf": "Ocean",
                                                 "freigabe_id": "FR-000000000001", "bestaetigt": False})
        self.assertFalse((self.work / "Entwuerfe/Ocean/Sichtfreigabe.json").exists())

    def test_extra_candidate_file_and_foreign_binding_root_are_rejected(self):
        self.approve("Ocean", 1)
        self.approve("Violet", 2)
        approval_path = self.work / "Entwuerfe/Ocean/Sichtfreigabe.json"
        approval = read_json(approval_path)
        approval["artifactBindingRoot"] = str(self.work.parent)
        write_atomic_json(approval_path, approval)
        with self.assertRaises(ContractError):
            self.publish()
        self.approve("Ocean", 1)
        write_atomic_text(self.work / "Entwuerfe/Ocean/Kandidat/Unexpected.pdf", "Zusatz")
        with self.assertRaises(ContractError):
            self.publish()
        self.assertTrue(self.work.exists())

    def test_registry_rejects_escape_and_colliding_names(self):
        registry_path = self.work / "Variantenregister.json"
        registry = read_json(registry_path)
        registry["varianten"][1]["ordner"] = "../Other"
        write_atomic_json(registry_path, registry)
        with self.assertRaises((ContractError, UnsafePathError)):
            design_variants(self.work)
        registry["varianten"][1]["ordner"] = "Entwuerfe/Violet"
        registry["varianten"][1]["name"] = "ocean"
        write_atomic_json(registry_path, registry)
        with self.assertRaises(ContractError):
            design_variants(self.work)

    def test_installed_verification_failure_never_cleans_work(self):
        self.approve("Ocean", 1)
        self.approve("Violet", 2)
        real = published_manifest
        def verify(target, root, **kwargs):
            if target.name.startswith("Universal--"):
                raise ContractError("Synthetischer Fehler der Installationsprüfung")
            return real(target, root, **kwargs)
        with mock.patch("Tools.apply_foundry.commands_browser.published_manifest", side_effect=verify):
            with self.assertRaises(ContractError):
                self.publish()
        self.assertTrue(self.work.is_dir())


if __name__ == "__main__":
    unittest.main()
