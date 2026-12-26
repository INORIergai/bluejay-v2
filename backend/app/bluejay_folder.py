"""Tool-free desktop turns. File observations never become chat messages."""
import json
import re

from fastapi import HTTPException
from sqlmodel import select

from app import bluejay_accounts as accounts
from app.db.models import Message, utc_now
from app.llm.client import LLMClient, _completion_message_content, _usage_span_metrics
from app.session.helpers import public_session
from app.session.session_schema import ChatTurnResponse


def complete(config, system, messages):
    client = LLMClient(config)
    # Deliberately no capability host, tool registry, scheduler or laptop RPC here.
    result = client._protocol_driver().complete({
        "model": client.model,
        "messages": [{"role": "system", "content": system}, *messages],
        "temperature": client.temperature,
        "max_tokens": client.max_output_tokens,
    })
    return _completion_message_content(result), _usage_span_metrics(getattr(result, "usage", None))


def visible_result(reply):
    try:
        obj = json.loads(re.sub(r"^" + chr(96)*3 + r"json\s*|\s*" + chr(96)*3 + r"$", "", reply))
    except ValueError:
        if re.search(r"""["']tool["']\s*:""", reply):
            raise HTTPException(502, "目录指令无效，未保存文件") from None
        return reply
    if isinstance(obj, list) and any(isinstance(el, dict) and "tool" in el for el in obj):
        raise HTTPException(502, "不支持批量目录指令")
    if not isinstance(obj, dict) or "tool" not in obj:
        return reply
    if obj["tool"] in ("list", "read"):
        return None
    if obj["tool"] == "write" and isinstance(obj.get("content"), str):
        return obj["content"]
    raise HTTPException(502, "目录指令无效")


def run_folder(loop, request, system):
    from app.bluejay import DifyApp
    db = loop.db
    tenant, uid, aid = request.tenant_id, request.user_id, request.agent_id
    if (not aid or not uid or request.attachments or request.use_computer or request.dify_inputs
            or request.channel != "web" or request.interaction_mode != "normal"
            or len(request.message) > 500000 or db.get(DifyApp, aid)
            or not accounts.allowed_agent(db, tenant, uid, aid)):
        raise HTTPException(403, "目录助手仅支持已授权的个人文本对话")
    chat = loop._get_or_create_session(request)
    sid = chat.id
    if ((chat.tenant_id, chat.user_id, chat.agent_id) != (tenant, uid, aid)
            or chat.team_id or (request.session_id and not chat.slots_json.get("desktop_folder"))):
        raise HTTPException(403, "请新建独立的本机目录会话")
    prompt = request.folder_prompt or request.message
    if not prompt.strip() or len(prompt) > 12000 or (not request.session_id and prompt != request.message):
        raise HTTPException(422, "请升级桌面客户端并重新授权目录")
    config = loop._get_request_model(request, aid)
    if config is None:
        raise HTTPException(422, "未配置可用模型")
    history = db.exec(select(Message).where(Message.session_id == sid, Message.tenant_id == tenant)
                      .order_by(Message.created_at.desc()).limit(6)).all()
    messages = [{"role": m.role, "content": m.content[:4000]} for m in reversed(history)
                if m.metadata_json.get("desktop_folder") and m.role in ("user", "assistant")]
    messages.append({"role": "user", "content": request.message})
    chat.slots_json = {**chat.slots_json, "desktop_folder": True}
    chat.title = chat.title or prompt[:40]
    db.add(chat)
    db.commit()
    meter = accounts.reserve(tenant, uid, "desktop_folder", aid, bind=db.get_bind())
    usage = None
    try:
        reply, usage = complete(config, system, messages)
    except Exception:
        raise HTTPException(502, "模型调用失败，请核对后重试") from None
    finally:
        accounts.settle(meter, usage, bind=db.get_bind())
    db.expire_all()
    if not accounts.allowed_agent(db, tenant, uid, aid):
        raise HTTPException(403, "目录会话授权已撤销")
    if not reply.strip():
        raise HTTPException(502, "模型未返回内容")
    text = visible_result(reply.strip())
    if text is not None:
        for role, content in (("user", prompt), ("assistant", text)):
            db.add(Message(tenant_id=tenant, session_id=sid, role=role, content=content,
                           metadata_json={"desktop_folder": True, "meter_id": meter}))
        chat.updated_at = utc_now()
        db.add(chat)
        db.commit()
    return ChatTurnResponse(session_id=sid, reply=reply, session_state=public_session(chat))
