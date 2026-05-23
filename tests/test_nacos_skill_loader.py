import asyncio
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

from nacos_skill_loader import NacosSkillLoader, parse_skill_manifest


def make_skill_zip(skill_name: str, skill_md: str = "ok") -> bytes:
    archive_path = Path(tempfile.mkstemp(suffix=".zip")[1])
    try:
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr(f"{skill_name}/SKILL.md", skill_md)
            archive.writestr(f"{skill_name}/references/ids.md", "1001 => Alice")
        return archive_path.read_bytes()
    finally:
        archive_path.unlink(missing_ok=True)


class FakeAIClient:
    def __init__(self, archives: dict[str, bytes]):
        self.archives = archives
        self.downloads = []

    async def download_skill_zip(self, param):
        self.downloads.append(param)
        return self.archives[param.skill_name]


class FakeConfigClient:
    def __init__(self, content: str):
        self.content = content
        self.listener = None
        self.listener_key = None

    async def get_config(self, param):
        self.last_param = param
        return self.content

    async def add_listener(self, data_id, group, listener):
        self.listener_key = (data_id, group)
        self.listener = listener


class NacosSkillLoaderTests(unittest.IsolatedAsyncioTestCase):
    def test_parse_skill_manifest_supports_label_and_generation(self):
        manifest = parse_skill_manifest(
            json.dumps(
                {
                    "skills": [{"name": "id-resolver", "label": "latest"}],
                    "generation": 7,
                }
            )
        )

        self.assertEqual(manifest.generation, 7)
        self.assertEqual(manifest.skills[0].name, "id-resolver")
        self.assertEqual(manifest.skills[0].label, "latest")

    async def test_start_loads_manifest_installs_skill_and_registers_listener(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = SimpleNamespace(
                skills_dir=Path(tmp) / "skills",
                nacos_manifest_data_id="skill-manifest",
                nacos_group="DEFAULT_GROUP",
            )
            ai_client = FakeAIClient({"id-resolver": make_skill_zip("id-resolver")})
            config_client = FakeConfigClient(
                json.dumps({"skills": [{"name": "id-resolver", "label": "latest"}]})
            )
            loader = NacosSkillLoader(
                settings,
                ai_client=ai_client,
                config_client=config_client,
            )

            await loader.start()

            self.assertEqual(loader.skill_generation, 1)
            self.assertEqual(config_client.listener_key, ("skill-manifest", "DEFAULT_GROUP"))
            self.assertTrue((settings.skills_dir / "id-resolver" / "SKILL.md").exists())
            self.assertEqual(ai_client.downloads[0].skill_name, "id-resolver")
            self.assertEqual(ai_client.downloads[0].label, "latest")

    async def test_manifest_listener_reloads_changed_manifest_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = SimpleNamespace(
                skills_dir=Path(tmp) / "skills",
                nacos_manifest_data_id="skill-manifest",
                nacos_group="DEFAULT_GROUP",
            )
            ai_client = FakeAIClient(
                {
                    "id-resolver": make_skill_zip("id-resolver", "first"),
                    "name-resolver": make_skill_zip("name-resolver", "second"),
                }
            )
            config_client = FakeConfigClient(
                json.dumps({"skills": [{"name": "id-resolver", "label": "latest"}]})
            )
            loader = NacosSkillLoader(settings, ai_client=ai_client, config_client=config_client)

            await loader.start()
            await config_client.listener(
                "public",
                "skill-manifest",
                "DEFAULT_GROUP",
                json.dumps({"skills": [{"name": "name-resolver", "version": "1.0.0"}]}),
            )

            self.assertEqual(loader.skill_generation, 2)
            self.assertTrue((settings.skills_dir / "name-resolver" / "SKILL.md").exists())
            self.assertEqual(ai_client.downloads[-1].skill_name, "name-resolver")
            self.assertEqual(ai_client.downloads[-1].version, "1.0.0")

    async def test_failed_zip_validation_preserves_existing_skill_and_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = SimpleNamespace(
                skills_dir=Path(tmp) / "skills",
                nacos_manifest_data_id="skill-manifest",
                nacos_group="DEFAULT_GROUP",
            )
            target = settings.skills_dir / "id-resolver"
            target.mkdir(parents=True)
            (target / "SKILL.md").write_text("existing", encoding="utf-8")

            bad_zip_path = Path(tmp) / "bad.zip"
            with zipfile.ZipFile(bad_zip_path, "w") as archive:
                archive.writestr("id-resolver/README.md", "missing skill")

            loader = NacosSkillLoader(
                settings,
                ai_client=FakeAIClient({"id-resolver": bad_zip_path.read_bytes()}),
                config_client=FakeConfigClient(
                    json.dumps({"skills": [{"name": "id-resolver"}]})
                ),
            )

            with self.assertRaises(ValueError):
                await loader.start()

            self.assertEqual(loader.skill_generation, 0)
            self.assertEqual((target / "SKILL.md").read_text(encoding="utf-8"), "existing")


if __name__ == "__main__":
    unittest.main()
