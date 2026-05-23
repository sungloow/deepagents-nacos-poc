import asyncio
import json
import logging
from io import BytesIO
import posixpath
import shutil
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import SimpleNamespace
from typing import Any


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class SkillSpec:
    name: str
    version: str | None = None
    label: str | None = None


@dataclass(frozen=True)
class SkillManifest:
    skills: list[SkillSpec]
    generation: int | None = None


def parse_skill_manifest(content: str | bytes) -> SkillManifest:
    if isinstance(content, bytes):
        content = content.decode("utf-8")
    if not content or not content.strip():
        raise ValueError("skill manifest content is empty")

    raw = json.loads(content)
    if not isinstance(raw, dict):
        raise ValueError("skill manifest must be a JSON object")

    raw_skills = raw.get("skills", [])
    if not isinstance(raw_skills, list):
        raise ValueError("skill manifest 'skills' must be a list")

    skills = []
    for index, raw_skill in enumerate(raw_skills):
        if not isinstance(raw_skill, dict):
            raise ValueError(f"skill manifest item #{index} must be an object")
        name = raw_skill.get("name")
        _validate_skill_name(name)
        skills.append(
            SkillSpec(
                name=name,
                version=_optional_str(raw_skill.get("version")),
                label=_optional_str(raw_skill.get("label")),
            )
        )

    generation = raw.get("generation")
    if generation is not None:
        generation = int(generation)

    return SkillManifest(skills=skills, generation=generation)


class NacosSkillLoader:
    def __init__(
        self,
        settings: Any,
        *,
        ai_client: Any | None = None,
        config_client: Any | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.settings = settings
        self.ai_client = ai_client
        self.config_client = config_client
        self.logger = logger or LOGGER
        self.skill_generation = 0
        self._lock = asyncio.Lock()
        self._last_manifest_content: str | None = None
        self._listener_registered = False

    async def start(self) -> None:
        await self._ensure_clients()
        manifest_content = await self._read_manifest()
        await self.sync_manifest_content(manifest_content)
        await self._register_manifest_listener()

    async def shutdown(self) -> None:
        if self.config_client and hasattr(self.config_client, "remove_listener"):
            await self.config_client.remove_listener(
                self.settings.nacos_manifest_data_id,
                self.settings.nacos_group,
                self._on_manifest_change,
            )
        if self.config_client and hasattr(self.config_client, "shutdown"):
            await self.config_client.shutdown()
        if self.ai_client and hasattr(self.ai_client, "shutdown"):
            await self.ai_client.shutdown()

    async def sync_manifest_content(self, content: str | bytes) -> SkillManifest:
        normalized_content = _normalize_content(content)
        async with self._lock:
            if normalized_content == self._last_manifest_content:
                return parse_skill_manifest(normalized_content)

            manifest = parse_skill_manifest(normalized_content)
            skills_dir = Path(self.settings.skills_dir)
            skills_dir.mkdir(parents=True, exist_ok=True)

            downloaded: list[tuple[SkillSpec, bytes]] = []
            for spec in manifest.skills:
                archive_bytes = await self.ai_client.download_skill_zip(
                    _download_skill_param(spec)
                )
                _validate_zip_bytes(archive_bytes)
                downloaded.append((spec, archive_bytes))

            for spec, archive_bytes in downloaded:
                self._install_skill_archive(spec, archive_bytes)

            self._last_manifest_content = normalized_content
            self.skill_generation += 1
            self.logger.info(
                "synced %s skills from manifest; skill_generation=%s",
                len(manifest.skills),
                self.skill_generation,
            )
            return manifest

    async def _ensure_clients(self) -> None:
        if self.ai_client is not None and self.config_client is not None:
            return

        from v2.nacos import ClientConfigBuilder, GRPCConfig, NacosConfigService
        from v2.nacos.ai.nacos_ai_service import NacosAIService

        builder = (
            ClientConfigBuilder()
            .server_address(self.settings.nacos_server_addr)
            .namespace_id(self.settings.nacos_namespace_id)
            .log_level("INFO")
            .cache_dir(str(self.settings.nacos_cache_dir))
            .log_dir(str(self.settings.nacos_log_dir))
            .grpc_config(GRPCConfig(grpc_timeout=self.settings.nacos_grpc_timeout_ms))
        )
        if self.settings.nacos_username:
            builder.username(self.settings.nacos_username)
        if self.settings.nacos_password:
            builder.password(self.settings.nacos_password)
        if self.settings.nacos_access_key:
            builder.access_key(self.settings.nacos_access_key)
        if self.settings.nacos_secret_key:
            builder.secret_key(self.settings.nacos_secret_key)

        client_config = builder.build()
        if self.config_client is None:
            self.config_client = await NacosConfigService.create_config_service(
                client_config
            )
        if self.ai_client is None:
            self.ai_client = await NacosAIService.create_ai_service(client_config)

    async def _read_manifest(self) -> str:
        return await self.config_client.get_config(
            _config_param(
                self.settings.nacos_manifest_data_id,
                self.settings.nacos_group,
            )
        )

    async def _register_manifest_listener(self) -> None:
        if self._listener_registered:
            return
        await self.config_client.add_listener(
            self.settings.nacos_manifest_data_id,
            self.settings.nacos_group,
            self._on_manifest_change,
        )
        self._listener_registered = True

    async def _on_manifest_change(
        self, tenant: str, data_id: str, group: str, content: str
    ) -> None:
        del tenant, data_id, group
        try:
            await self.sync_manifest_content(content)
        except Exception:
            self.logger.exception("failed to sync skills from changed manifest")

    def _install_skill_archive(self, spec: SkillSpec, archive_bytes: bytes) -> None:
        skills_dir = Path(self.settings.skills_dir)
        target_dir = skills_dir / spec.name
        staging_dir = skills_dir / f".{spec.name}.new-{uuid.uuid4().hex}"

        with tempfile.TemporaryDirectory(
            prefix=f".{spec.name}.extract-", dir=skills_dir
        ) as tmp:
            extract_dir = Path(tmp)
            with zipfile.ZipFile(BytesIO(archive_bytes)) as archive:
                archive.extractall(extract_dir)

            skill_root = _find_skill_root(extract_dir, spec.name)
            if staging_dir.exists():
                shutil.rmtree(staging_dir)
            shutil.copytree(skill_root, staging_dir)

        _replace_directory(staging_dir, target_dir)


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalize_content(content: str | bytes) -> str:
    if isinstance(content, bytes):
        return content.decode("utf-8")
    return content


def _validate_skill_name(name: Any) -> None:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("skill name is required")
    if name in {".", ".."}:
        raise ValueError(f"unsafe skill name: {name}")
    if "/" in name or "\\" in name:
        raise ValueError(f"unsafe skill name: {name}")
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")
    if any(ch not in allowed for ch in name):
        raise ValueError(f"unsafe skill name: {name}")


def _download_skill_param(spec: SkillSpec) -> Any:
    try:
        from v2.nacos.ai.model.ai_param import DownloadSkillParam

        return DownloadSkillParam(
            skill_name=spec.name,
            version=spec.version,
            label=spec.label,
        )
    except ImportError:
        return SimpleNamespace(
            skill_name=spec.name,
            version=spec.version,
            label=spec.label,
        )


def _config_param(data_id: str, group: str) -> Any:
    try:
        from v2.nacos import ConfigParam

        return ConfigParam(data_id=data_id, group=group)
    except ImportError:
        return SimpleNamespace(data_id=data_id, group=group)


def _validate_zip_bytes(archive_bytes: bytes) -> None:
    try:
        with zipfile.ZipFile(BytesIO(archive_bytes)) as archive:
            for info in archive.infolist():
                _validate_zip_entry_path(info.filename)
    except zipfile.BadZipFile as exc:
        raise ValueError("downloaded skill archive is not a valid zip") from exc


def _validate_zip_entry_path(filename: str) -> None:
    if "\\" in filename:
        raise ValueError(f"unsafe zip entry path: {filename}")
    posix_path = PurePosixPath(filename)
    windows_path = PureWindowsPath(filename)
    if posix_path.is_absolute() or windows_path.is_absolute():
        raise ValueError(f"unsafe zip entry path: {filename}")
    normalized = posixpath.normpath(filename)
    if normalized == "." or normalized.startswith("../") or normalized == "..":
        raise ValueError(f"unsafe zip entry path: {filename}")
    if any(part in {"", ".", ".."} for part in posix_path.parts):
        raise ValueError(f"unsafe zip entry path: {filename}")



def _find_skill_root(extract_dir: Path, skill_name: str) -> Path:
    direct_root = extract_dir / skill_name
    if (direct_root / "SKILL.md").is_file():
        return direct_root
    if (extract_dir / "SKILL.md").is_file():
        return extract_dir

    top_level_dirs = [path for path in extract_dir.iterdir() if path.is_dir()]
    if len(top_level_dirs) == 1 and (top_level_dirs[0] / "SKILL.md").is_file():
        return top_level_dirs[0]

    raise ValueError(f"skill archive for {skill_name} must contain SKILL.md")


def _replace_directory(source_dir: Path, target_dir: Path) -> None:
    backup_dir = target_dir.with_name(f".{target_dir.name}.old-{uuid.uuid4().hex}")
    target_existed = target_dir.exists()
    if target_existed:
        target_dir.rename(backup_dir)
    try:
        source_dir.rename(target_dir)
    except Exception:
        if target_dir.exists():
            shutil.rmtree(target_dir)
        if target_existed and backup_dir.exists():
            backup_dir.rename(target_dir)
        raise
    finally:
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
