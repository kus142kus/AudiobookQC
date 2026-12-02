"""Mac M4 packaging MUST remain compatible with macOS 15+ when built on 26."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('aqc_macos_audit',ROOT/'scripts/macos_bundle_audit.py')
audit=importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class MacM4DeploymentContract(unittest.TestCase):
    def test_build_version_minos_parsing(self):
        output = ("Load command 3\n"
                  "          cmd LC_BUILD_VERSION\n"
                  "      cmdsize 32\n"
                  "     platform 1\n"
                  "        minos 13.3\n"
                  "          sdk 26.0\n")
        self.assertEqual(audit._min_deployment_versions(output),[(13,3)])
        self.assertFalse(any(v>audit.MAX_SUPPORTED_MINIMUM for v in
                             audit._min_deployment_versions(output)))

    def test_macos26_only_binary_would_be_rejected(self):
        output = ("Load command 7\n"
                  "          cmd LC_BUILD_VERSION\n"
                  "      cmdsize 32\n"
                  "     platform 1\n"
                  "        minos 26.0\n"
                  "          sdk 26.1\n")
        versions=audit._min_deployment_versions(output)
        self.assertTrue(any(v>audit.MAX_SUPPORTED_MINIMUM for v in versions))

    def test_legacy_macos_minimum_command_is_checked(self):
        output = ("Load command 4\n"
                  "          cmd LC_VERSION_MIN_MACOSX\n"
                  "      cmdsize 16\n"
                  "      version 10.15\n"
                  "          sdk 12.0\n")
        self.assertEqual(audit._min_deployment_versions(output),[(10,15)])

    def test_damaged_unknown_version_fails_closed(self):
        output = "Load command 1\n      cmd LC_BUILD_VERSION\n      missing minos\n"
        with self.assertRaises(RuntimeError):
            audit._min_deployment_versions(output)
        with self.assertRaises(ValueError):
            audit._version_tuple("macos-26")

    def test_release_builder_enforces_target_compatibility(self):
        code=(ROOT/'.github/workflows/build.yml').read_text(encoding='utf-8')
        self.assertIn("macos-26",code)
        self.assertIn("python scripts/macos_bundle_audit.py dist/AudiobookQC.app",code)
        audit_source=(ROOT/'scripts/macos_bundle_audit.py').read_text(encoding='utf-8')
        self.assertIn("_require_macos15_compatibility(file",audit_source)


if __name__=="__main__":
    unittest.main()
