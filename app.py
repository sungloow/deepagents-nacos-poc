import asyncio
from contextlib import asynccontextmanager
from typing import Any
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from nacos_skill_loader import NacosSkillLoader
from settings import Settings, load_settings
from langchain_deepseek import ChatDeepSeek



def build_effective_thread_id(thread_id: str, skill_generation: int) -> str:
    return f"{thread_id}:skillgen:{skill_generation}"


def extract_agent_answer(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, dict) and "messages" in result and result["messages"]:
        return _message_content_to_text(result["messages"][-1])
    if hasattr(result, "messages") and result.messages:
        return _message_content_to_text(result.messages[-1])
    return str(result)


async def invoke_deep_agent(agent: Any, message: str, effective_thread_id: str) -> str:
    payload = {"messages": [{"role": "user", "content": message}]}
    config = {"configurable": {"thread_id": effective_thread_id}}
    if hasattr(agent, "ainvoke"):
        result = await agent.ainvoke(payload, config=config)
    else:
        result = await asyncio.to_thread(agent.invoke, payload, config)
    return extract_agent_answer(result)


def build_chat_model(settings: Settings) -> ChatDeepSeek:
    return ChatDeepSeek(
        model=settings.deepagents_model,
        temperature=0,
        max_retries=2,
        timeout=60,
        extra_body={"thinking": {"type": "disabled"}},
    )


def build_deep_agent(settings: Settings) -> Any:
    from deepagents import create_deep_agent
    from deepagents.backends import LocalShellBackend
    from langgraph.checkpoint.memory import InMemorySaver

    model = build_chat_model(settings)
    backend = LocalShellBackend(root_dir=".", virtual_mode=True)

    return create_deep_agent(
        model=model,
        skills=["/skills/"],
        backend=backend,
        checkpointer=InMemorySaver(),
        system_prompt=settings.deepagents_system_prompt,
    )


def create_app(
    settings: Settings | None = None,
    loader: NacosSkillLoader | None = None,
    agent: Any | None = None,
):
    resolved_settings = settings or load_settings()

    class ChatRequest(BaseModel):
        message: str = Field(..., min_length=1)
        thread_id: str = Field("demo", min_length=1)

    class ChatResponse(BaseModel):
        answer: str
        thread_id: str
        effective_thread_id: str
        skill_generation: int

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI):
        resolved_loader = loader or NacosSkillLoader(resolved_settings)
        await resolved_loader.start()
        fastapi_app.state.loader = resolved_loader
        fastapi_app.state.agent = agent or build_deep_agent(resolved_settings)
        try:
            yield
        finally:
            await resolved_loader.shutdown()

    fastapi_app = FastAPI(
        title="DeepAgents Nacos Skill POC",
        version="0.1.0",
        lifespan=lifespan,
    )

    @fastapi_app.get("/health")
    async def health():
        active_loader = fastapi_app.state.loader
        return {"skill_generation": active_loader.skill_generation}

    @fastapi_app.post("/chat", response_model=ChatResponse)
    async def chat(request: ChatRequest) -> ChatResponse:
        active_loader = fastapi_app.state.loader
        # effective_thread_id = build_effective_thread_id(
        #     request.thread_id,
        #     active_loader.skill_generation,
        # )
        effective_thread_id = request.thread_id
        try:
            answer = await invoke_deep_agent(
                fastapi_app.state.agent,
                request.message,
                effective_thread_id,
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        return ChatResponse(
            answer=answer,
            thread_id=request.thread_id,
            effective_thread_id=effective_thread_id,
            skill_generation=active_loader.skill_generation,
        )

    return fastapi_app


def _message_content_to_text(message: Any) -> str:
    if isinstance(message, dict):
        content = message.get("content", "")
    else:
        content = getattr(message, "content", message)

    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif hasattr(item, "text"):
                parts.append(str(item.text))
        if parts:
            return "\n".join(parts)
    return str(content)


try:
    app = create_app()
except ModuleNotFoundError as exc:
    if exc.name not in {"fastapi", "pydantic"}:
        raise
    app = None


def main() -> None:
    import uvicorn

    uvicorn.run("app:app", host="0.0.0.0", port=8000)


if __name__ == "__main__":
    main()
