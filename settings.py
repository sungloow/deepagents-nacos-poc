import os
from dataclasses import dataclass
from pathlib import Path


DEFAULT_SYSTEM_PROMPT = (
    "你是一个智能助手，如果查询的结果是ID，那么就根据ID查询对应的名称。"
)


def _optional_env(name: str) -> str | None:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return None
    return value


@dataclass(frozen=True)
class Settings:
    nacos_server_addr: str = "localhost:8848"
    nacos_namespace_id: str = ""
    nacos_group: str = "DEFAULT_GROUP"
    nacos_manifest_data_id: str = "skill-manifest"
    nacos_username: str | None = None
    nacos_password: str | None = None
    nacos_access_key: str | None = None
    nacos_secret_key: str | None = None
    nacos_cache_dir: Path = Path(".nacos/cache")
    nacos_log_dir: Path = Path(".nacos/logs")
    nacos_grpc_timeout_ms: int = 5000
    skills_dir: Path = Path("skills")
    deepagents_model: str = "deepseek-v4-flash"
    deepagents_system_prompt: str = DEFAULT_SYSTEM_PROMPT


def load_settings() -> Settings:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass

    return Settings(
        nacos_server_addr=os.getenv("NACOS_SERVER_ADDR", "localhost:8848"),
        nacos_namespace_id=os.getenv("NACOS_NAMESPACE_ID", ""),
        nacos_group=os.getenv("NACOS_GROUP", "DEFAULT_GROUP"),
        nacos_manifest_data_id=os.getenv("NACOS_MANIFEST_DATA_ID", "skill-manifest"),
        nacos_username=_optional_env("NACOS_USERNAME"),
        nacos_password=_optional_env("NACOS_PASSWORD"),
        nacos_access_key=_optional_env("NACOS_ACCESS_KEY"),
        nacos_secret_key=_optional_env("NACOS_SECRET_KEY"),
        nacos_cache_dir=Path(os.getenv("NACOS_CACHE_DIR", ".nacos/cache")),
        nacos_log_dir=Path(os.getenv("NACOS_LOG_DIR", ".nacos/logs")),
        nacos_grpc_timeout_ms=int(os.getenv("NACOS_GRPC_TIMEOUT_MS", "5000")),
        skills_dir=Path(os.getenv("SKILLS_DIR", "skills")),
        deepagents_model=os.getenv("DEEPAGENTS_MODEL", "openai:gpt-5.4"),
        deepagents_system_prompt=os.getenv(
            "DEEPAGENTS_SYSTEM_PROMPT", DEFAULT_SYSTEM_PROMPT
        ),
    )
