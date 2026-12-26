from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]


class DockerScaffoldTests(SimpleTestCase):
    def test_dockerignore_excludes_secrets_and_data(self):
        content = (ROOT / ".dockerignore").read_text(encoding="utf-8")
        for needle in (".env", "db.sqlite3", ".git", ".venv"):
            self.assertIn(needle, content)

    def test_dockerfile_uses_whitelist_copy_and_seeds(self):
        content = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        copy_lines = [
            line.strip() for line in content.splitlines() if line.strip().startswith("COPY")
        ]
        self.assertFalse(any(line.startswith("COPY . .") for line in copy_lines))
        self.assertIn("import_seed", content)

    def test_compose_db_path_is_distinct_from_seed_data(self):
        content = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("/app/instance/db.sqlite3", content)
        self.assertIn("/app/instance", content)
        self.assertNotIn("/app/data/db.sqlite3", content)
