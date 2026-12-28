"""
Settings Router — Exposes endpoints to retrieve, update, and test SMTP/IMAP settings.
"""
import smtplib
import ssl
import json
import os
import uuid
import httpx
from scrapers import apify_maps
from config import ENABLE_OUTREACH
from typing import Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from database import get_setting, set_setting

router = APIRouter(prefix="/api/settings", tags=["settings"])

MASK = "********"


def _is_masked(value: str) -> bool:
    value = (value or "").strip()
    return not value or set(value) <= {"*", "•", "â", "—", "", ""}


class ApifyConnectionInput(BaseModel):
    name: str
    token: Optional[str] = ""


class ApifyDefaultInput(BaseModel):
    connection_id: str


@router.get("/connections/apify")
def list_apify_connections():
    items = json.loads(get_setting("apify_connections", "[]"))
    default_id = get_setting("apify_default_connection", "")
    return [{"id": item["id"], "name": item["name"],
             "account": item.get("account", ""), "default": item["id"] == default_id,
             "verified": item.get("verified", False),
             "masked_token": "••••" + item["token"][-4:]} for item in items]


@router.post("/connections/apify")
def add_apify_connection(body: ApifyConnectionInput):
    name = body.name.strip()
    token = (body.token or "").strip() or os.getenv("APIFY_API_TOKEN", "").strip()
    if not name or not token:
        raise HTTPException(status_code=400, detail="Connection name and Apify token are required")
    verified = False
    account = "Unverified"
    try:
        account = apify_maps.request(token, "users/me")["data"].get("username", "Unknown")
        verified = True
    except HTTPException as exc:
        if exc.status_code not in (502, 503, 504):
            raise
    items = json.loads(get_setting("apify_connections", "[]"))
    item = {"id": str(uuid.uuid4()), "name": name, "token": token,
            "account": account, "verified": verified}
    items.append(item)
    set_setting("apify_connections", json.dumps(items))
    if not get_setting("apify_default_connection", ""):
        set_setting("apify_default_connection", item["id"])
    return {"id": item["id"], "name": name, "account": account,
            "verified": verified,
            "message": "Saved; validation can be retried later." if not verified else "Apify account connected."}


@router.post("/connections/apify/default")
def set_apify_default(body: ApifyDefaultInput):
    items = json.loads(get_setting("apify_connections", "[]"))
    if not any(item["id"] == body.connection_id for item in items):
        raise HTTPException(status_code=404, detail="Apify connection not found")
    set_setting("apify_default_connection", body.connection_id)
    return {"success": True}


@router.get("/connections/apify/test")
def test_apify_connection():
    try:
        token, connection = apify_maps.credentials()
        account = apify_maps.request(token, "users/me")["data"]
        return {"success": True, "account": account.get("username"),
                "connection": connection.get("name") if connection else "Environment token"}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Apify validation failed: {exc}")


class SettingsUpdate(BaseModel):
    smtp_host: str = ""
    smtp_port: str = ""
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_sender_name: str = ""
    smtp_encryption: str = "none"
    imap_host: str = ""
    imap_port: str = ""
    gemini_api_key: Optional[str] = ""
    gemini_model: Optional[str] = ""
    openai_api_key: Optional[str] = ""
    openai_model: Optional[str] = ""


@router.get("")
def get_settings():
    gemini_key = get_setting("gemini_api_key", "")
    openai_key = get_setting("openai_api_key", "") or os.getenv("OPENAI_API_KEY", "")
    return {
        "smtp_host": get_setting("smtp_host", ""),
        "smtp_port": get_setting("smtp_port", "587"),
        "smtp_user": get_setting("smtp_user", ""),
        "smtp_password": "●●●●●●●●" if get_setting("smtp_password", "") else "",
        "smtp_sender_name": get_setting("smtp_sender_name", ""),
        "smtp_encryption": get_setting("smtp_encryption", "starttls"),
        "imap_host": get_setting("imap_host", ""),
        "imap_port": get_setting("imap_port", "993"),
        "gemini_model": get_setting("gemini_model", os.getenv("GEMINI_MODEL", "gemini-3.8-flash")),
        "outreach_enabled": ENABLE_OUTREACH,
        "openai_api_key_configured": bool(openai_key),
        "openai_api_key": MASK if openai_key else "",
        "openai_model": get_setting("openai_model", os.getenv("OPENAI_MODEL", "o4-mini-deep-research")),
        "gemini_api_key_configured": bool(gemini_key),
        "gemini_api_key": "●●●●●●●●" if gemini_key else "",
    }


@router.post("")
def update_settings(update: SettingsUpdate):
    set_setting("smtp_host", update.smtp_host.strip())
    set_setting("smtp_port", update.smtp_port.strip())
    set_setting("smtp_user", update.smtp_user.strip())
    
    password = update.smtp_password.strip()
    if password and password != "●●●●●●●●":
        set_setting("smtp_password", password)
        
    set_setting("smtp_sender_name", update.smtp_sender_name.strip())
    set_setting("smtp_encryption", update.smtp_encryption.strip())
    set_setting("imap_host", update.imap_host.strip())
    set_setting("imap_port", update.imap_port.strip())
    
    # Handle Gemini API Key
    gemini_key = update.gemini_api_key.strip() if update.gemini_api_key else ""
    if gemini_key and gemini_key != "●●●●●●●●":
        set_setting("gemini_api_key", gemini_key)
    # An empty field means "keep the saved key". Keys are never returned to the browser.
    if update.gemini_model and update.gemini_model.strip():
        set_setting("gemini_model", update.gemini_model.strip())

    openai_key = (update.openai_api_key or "").strip()
    if openai_key and not _is_masked(openai_key):
        set_setting("openai_api_key", openai_key)
    if update.openai_model and update.openai_model.strip():
        set_setting("openai_model", update.openai_model.strip())
        
    return {"message": "Settings updated successfully"}


@router.post("/test-openai")
def test_openai_connection(update: SettingsUpdate):
    key = (update.openai_api_key or "").strip()
    if _is_masked(key):
        key = get_setting("openai_api_key", "") or os.getenv("OPENAI_API_KEY", "")
    if not key:
        raise HTTPException(status_code=400, detail="OpenAI API key is empty. Enter a key first.")
    model = (update.openai_model or "").strip() or get_setting("openai_model", os.getenv("OPENAI_MODEL", "o4-mini-deep-research"))
    try:
        response = httpx.get("https://api.openai.com/v1/models",
                             headers={"Authorization": f"Bearer {key}"}, timeout=20)
        if response.is_error:
            try:
                detail = response.json().get("error", {}).get("message", "")
            except Exception:
                detail = ""
            raise HTTPException(status_code=400, detail=f"OpenAI API key validation failed: {detail or response.status_code}")
        return {"success": True, "model": model, "message": f"OpenAI API key is valid. Research model set to {model}."}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not validate OpenAI API key: {type(exc).__name__}")


@router.post("/test-gemini")
def test_gemini_connection(update: SettingsUpdate):
    key = update.gemini_api_key.strip() if update.gemini_api_key else ""
    if _is_masked(key):
        key = get_setting("gemini_api_key", "")
    if not key:
        from config import GEMINI_API_KEY
        key = GEMINI_API_KEY.strip() if GEMINI_API_KEY else ""
        
    if not key:
        raise HTTPException(status_code=400, detail="Gemini API Key is empty. Please enter a key first.")
        
    try:
        from ai.analyzer import generate_content, model_candidates
        response, model = generate_content("Return only the word OK.")
        if response.text:
            return {"success": True, "model": model, "candidates": model_candidates(),
                    "message": f"Gemini API key is valid. Using {model}."}
        else:
            raise Exception("No response text received from Gemini API.")
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Gemini API key validation failed: {str(e)}")


@router.post("/test")
def test_smtp_connection(update: SettingsUpdate):
    if not ENABLE_OUTREACH:
        raise HTTPException(status_code=410, detail="SMTP/outreach is disabled in research mode.")
    password = update.smtp_password.strip()
    if password == "●●●●●●●●":
        password = get_setting("smtp_password", "")
    
    user = update.smtp_user.strip()
    host = update.smtp_host.strip()
    encryption = update.smtp_encryption.strip()
    
    try:
        port = int(update.smtp_port.strip())
        if encryption == "ssl":
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL(host, port, timeout=10, context=ctx) as server:
                server.login(user, password)
        elif encryption == "starttls":
            ctx = ssl.create_default_context()
            with smtplib.SMTP(host, port, timeout=10) as server:
                server.ehlo()
                server.starttls(context=ctx)
                server.ehlo()
                server.login(user, password)
        else:
            with smtplib.SMTP(host, port, timeout=10) as server:
                if user and password:
                    server.login(user, password)
                    
        return {"success": True, "message": "SMTP connection & authentication successful!"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"SMTP connection failed: {str(e)}")
