import os
import datetime
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from google import genai

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/api/health")
def health():
    key = os.environ.get("GEMINI_API_KEY", "")
    return {
        "status": "ok",
        "has_api_key": bool(key),
        "key_prefix": f"{key[:6]}..." if len(key) >= 6 else "MISSING",
        "auth_mode": "ephemeral_token_http",
        "model": "gemini-3.8-live",
    }

@app.post("/api/token")
def create_ephemeral_token():
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(
            status_code=500,
            detail="GEMINI_API_KEY is missing in Vercel Production Environment Variables.",
        )

    try:
        client = genai.Client(api_key=api_key, http_options={"api_version": "v1alpha"})
        now = datetime.datetime.now(datetime.timezone.utc)
        token = client.auth_tokens.create(
            config={
                "uses": 1,
                "expire_time": now + datetime.timedelta(minutes=30),
                "new_session_expire_time": now + datetime.timedelta(minutes=2),
                "http_options": {"api_version": "v1alpha"},
            }
        )
        return {
            "token": token.name,
            "model": "gemini-3.8-live",
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}")
