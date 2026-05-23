# DeepAgents + Nacos Skill Registry POC

这个 POC 演示 FastAPI 服务如何通过 Nacos Config Watcher 监听 `skill-manifest`，再从 Nacos Skill Registry 下载 Skill ZIP 到本地 `./skills/`，最后让 `/chat` 调用 DeepAgents 并从本地 skills 目录加载能力。

## Architecture

```text
Nacos Skill Registry
  stores real Skill ZIP bundles

Nacos Config
  stores skill-manifest

Python Config Watcher
  watches skill-manifest
  downloads ZIP through NacosAIService.download_skill_zip(...)
  validates SKILL.md
  replaces ./skills/<skill-name>/
  increments skill_generation

FastAPI /chat
  effective_thread_id = f"{thread_id}:skillgen:{skill_generation}"
  invokes DeepAgent with skills=["/skills/"]
```

The Python SDK has `download_skill_zip` in `nacos-sdk-python==3.2.0`, but this POC does not rely on Python `subscribe_skill`. Skill Registry changes are bridged through the config item.

## Skill Manifest

Create a Nacos config item:

- Data ID: `skill-manifest`
- Group: `DEFAULT_GROUP`
- Content:

```json
{
  "skills": [
    {"name": "id-resolver", "label": "latest"}
  ],
  "generation": 1
}
```

Each downloaded ZIP must contain a skill directory with `SKILL.md`:

```text
id-resolver/
  SKILL.md
  scripts/
  references/
  assets/
```

The loader also accepts ZIPs where `SKILL.md` is at archive root, but the installed target is always `./skills/<skill-name>/`.

## Setup

```bash
uv sync
cp .env.example .env
```

Edit `.env` for Nacos and LLM credentials. `nacos-sdk-python==3.2.0` requires Nacos 3.x, and its AI Client feature requires Nacos server 3.1.0 or newer.

## Run

The app embeds the uvicorn host and port in `app.py` and listens on `0.0.0.0:8080` by default.

```bash
uv run python app.py
```

Postman request:

```http
POST http://127.0.0.1:8080/chat
Content-Type: application/json
```

```json
{
  "message": "ID 1001 对应什么名称？",
  "thread_id": "demo"
}
```

Response shape:

```json
{
  "answer": "...",
  "thread_id": "demo",
  "effective_thread_id": "demo:skillgen:1",
  "skill_generation": 1
}
```

## Notes

- No polling is used. The service reads `skill-manifest` at startup and then registers a Nacos config listener.
- `skill_generation` increments only after all ZIPs in the manifest download, validate, and install successfully.
- Failed ZIP validation keeps the previous local skill directory.
- `LocalShellBackend(root_dir=".", virtual_mode=True)` is required here so DeepAgents can load `skills=["/skills/"]` from the local `./skills/` directory. It is used only for this POC and is not a production sandbox; shell commands can still access the host environment.
- DeepAgents loads skill metadata at agent startup/state initialization. This POC uses `thread_id:skillgen:<n>` so new skill generations get fresh conversation state.
- DeepSeek V4 thinking mode is disabled in `ChatDeepSeek` for this POC because DeepAgents uses tool calls, and DeepSeek requires `reasoning_content` to be round-tripped for thinking-mode tool-call turns.

## Checks

```bash
uv run python -m unittest -v
uv run python -c "from app import create_app; app = create_app(); print(app.title)"
```
