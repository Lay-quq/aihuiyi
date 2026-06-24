from datetime import datetime
from typing import Literal

from pydantic import AnyHttpUrl, BaseModel, Field

ProviderType = Literal[
    "openai",
    "openai_compatible",
    "deepseek",
    "qwen_dashscope",
    "moonshot",
    "zhipu",
    "anthropic",
]


class ModelConnectionTestRequest(BaseModel):
    provider_type: ProviderType = "openai_compatible"
    base_url: AnyHttpUrl
    api_key: str = Field(min_length=8, max_length=4096)


class ModelConnectionCreate(ModelConnectionTestRequest):
    display_name: str = Field(min_length=1, max_length=160)
    is_temporary: bool = False
    default_model_id: str | None = Field(default=None, max_length=200)


class ModelConnectionUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=160)
    api_key: str | None = Field(default=None, min_length=8, max_length=4096)
    base_url: AnyHttpUrl | None = None
    default_model_id: str | None = Field(default=None, max_length=200)
    status: Literal["active", "disabled"] | None = None


class ModelDefinitionOut(BaseModel):
    id: str
    provider_model_id: str
    display_name: str
    supports_stream: bool
    supports_json_schema: bool
    supports_json_object: bool
    supports_tools: bool
    supports_thinking: bool
    supports_temperature: bool
    context_window: int | None
    max_output_tokens: int | None
    capability_probe_result: dict
    capability_checked_at: datetime | None
    is_enabled: bool

    model_config = {"from_attributes": True}


class ModelConnectionOut(BaseModel):
    id: str
    provider_type: str
    display_name: str
    base_url: str
    key_last_four: str
    is_temporary: bool
    status: str
    last_tested_at: datetime | None
    last_test_error_code: str | None
    default_model_id: str | None
    models: list[ModelDefinitionOut] = []

    model_config = {"from_attributes": True}


class ModelConnectionTestResult(BaseModel):
    ok: bool
    status: str
    error_code: str | None = None
    models: list[str] = []
