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

def evaluate_mcp_guardrails(bp_sys: int | None, bp_dia: int | None, edema: bool, month: int | None):
    if bp_sys and (bp_sys > 300 or bp_sys < 50):
        return "INVALID_DATA_BLOCKED", "Impossible systolic BP detected"
    if month and (month < 1 or month > 10):
        return "INVALID_DATA_BLOCKED", "Invalid gestational month"
    if bp_sys and bp_dia and (bp_sys >= 140 or bp_dia >= 90) and edema:
        return "CRITICAL_PRE_ECLAMPSIA", "MCP Card danger sign: High BP + pedal swelling"
    if bp_sys and bp_dia:
        return "ROUTINE_PASS", "Vitals within normal range"
    return "INCOMPLETE_DATA_HOLD", "Awaiting complete vitals"

@app.get("/api/health")
async def health():
    return {"status": "ok", "model": "gemini-3.8-live", "platform": "vercel"}

@app.websocket("/api/ws")
async def asha_live_ws(websocket: WebSocket):
    await websocket.accept()
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        await websocket.send_json({"error": "Missing GEMINI_API_KEY in Vercel Environment Variables"})
        await websocket.close()
        return

    client = genai.Client(api_key=api_key)
    config = types.LiveConnectConfig(
        response_modalities=[types.LiveModality.AUDIO],
        system_instruction=types.Content(parts=[types.Part.from_text(text=SYSTEM_INSTRUCTION)]),
    )

    try:
        async with client.aio.live.connect(model="gemini-3.8-live", config=config) as session:
            async def browser_to_gemini():
                while True:
                    msg = await websocket.receive()
                    if "bytes" in msg and msg["bytes"]:
                        await session.send_realtime_input(
                            audio=types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000")
                        )
                    elif "text" in msg and msg["text"]:
                        payload = json.loads(msg["text"])
                        if payload.get("type") == "text":
                            await session.send_client_content(
                                turns=types.Content(parts=[types.Part.from_text(text=payload["text"])])
                            )

            async def gemini_to_browser():
                async for response in session.receive():
                    server_content = response.server_content
                    if not server_content:
                        continue
                    if server_content.interrupted:
                        await websocket.send_json({"interrupted": True, "hud_mode": "INTERRUPTED"})
                    if server_content.model_turn:
                        for part in server_content.model_turn.parts:
                            if part.inline_data and part.inline_data.data:
                                await websocket.send_bytes(part.inline_data.data)
                            elif part.text:
                                await websocket.send_json({"transcript": part.text})

            await asyncio.gather(browser_to_gemini(), gemini_to_browser())
    except WebSocketDisconnect:
        pass