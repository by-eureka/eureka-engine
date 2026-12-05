import json
from pathlib import Path
import tempfile
import unittest

from gateway.config import load


class GatewayConfiguration(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "catalog").write_text(json.dumps({"environments": [
            {"name": "core", "lean_toolchain": "test", "warm": 0, "description": "Core",
             "image": "test@digest", "imports": "import Init"},
            {"name": "library", "lean_toolchain": "test", "warm": 2},
        ]}))
        (self.root / "tools").write_text(json.dumps({"check": {"name": "check"}}))
        self.env = {
            "ENVIRONMENTS_FILE": str(self.root / "catalog"), "TOOLS_FILE": str(self.root / "tools"),
            "ADMIN_TOKEN_FILE": str(self.root / "admin"), "SUPABASE_SERVICE_KEY_FILE": str(self.root / "service"),
        }

    def test_public_catalog_uses_only_client_fields(self):
        settings = load(self.env)
        self.assertEqual(settings.tools, {"check": {"name": "check"}})
        self.assertEqual([env.name for env in settings.environments], ["core", "library"])
        self.assertIsNone(settings.environment("missing"))
        core = settings.environment("core")
        self.assertEqual(core.image, "test@digest")
        fields = core.public()
        self.assertEqual(fields["imports"], "import Init")
        self.assertEqual(fields["description"], "Core")
        self.assertNotIn("image", fields)
        self.assertNotIn("warm", fields)

    def test_worker_counts_and_command_arguments(self):
        settings = load(self.env | {"WARM_WORKERS": " core=3, , ", "WORKER_BACKEND": "subprocess",
                                    "WORKER_DOCKER_ARGS": '--label "key=two words"'})
        self.assertEqual(settings.backend, "subprocess")
        self.assertEqual(settings.worker_docker_args, ["--label", "key=two words"])
        self.assertEqual(settings.warm_for(settings.environment("core")), 3)
        self.assertEqual(settings.warm_for(settings.environment("library")), 2)
        for key, value in [("WARM_WORKERS", "core"), ("WARM_WORKERS", "core=-1"),
                           ("WORKER_BACKEND", "unsupported"), ("RECYCLE_WORKERS", "sometimes")]:
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, key):
                load(self.env | {key: value})

    def test_credential_files_are_optional_and_scoped_to_the_selected_paths(self):
        settings = load(self.env)
        self.assertIsNone(settings.admin_token)
        self.assertIsNone(settings.supabase_service_key)
        (self.root / "admin").write_text("  test-only  \n")
        (self.root / "service").write_text("\n")
        settings = load(self.env | {"REQUIRE_TACC": "1", "SUPABASE_URL": "http://localhost/test/"})
        self.assertTrue(settings.require_tacc)
        self.assertEqual(settings.supabase_url, "http://localhost/test")
        self.assertEqual(settings.admin_token, "test-only")
        self.assertIsNone(settings.supabase_service_key)
