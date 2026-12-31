from typing import Optional
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field, field_validator
import json

from app.core.database import get_db_session
from app.services.agent_service import AgentService, WorkspaceError
from app.core.security import get_current_user, User

router = APIRouter(prefix="/api/agents", tags=["agents"])


class AgentLLMConfig(BaseModel):
    """Validated LLM configuration for an agent."""
    provider: str = Field(default="openai-compatible", description="LLM provider")
    model: str = Field(..., min_length=1, description="Model name")
    api_key: str = Field(default="", description="API key (optional, can use global)")
    base_url: str = Field(default="", description="Base URL for provider API")
    temperature: float = Field(default=0.7, ge=0.0, le=2.0, description="Sampling temperature")
    max_tokens: int | None = Field(default=None, gt=0, description="Max tokens in response")

    @field_validator("provider")
    @classmethod
    def validate_provider(cls, v: str) -> str:
        allowed = {"openai", "openai-compatible", "litellm", "openrouter", "ollama", "anthropic", "claude", "gemini", "google"}
        if v.lower() not in allowed:
            raise ValueError(f"Unknown provider: {v}. Allowed: {', '.join(sorted(allowed))}")
        return v.lower()

    @field_validator("model")
    @classmethod
    def validate_model(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Model name cannot be empty")
        return v.strip()


def parse_model_config(config_json: str | None) -> AgentLLMConfig:
    """Parse and validate model_config JSON string."""
    if not config_json or not config_json.strip():
        return AgentLLMConfig(provider="openai-compatible", model="")
    try:
        data = json.loads(config_json)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON in model_config: {e}")
    return AgentLLMConfig(**data)


class AgentCreate(BaseModel):
    model_config = {"protected_namespaces": ()}

    name: str = Field(..., min_length=1, max_length=255)
    workspace_path: str = Field(..., min_length=1, max_length=512)
    description: Optional[str] = None
    system_prompt: Optional[str] = None
    model_config_json: Optional[str] = None

    @field_validator("model_config_json")
    @classmethod
    def validate_model_config(cls, v: str | None) -> str | None:
        if v is not None:
            parse_model_config(v)
        return v


class AgentUpdate(BaseModel):
    model_config = {"protected_namespaces": ()}

    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = None
    system_prompt: Optional[str] = None
    model_config_json: Optional[str] = None
    is_active: Optional[bool] = None

    @field_validator("model_config_json")
    @classmethod
    def validate_model_config(cls, v: str | None) -> str | None:
        if v is not None:
            parse_model_config(v)
        return v

class AgentResponse(BaseModel):
    model_config = {"protected_namespaces": (), "from_attributes": True}

    id: int
    name: str
    description: Optional[str]
    workspace_path: str
    system_prompt: Optional[str]
    model_config_json: Optional[str] = Field(default=None, alias="model_config")
    is_active: bool
    created_at: datetime
    updated_at: datetime
class AgentListResponse(BaseModel):
    agents: list[AgentResponse]
    total: int

class FileReadResponse(BaseModel):
    path: str
    content: str


class FileWriteRequest(BaseModel):
    path: str = Field(..., min_length=1)
    content: str


class FileWriteResponse(BaseModel):
    path: str
    size: int


class FileListResponse(BaseModel):
    files: list[dict]


class ChatMessage(BaseModel):
    role: str = Field(..., pattern="^(system|user|assistant)$")
    content: str


class ChatRequest(BaseModel):
    messages: list[ChatMessage]
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, gt=0)


class ChatResponse(BaseModel):
    content: str
    usage: dict | None = None

@router.post("", response_model=AgentResponse, status_code=status.HTTP_201_CREATED)
async def create_agent(
    data: AgentCreate,
    session: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> AgentResponse:
    service = AgentService(session)
    try:
        agent = await service.create_agent(
            name=data.name,
            workspace_path=data.workspace_path,
            description=data.description,
            system_prompt=data.system_prompt,
            model_config=data.model_config_json,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return AgentResponse.model_validate(agent)


@router.get("", response_model=AgentListResponse)
async def list_agents(
    active_only: bool = Query(True),
    session: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> AgentListResponse:
    service = AgentService(session)
    agents = await service.list_agents(active_only=active_only)
    return AgentListResponse(
        agents=[AgentResponse.model_validate(a) for a in agents],
        total=len(agents),
    )


@router.get("/{agent_id}", response_model=AgentResponse)
async def get_agent(
    agent_id: int,
    session: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> AgentResponse:
    service = AgentService(session)
    agent = await service.get_agent(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return AgentResponse.model_validate(agent)


@router.patch("/{agent_id}", response_model=AgentResponse)
async def update_agent(
    agent_id: int,
    data: AgentUpdate,
    session: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> AgentResponse:
    service = AgentService(session)
    try:
        agent = await service.update_agent(
            agent_id=agent_id,
            name=data.name,
            description=data.description,
            system_prompt=data.system_prompt,
            model_config=data.model_config_json,
            is_active=data.is_active,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return AgentResponse.model_validate(agent)


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent(
    agent_id: int,
    session: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> None:
    service = AgentService(session)
    deleted = await service.delete_agent(agent_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Agent not found")


@router.get("/{agent_id}/files", response_model=FileListResponse)
async def list_agent_files(
    agent_id: int,
    path: str = Query("", description="Relative path within workspace"),
    session: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> FileListResponse:
    service = AgentService(session)
    try:
        files = await service.list_files(agent_id, path)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except WorkspaceError as e:
        raise HTTPException(status_code=403, detail=str(e))
    return FileListResponse(files=files)


@router.get("/{agent_id}/files/read", response_model=FileReadResponse)
async def read_agent_file(
    agent_id: int,
    path: str = Query(..., description="Relative path within workspace"),
    session: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> FileReadResponse:
    service = AgentService(session)
    try:
        content = await service.read_file(agent_id, path)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except WorkspaceError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return FileReadResponse(path=path, content=content)


@router.post("/{agent_id}/files/write", response_model=FileWriteResponse)
async def write_agent_file(
    agent_id: int,
    data: FileWriteRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> FileWriteResponse:
    service = AgentService(session)
    try:
        target = await service.write_file(agent_id, data.path, data.content)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except WorkspaceError as e:
        raise HTTPException(status_code=403, detail=str(e))
    return FileWriteResponse(path=data.path, size=len(data.content.encode("utf-8")))
@router.post("/{agent_id}/chat", response_model=ChatResponse)
async def chat_with_agent(
    agent_id: int,
    data: ChatRequest,
    session: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> ChatResponse:
    """Send a chat completion request using the agent's configured LLM."""
    service = AgentService(session)
    try:
        # Convert ChatMessage to LLMMessage
        from app.llm.base import LLMMessage
        messages = [LLMMessage(role=m.role, content=m.content) for m in data.messages]

        # Prepare optional kwargs
        kwargs = {}
        if data.temperature is not None:
            kwargs["temperature"] = data.temperature
        if data.max_tokens is not None:
            kwargs["max_tokens"] = data.max_tokens

        content, usage = await service.chat_with_llm(agent_id, messages, **kwargs)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        # Catch LLMProviderError and other provider errors
        raise HTTPException(status_code=502, detail=f"LLM provider error: {e}")
    return ChatResponse(content=content, usage=usage)


@router.post("/mcp/run", response_model=dict)
async def run_mcp_server(
    current_user: User = Depends(get_current_user),
) -> dict:
    """Run the MCP server over stdio. This endpoint is meant to be called by MCP clients."""
    from app.mcp.server import mcp_server
    if mcp_server is None:
        raise HTTPException(status_code=503, detail="MCP server not initialized")
    # Note: This endpoint documents the MCP server capability.
    # The actual stdio server runs via: python -m app.mcp.server
    return {
        "message": "MCP server available. Run via: python -m app.mcp.server",
        "tools": ["memory_read", "memory_write", "memory_list", "memory_delete"],
    }

@router.post("/tools/call", response_model=dict)
async def call_mcp_tool(
    tool_name: str = Query(..., description="Name of the MCP tool to call"),
    arguments: str = Query(..., description="JSON string of arguments for the tool"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    """Call an MCP tool via HTTP.
    
    External AI systems can call the memory tools (memory_read, memory_write, 
    memory_list, memory_delete) through this endpoint.
    """
    from app.mcp.server import mcp_server
    from app.services.agent_service import AgentService
    
    if mcp_server is None:
        raise HTTPException(status_code=503, detail="MCP server not initialized")
    
    # Valid tool names
    valid_tools = {"memory_read", "memory_write", "memory_list", "memory_delete"}
    if tool_name not in valid_tools:
        raise HTTPException(
            status_code=400, 
            detail=f"Invalid tool name: {tool_name}. Valid tools: {', '.join(valid_tools)}"
        )
    
    # Parse arguments
    try:
        args = json.loads(arguments)
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=400, detail=f"Invalid JSON in arguments: {e}")
    
    # Guard against None arguments (e.g., arguments was the JSON string "null")
    if args is None:
        raise HTTPException(
            status_code=400, 
            detail="Invalid arguments: arguments cannot be null"
        )
    
    # Validate agent exists
    agent_id = args.get("agent_id")
    if not isinstance(agent_id, int):
        raise HTTPException(
            status_code=400, 
            detail="Invalid arguments: agent_id must be an integer"
        )
    
    service = AgentService(session)
    agent = await service.get_agent(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail=f"Agent {agent_id} not found")
    
    # Create a CallToolRequest and use the handler
    from mcp.types import CallToolRequest
    request = CallToolRequest(params={"name": tool_name, "arguments": args})
    
    handler_entry = mcp_server.server.get_request_handler("tools/call")
    result = await handler_entry.handler(request)
    
    # Convert result to dict
    if result.isError:
        return {"error": result.content[0].text if result.content else "Unknown error"}
    
    text_content = result.content[0].text if result.content else ""
    return {"result": text_content, "tool": tool_name}
