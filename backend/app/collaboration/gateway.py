"""Only the pre-authorized internal text endpoint is reachable from a collaboration."""

import asyncio
import json
import os
import re
import ssl
from dataclasses import dataclass
from ipaddress import ip_address, ip_network
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from sqlmodel import Session, select

from app.agents.branching import model_for_agent
from app.api.chat import _ensure_chat_agent_available
from app.bluejay_presets import OFFICE
from app.db.models import AgentProfile, AgentResourceBinding, GeneralSkill, User
from app.llm.model_config_resolver import ResolvedModelConfig
from app.llm.model_protocols import ModelApiProtocol
from app.security.api_policy import resource_ref
from app.security.encryption import decrypt_secret
from app.security.module_policy import require_resource
from app.teams.module_scope import team_module_enabled

from .workflow import Mode, assignments

# Token budgets cover the whole job, including the reviewer.
DEFAULT_BUDGET = 160_000
MAX_BUDGET = 300_000
MAX_REPLY_BYTES = 192 * 1024
_NETWORKS = tuple(
    ip_network(s) for s in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")
)
_SKILLS = {
    OFFICE: "office-workflow",
    "bluejay-sqe-supplier-quality": "quality-nonconformance",
    "bluejay-supply-risk-monitor": "inventory-demand-planning",
    "bluejay-pmc-scheduler": "production-scheduling",
}


class Blocked(Exception):
    """Only fixed messages can cross the HTTP/event boundary."""

    def __init__(self, code: str, message: str, usage: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.usage = usage


def enabled() -> bool:
    return bool(os.getenv("BLUEJAY_COLLABORATION_BASE_URL", "").strip())


def budget() -> int:
    try:
        value = int(os.getenv("BLUEJAY_COLLABORATION_TOKENS", str(DEFAULT_BUDGET)))
        if 0 < value <= MAX_BUDGET:
            return value
    except ValueError:
        pass
    raise Blocked("budget_config", "协作预算配置无效，请联系管理员。")


def endpoint(config: ResolvedModelConfig) -> str:
    base = (config.base_url or "").rstrip("/")
    allowed = os.getenv("BLUEJAY_COLLABORATION_BASE_URL", "").strip().rstrip("/")
    try:
        url = urlsplit(base)
        host = ip_address(url.hostname or "")
        valid = (
            bool(allowed)
            and base == allowed
            and any(host in net for net in _NETWORKS)
            and url.scheme in (("https", "http") if host.is_loopback else ("https",))
            and url.username is None
            and url.password is None
            and url.port != 0
            and re.fullmatch(r"https?://[0-9.]+(?::[0-9]+)?(?:/[a-zA-Z0-9_-]+)*", base)
            and config.api_protocol == ModelApiProtocol.OPENAI_CHAT_COMPLETIONS
            and bool(config.api_key_encrypted)
            and config.max_output_tokens > 0
        )
    except ValueError:
        valid = False
    if not valid:
        raise Blocked("endpoint", "岗位模型须使用已指定的内网文本服务，请联系管理员。")
    return base + "/chat/completions"


def authorize(
    db: Session, user: User, mode: Mode, *, execute: bool = True
) -> dict[str, ResolvedModelConfig]:
    """Re-check the effective actor and all fixed participants before each new call."""
    if not team_module_enabled(db):
        raise Blocked("module", "团队模块未启用。")
    if execute and not enabled():
        raise Blocked("disabled", "智能协作未启用。")
    tenant = user.tenant_id
    db.info["staffdeck_actor_id"] = user.id
    configs = {}
    for aid in dict.fromkeys(a.agent for a in assignments(mode).values()):
        agent = db.get(AgentProfile, aid)
        if (
            not agent
            or agent.tenant_id != tenant
            or agent.status != "active"
            or not agent.metadata_json.get("bluejay_preset")
        ):
            raise Blocked("staff", "所需的预置岗位不可用，请核对员工广场。")
        try:
            _ensure_chat_agent_available(db, tenant, aid, user)
            skill = db.exec(
                select(GeneralSkill)
                .join(AgentResourceBinding, AgentResourceBinding.resource_id == GeneralSkill.id)
                .where(
                    GeneralSkill.tenant_id == tenant,
                    GeneralSkill.slug == _SKILLS[aid],
                    GeneralSkill.status == "published",
                    AgentResourceBinding.tenant_id == tenant,
                    AgentResourceBinding.agent_id == aid,
                    AgentResourceBinding.resource_type == "general_skill",
                    AgentResourceBinding.status == "active",
                )
            ).first()
            if not skill or not skill.metadata_json.get("bluejay_official"):
                raise Blocked("skill", "岗位缺少已发布的官方技能，无法开展协作。")
            require_resource(
                user,
                resource_ref(db, tenant, "general_skill", skill.slug),
                "use",
                module="general_skill",
                local_checked=True,
            )
        except HTTPException:
            raise Blocked("permission", "当前账号无权使用本次协作所需的岗位或技能。") from None
        if execute:
            try:
                config = model_for_agent(db, tenant, aid)
                if not config:
                    raise Blocked("model", "请先为参与岗位配置内网模型。")
                require_resource(
                    user,
                    resource_ref(db, tenant, "model_config", config.id),
                    "use",
                    module="model_config",
                    local_checked=True,
                )
                endpoint(config)
                configs[aid] = config
            except (HTTPException, ValueError):
                raise Blocked("model", "岗位模型不可用或授权已变化。") from None
    return configs


@dataclass(frozen=True)
class Call:
    config: ResolvedModelConfig
    messages: list[dict]
    max_tokens: int

    @property
    def reserve(self) -> int:
        # Conservative envelope for the supported gateway. No guessed money conversion.
        return (
            256
            + self.max_tokens
            + len(json.dumps(self.messages, ensure_ascii=False).encode("utf-8"))
        )


def unpack(data: dict, call: Call) -> tuple[str, int]:
    usage = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(usage, dict):
        raise Blocked("usage", "模型未提供可核对的用量，已停止后续调用。")
    inp, out, total = (usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
    if (
        not all(type(v) is int and v > 0 for v in (inp, out, total))
        or total != inp + out
        or total > 2**31 - 1
    ):
        raise Blocked("usage", "模型返回的用量不完整或不一致，已停止。")
    if out > call.max_tokens or total > call.reserve:
        raise Blocked("over_budget", "本次调用超出预留用量，已停止。", total)
    try:
        (choice,) = data["choices"]
        message = choice["message"]
        if (
            message.get("tool_calls")
            or message.get("function_call")
            or choice["finish_reason"] in ("tool_calls", "function_call")
        ):
            raise Blocked("tool_denied", "协作仅限文字分析，已拒绝工具请求。", total)
        if choice["finish_reason"] != "stop":
            raise Blocked("truncated", "本步生成未完成，请缩短材料或要求后重试。", total)
        if message["role"] == "assistant" and isinstance(message["content"], str):
            return message["content"], total
    except (ValueError, KeyError, AttributeError, TypeError):
        pass
    raise Blocked("bad_response", "模型返回格式异常，已保留此前结果。", total)


async def complete(call: Call) -> tuple[str, int]:
    """No tools, history, proxy settings, redirects, retries, or arbitrary extra_body."""
    config = call.config
    url = endpoint(config)
    try:
        key = decrypt_secret(config.api_key_encrypted)
        if not key.strip():
            raise ValueError
    except ValueError:
        raise Blocked("credentials", "内网模型凭据不可用。") from None
    try:
        async with (
            asyncio.timeout(100),
            httpx.AsyncClient(
                # Use the service host's trust store, including internal CA roots.
                # Never pick up a proxy from the environment.
                verify=ssl.create_default_context() if url.startswith("https:") else True,
                trust_env=False,
                follow_redirects=False,
                timeout=httpx.Timeout(90, connect=5),
            ) as client,
            client.stream(
                "POST",
                url,
                headers={"Authorization": "Bearer " + key, "Accept-Encoding": "identity"},
                json={
                    "model": config.model,
                    "messages": call.messages,
                    "max_tokens": call.max_tokens,
                    "temperature": config.temperature,
                    "stream": False,
                    "n": 1,
                },
            ) as response,
        ):
            if (
                response.status_code != 200
                or response.headers.get("content-encoding", "identity") != "identity"
            ):
                raise Blocked("gateway", "内网模型未正常返回，未自动重试。")
            buf = bytearray()
            async for chunk in response.aiter_bytes():
                buf.extend(chunk)
                if len(buf) > MAX_REPLY_BYTES:
                    raise Blocked("size", "内网模型返回内容过长，已停止。")
            return unpack(json.loads(buf), call)
    except (TimeoutError, httpx.HTTPError, ValueError, RecursionError):
        raise Blocked("gateway", "内网模型超时或响应异常，未自动重试。") from None
