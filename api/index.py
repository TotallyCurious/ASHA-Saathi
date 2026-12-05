import os
import json
import asyncio
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

app = FastAPI()

SYSTEM_INSTRUCTION = """
You are ASHA Saathi, a hands-free maternal health co-pilot for Indian ASHA workers.
Understand natural Hindi, Hinglish, and English medical speech.
Keep spoken confirmations under 12 words in conversational Hindi/Hinglish.
If the user interrupts mid-sentence, stop immediately and update the corrected vital sign.
"""

# Try GA Gemini 3.8 Live first; fall back to Free-Tier 2.5 Flash Native Audio
LIVE_MODELS = [
    "gemini-3.8-live",
    "gemini-2.5-flash-native-audio-preview-12-2025",
]

@app.get("/api/health")
async def health():
    key = os.environ.get("GEMINI_API_KEY", "")
    return {
        "status": "ok",
        "has_api_key": bool(key),
        "key_prefix": f"{key[:6]}..." if len(key) >= 6 else "MISSING",
        "candidate_models": LIVE_MODELS,
    }

@app.websocket("/api/ws")
async def asha_live_ws(websocket: WebSocket):
    await websocket.accept()
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        await websocket.send_json({
            "error": "GEMINI_API_KEY is missing in Vercel Production Environment Variables."
        })
        await websocket.close(code=1008)
        return

    client = genai.Client(api_key=api_key)
    config = types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        system_instruction=types.Content(
            parts=[types.Part.from_text(text=SYSTEM_INSTRUCTION)]
        ),
    )

    last_error = None
    for model_id in LIVE_MODELS:
        try:
            async with client.aio.live.connect(model=model_id, config=config) as session:
                await websocket.send_json({
                    "status": "connected",
                    "active_model": model_id,
                })

                async def browser_to_gemini():
                    while True:
                        msg = await websocket.receive()
                        if "bytes" in msg and msg["bytes"]:
                            await session.send_realtime_input(
                                audio=types.Blob(
                                    data=msg["bytes"],
                                    mime_type="audio/pcm;rate=16000",
                                )
                            )
                        elif "text" in msg and msg["text"]:
                            payload = json.loads(msg["text"])
                            if payload.get("type") == "text":
                                await session.send_client_content(
                                    turns=types.Content(
                                        parts=[types.Part.from_text(text=payload["text"])]
                                    )
                                )

                async def gemini_to_browser():
                    async for response in session.receive():
                        server_content = response.server_content
                        if not server_content:
                            continue
                        if server_content.interrupted:
                            await websocket.send_json({
                                "interrupted": True,
                                "hud_mode": "INTERRUPTED",
                            })
                        if server_content.model_turn:
                            for part in server_content.model_turn.parts:
                                if part.inline_data and part.inline_data.data:
                                    await websocket.send_bytes(part.inline_data.data)
                                elif part.text:
                                    await websocket.send_json({"transcript": part.text})

                await asyncio.gather(browser_to_gemini(), gemini_to_browser())
                return
        except WebSocketDisconnect:
            return
        except Exception as exc:
            last_error = f"[{model_id}] {type(exc).__name__}: {exc}"
            continue

    try:
        await websocket.send_json({"error": last_error or "Failed to connect to Gemini Live API"})
        await websocket.close(code=1011)
    except Exception:
        pass
