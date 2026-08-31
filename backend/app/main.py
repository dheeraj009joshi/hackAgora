import json
import os
import time
import secrets
import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

app = FastAPI(title="ClassMind API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=list({os.getenv("FRONTEND_ORIGIN", "http://localhost:5173"), "http://localhost:5173", "http://127.0.0.1:5173"}),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class RoomHub:
    def __init__(self):
        self.rooms: dict[str, list[WebSocket]] = {}

    async def connect(self, code: str, websocket: WebSocket):
        await websocket.accept()
        self.rooms.setdefault(code, []).append(websocket)

    def disconnect(self, code: str, websocket: WebSocket):
        if code in self.rooms and websocket in self.rooms[code]:
            self.rooms[code].remove(websocket)

    async def broadcast(self, code: str, message: dict):
        stale = []
        for socket in self.rooms.get(code, []):
            try:
                await socket.send_json(message)
            except Exception:
                stale.append(socket)
        for socket in stale:
            self.disconnect(code, socket)


room_hub = RoomHub()
agent_sessions = {}
active_agent_channels = {}
login_sessions = {}
room_events = {}
room_policies = {}
room_signals = {}
room_evaluation_tasks = {}
meeting_sessions = {}
session_reports = {}
active_meeting_id = None
agent_channel_by_id = {}


class AnalyzeRequest(BaseModel):
    transcript: str = Field(min_length=2, max_length=4000)
    topic: str = "Linear equations"
    language: str = "English + Hinglish"


class Decision(BaseModel):
    action: Literal["wait", "suggest", "respond", "assess", "defer"]
    confidence: float
    gap: str
    evidence: str
    teacher_prompt: str
    student_response: str
    check_question: str


class ClassCreate(BaseModel):
    title: str = Field(min_length=3, max_length=80)
    subject: str = Field(min_length=2, max_length=50)
    teacher: str = Field(min_length=2, max_length=60)
    starts_at: str
    duration_minutes: int = Field(default=45, ge=15, le=180)


class JoinRequest(BaseModel):
    name: str = Field(min_length=2, max_length=50)
    role: Literal["teacher", "student"]


class AgentStartRequest(BaseModel):
    channel: str = Field(min_length=1, max_length=64)
    session_token: str


class AgentSpeakRequest(BaseModel):
    agent_id: str
    text: str = Field(min_length=1, max_length=500)
    session_token: str


class LoginRequest(BaseModel):
    name: str = Field(min_length=2, max_length=50)
    role: Literal["teacher", "student"]


class MeetingJoinRequest(BaseModel):
    session_token: str


class AgentPolicyRequest(BaseModel):
    mode: Literal["approval", "automatic", "muted"]
    repeat_threshold: int = Field(default=2, ge=1, le=5)
    wait_seconds: int = Field(default=3, ge=1, le=15)


class AgentChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    agent_id: str = ""
    channel: str = "classmind-live-demo"
    session_token: str


def session_for_channel(channel: str):
    return next((item for item in meeting_sessions.values() if item["channel"] == channel), None)


def public_meeting_session(item: dict):
    return {
        "id": item["id"],
        "session_id": item["id"],
        "code": item["id"],
        "channel": item["channel"],
        "title": item["title"],
        "subject": item["subject"],
        "duration_minutes": 45,
        "status": item["status"],
        "started_at": item["started_at"],
    }


def normalize_agent_history(history):
    if history is None:
        return []
    if hasattr(history, "model_dump"):
        history = history.model_dump()
    elif hasattr(history, "dict"):
        history = history.dict()
    contents = history.get("contents", []) if isinstance(history, dict) else []
    result = []
    for item in contents or []:
        if hasattr(item, "model_dump"):
            item = item.model_dump()
        elif hasattr(item, "dict"):
            item = item.dict()
        if not isinstance(item, dict) or not item.get("content"):
            continue
        result.append({
            "role": "ClassMind" if item.get("role") == "assistant" else "Classroom",
            "text": item["content"],
            "speech_start_ms": item.get("speech_start_ms"),
            "speech_end_ms": item.get("speech_end_ms"),
        })
    return result


DATA_FILE = Path(__file__).resolve().parents[1] / "classes.json"


def read_classes():
    if not DATA_FILE.exists():
        return []
    try:
        return json.loads(DATA_FILE.read_text())
    except Exception:
        return []


def write_classes(classes):
    DATA_FILE.write_text(json.dumps(classes, indent=2))


def public_class(item):
    return {k: v for k, v in item.items() if k != "teacher_key"}


DEMO_DECISION = Decision(
    action="suggest",
    confidence=0.92,
    gap="Sign-change misconception",
    evidence="Three students treated −3 as +3 after moving it across the equals sign.",
    teacher_prompt="Pause for a 20-second sign-change clarification?",
    student_response="Quick check: moving −3 does not flip it by magic—we add 3 to both sides. So x − 3 = 7 becomes x = 10.",
    check_question="If y − 5 = 12, what should we add to both sides?",
)


def fallback_decision(transcript: str) -> Decision:
    lower = transcript.lower()
    if any(term in lower for term in ("minus", "negative", "move", "sign", "-3")):
        return DEMO_DECISION
    return Decision(
        action="wait",
        confidence=0.67,
        gap="No repeated misconception yet",
        evidence="The signal is isolated; ClassMind will keep listening before interrupting.",
        teacher_prompt="Continue teaching while ClassMind watches for repetition.",
        student_response="",
        check_question="",
    )


async def gemini_decision(payload: AnalyzeRequest) -> Decision:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return fallback_decision(payload.transcript)
    model = os.getenv("GEMINI_MODEL", "gemini-3.7-flash")
    prompt = f"""You are ClassMind, a restrained classroom intervention engine.
Topic: {payload.topic}. Classroom language: {payload.language}.
Transcript: {payload.transcript}

Detect only repeated or high-confidence learning gaps. Prefer wait over interrupting. Return JSON only with:
action (wait|suggest|respond|assess|defer), confidence (0..1), gap, evidence, teacher_prompt,
student_response (under 35 words, friendly), check_question (one short formative question)."""
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    try:
        async with httpx.AsyncClient(timeout=18) as client:
            response = await client.post(url, headers={"x-goog-api-key": api_key}, json=body)
            response.raise_for_status()
        raw = response.json()["candidates"][0]["content"]["parts"][0]["text"]
        return Decision.model_validate(json.loads(raw))
    except Exception:
        if os.getenv("DEMO_MODE", "true").lower() == "true":
            return fallback_decision(payload.transcript)
        raise HTTPException(502, "Gemini analysis is temporarily unavailable")


@app.get("/api/health")
def health():
    return {
        "status": "ready",
        "agoraConfigured": bool(os.getenv("AGORA_APP_ID") and os.getenv("AGORA_APP_CERTIFICATE")),
        "geminiConfigured": bool(os.getenv("GEMINI_API_KEY")),
        "agoraAgentConfigured": bool(os.getenv("AGORA_CUSTOMER_ID") and os.getenv("AGORA_CUSTOMER_SECRET")),
        "demoMode": os.getenv("DEMO_MODE", "true").lower() == "true",
    }


@app.get("/api/agent/status")
def agent_status(channel: str = ""):
    configured = bool(os.getenv("AGORA_CUSTOMER_ID") and os.getenv("AGORA_CUSTOMER_SECRET"))
    active = active_agent_channels.get(channel)
    return {
        "configured": configured,
        "state": "running" if active else "ready" if configured else "credentials_required",
        "required": [] if configured else ["AGORA_CUSTOMER_ID", "AGORA_CUSTOMER_SECRET"],
        "rtcUid": os.getenv("AGORA_AGENT_UID", "9001"),
        "agentId": active,
    }


@app.post("/api/auth/login")
def login(payload: LoginRequest):
    token = secrets.token_urlsafe(24)
    user = {"id": secrets.token_hex(6), "name": payload.name, "role": payload.role}
    login_sessions[token] = user
    return {"sessionToken": token, "user": user}


@app.get("/api/auth/session")
def auth_session(session_token: str):
    user = login_sessions.get(session_token)
    if not user:
        raise HTTPException(401, "Session expired")
    return {"user": user}


@app.get("/api/meeting/events")
def meeting_events(session_id: str, session_token: str):
    if not login_sessions.get(session_token):
        raise HTTPException(401, "Please sign in again")
    meeting = meeting_sessions.get(session_id)
    if not meeting:
        raise HTTPException(404, "Meeting session not found")
    channel = meeting["channel"]
    return {
        "events": room_events.get(channel, [])[-100:],
        "policy": room_policies.get(channel, {"mode": "approval", "repeat_threshold": 2, "wait_seconds": 3}),
    }


@app.post("/api/meeting/policy")
async def meeting_policy(payload: AgentPolicyRequest, session_id: str, session_token: str = ""):
    user = login_sessions.get(session_token)
    if not user or user["role"] != "teacher":
        raise HTTPException(403, "Only the teacher can change the intervention policy")
    meeting = meeting_sessions.get(session_id)
    if not meeting or meeting["status"] != "live":
        raise HTTPException(404, "Live meeting session not found")
    channel = meeting["channel"]
    room_policies[channel] = payload.model_dump()
    await room_hub.broadcast(session_id, {"type": "policy", "policy": room_policies[channel]})
    return room_policies[channel]


def build_agent_session(channel: str):
    from agora_agent import Agent, Agora, Area, GeminiLive

    required = ["AGORA_APP_ID", "AGORA_APP_CERTIFICATE", "AGORA_CUSTOMER_ID", "AGORA_CUSTOMER_SECRET", "GEMINI_API_KEY"]
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise ValueError(f"Missing configuration: {', '.join(missing)}")
    client = Agora(
        area=Area.AP,
        app_id=os.environ["AGORA_APP_ID"],
        app_certificate=os.environ["AGORA_APP_CERTIFICATE"],
        customer_id=os.environ["AGORA_CUSTOMER_ID"],
        customer_secret=os.environ["AGORA_CUSTOMER_SECRET"],
        timeout=30,
    )
    instructions = (
        "You are ClassMind, a calm AI co-teacher in a live classroom. Listen carefully and do not dominate the lesson. "
        "Respond briefly when directly addressed. When students show a repeated misconception, give a clear explanation "
        "and one short check question. Keep spoken responses under 45 words."
    )
    agent = Agent(client=client).with_mllm(
        GeminiLive(
            api_key=os.environ["GEMINI_API_KEY"],
            model=os.getenv("GEMINI_LIVE_MODEL", "gemini-3.1-flash-live-preview"),
            voice=os.getenv("GEMINI_VOICE", "Aoede"),
            instructions=instructions,
            transcribe_agent=True,
            transcribe_user=True,
            greeting_message="ClassMind has joined. I will listen quietly and help when needed.",
        )
    )
    return agent.create_session(
        channel=channel,
        agent_uid=os.getenv("AGORA_AGENT_UID", "9001"),
        remote_uids=["*"],
        name=f"classmind-{int(time.time())}",
        idle_timeout=3600,
        expires_in=3600,
    )


@app.post("/api/agent/start")
async def start_agent(payload: AgentStartRequest):
    try:
        user = login_sessions.get(payload.session_token)
        if not user or user["role"] != "teacher":
            raise HTTPException(403, "Only the teacher can start ClassMind")
        existing = active_agent_channels.get(payload.channel)
        if existing:
            return {"agentId": existing, "channel": payload.channel, "rtcUid": os.getenv("AGORA_AGENT_UID", "9001"), "state": "running"}
        session = build_agent_session(payload.channel)
        agent_id = await asyncio.to_thread(session.start)
        agent_sessions[str(agent_id)] = session
        active_agent_channels[payload.channel] = str(agent_id)
        agent_channel_by_id[str(agent_id)] = payload.channel
        event = {"type": "agent_state", "state": "listening", "agentId": str(agent_id), "message": "ClassMind joined and is listening"}
        room_events.setdefault(payload.channel, []).append(event)
        meeting = session_for_channel(payload.channel)
        if meeting:
            await room_hub.broadcast(meeting["id"], event)
        return {"agentId": str(agent_id), "channel": payload.channel, "rtcUid": os.getenv("AGORA_AGENT_UID", "9001"), "state": "running"}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"Agora agent could not start: {exc}")


@app.post("/api/agent/speak")
async def agent_speak(payload: AgentSpeakRequest):
    user = login_sessions.get(payload.session_token)
    if not user or user["role"] != "teacher":
        raise HTTPException(403, "Only the teacher can approve a spoken intervention")
    session = agent_sessions.get(payload.agent_id)
    if not session:
        raise HTTPException(404, "Agent session not found")
    await asyncio.to_thread(session.say, payload.text)
    event = {"type": "agent_state", "state": "speaking", "message": "Teacher approved the intervention; ClassMind is speaking"}
    channel = agent_channel_by_id.get(payload.agent_id, "")
    meeting = session_for_channel(channel)
    room_events.setdefault(channel, []).append(event)
    if meeting:
        await room_hub.broadcast(meeting["id"], event)
    return {"state": "speaking"}


@app.post("/api/agent/chat")
async def agent_chat(payload: AgentChatRequest):
    user = login_sessions.get(payload.session_token)
    if not user:
        raise HTTPException(401, "Please sign in again")
    api_key = os.getenv("GEMINI_API_KEY")
    prompt = (
        "You are ClassMind, a concise co-teacher in a live class. Answer this chat message in under 55 words. "
        "Be educational, friendly, and end with a short check question when useful. Message: " + payload.message
    )
    body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.3, "maxOutputTokens": 512}}
    try:
        async with httpx.AsyncClient(timeout=18) as client:
            response = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{os.getenv('GEMINI_MODEL', 'gemini-3.7-flash')}:generateContent",
                headers={"x-goog-api-key": api_key}, json=body,
            )
            response.raise_for_status()
        text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
        policy = room_policies.get(payload.channel, {"mode": "approval"})
        if payload.agent_id and policy.get("mode") == "automatic":
            session = agent_sessions.get(payload.agent_id)
            if session:
                await asyncio.to_thread(session.say, text)
        event = {"type": "chat", "user": {"id": "classmind-ai", "name": "ClassMind AI", "role": "agent"}, "message": text, "sent_at": datetime.now(timezone.utc).isoformat()}
        room_events.setdefault(payload.channel, []).append(event)
        meeting = session_for_channel(payload.channel)
        if meeting:
            await room_hub.broadcast(meeting["id"], event)
        return {"reply": text, "spoken": policy.get("mode") == "automatic"}
    except Exception:
        text = (
            "I could not reach the language model just now. Keep the lesson moving, and try asking me again in a moment."
        )
        event = {"type": "chat", "user": {"id": "classmind-ai", "name": "ClassMind AI", "role": "agent"}, "message": text, "sent_at": datetime.now(timezone.utc).isoformat()}
        room_events.setdefault(payload.channel, []).append(event)
        meeting = session_for_channel(payload.channel)
        if meeting:
            await room_hub.broadcast(meeting["id"], event)
        return {"reply": text, "spoken": False, "degraded": True}


@app.get("/api/agent/{agent_id}/history")
async def agent_history(agent_id: str):
    session = agent_sessions.get(agent_id)
    if not session:
        raise HTTPException(404, "Agent session not found")
    history = await asyncio.to_thread(session.get_history)
    return {"history": normalize_agent_history(history)}


@app.post("/api/agent/{agent_id}/stop")
async def stop_agent(agent_id: str):
    session = agent_sessions.pop(agent_id, None)
    if not session:
        raise HTTPException(404, "Agent session not found")
    await asyncio.to_thread(session.stop)
    for channel, active_id in list(active_agent_channels.items()):
        if active_id == agent_id:
            del active_agent_channels[channel]
    agent_channel_by_id.pop(agent_id, None)
    return {"state": "stopped"}


@app.post("/api/analyze", response_model=Decision)
async def analyze(payload: AnalyzeRequest):
    return await gemini_decision(payload)


@app.get("/api/classes")
def list_classes():
    return [public_class(item) for item in read_classes()]


@app.post("/api/classes", status_code=201)
def create_class(payload: ClassCreate):
    classes = read_classes()
    code = secrets.token_hex(3).upper()
    while any(item["code"] == code for item in classes):
        code = secrets.token_hex(3).upper()
    item = {
        "id": secrets.token_urlsafe(8),
        "code": code,
        "channel": f"classmind-{code.lower()}",
        "title": payload.title,
        "subject": payload.subject,
        "teacher": payload.teacher,
        "starts_at": payload.starts_at,
        "duration_minutes": payload.duration_minutes,
        "status": "scheduled",
        "participants": [],
        "teacher_key": secrets.token_urlsafe(18),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    classes.append(item)
    write_classes(classes)
    result = public_class(item)
    result["teacher_key"] = item["teacher_key"]
    return result


@app.get("/api/classes/{code}")
def get_class(code: str):
    item = next((x for x in read_classes() if x["code"] == code.upper()), None)
    if not item:
        raise HTTPException(404, "Class code not found")
    return public_class(item)


@app.post("/api/classes/{code}/join")
def join_class(code: str, payload: JoinRequest):
    classes = read_classes()
    item = next((x for x in classes if x["code"] == code.upper()), None)
    if not item:
        raise HTTPException(404, "Class code not found")
    participant = {"uid": secrets.randbelow(2_000_000_000) + 1, "name": payload.name, "role": payload.role}
    item["participants"] = [x for x in item["participants"] if x["name"] != payload.name]
    item["participants"].append(participant)
    if payload.role == "teacher":
        item["status"] = "live"
    write_classes(classes)
    return {"classroom": public_class(item), "participant": participant}


@app.post("/api/meeting/join")
def join_demo_meeting(payload: MeetingJoinRequest):
    global active_meeting_id
    user = login_sessions.get(payload.session_token)
    if not user:
        raise HTTPException(401, "Please sign in again")
    meeting = meeting_sessions.get(active_meeting_id) if active_meeting_id else None
    if not meeting or meeting["status"] != "live":
        if user["role"] != "teacher":
            raise HTTPException(409, "The teacher has not started a live session yet")
        session_id = secrets.token_hex(5).upper()
        channel = f"classmind-{session_id.lower()}"
        meeting = {
            "id": session_id,
            "channel": channel,
            "title": "ClassMind Live Classroom",
            "subject": "AI co-teacher demonstration",
            "teacher": user,
            "participants": {},
            "status": "live",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "started_ts": time.time(),
            "ended_at": None,
        }
        meeting_sessions[session_id] = meeting
        active_meeting_id = session_id
        room_events[channel] = []
        room_signals[channel] = []
        room_policies[channel] = {"mode": "approval", "repeat_threshold": 2, "wait_seconds": 3}
    participant = {"uid": secrets.randbelow(2_000_000_000) + 1, "name": user["name"], "role": user["role"], "userId": user["id"]}
    meeting["participants"][user["id"]] = participant
    return {"classroom": public_meeting_session(meeting), "participant": participant}


@app.get("/api/meeting/{session_id}/report")
def get_meeting_report(session_id: str, session_token: str):
    if not login_sessions.get(session_token):
        raise HTTPException(401, "Please sign in again")
    report = session_reports.get(session_id)
    if not report:
        raise HTTPException(404, "Session report is not ready")
    return report


@app.post("/api/meeting/{session_id}/end")
async def end_meeting_session(session_id: str, session_token: str):
    global active_meeting_id
    user = login_sessions.get(session_token)
    meeting = meeting_sessions.get(session_id)
    if not user or user["role"] != "teacher":
        raise HTTPException(403, "Only the teacher can end the session")
    if not meeting:
        raise HTTPException(404, "Meeting session not found")
    if meeting["status"] == "ended":
        return session_reports[session_id]

    channel = meeting["channel"]
    agent_id = active_agent_channels.get(channel)
    transcript = []
    if agent_id and agent_id in agent_sessions:
        try:
            history = await asyncio.to_thread(agent_sessions[agent_id].get_history)
            transcript = normalize_agent_history(history)
        except Exception:
            transcript = []
        try:
            await asyncio.to_thread(agent_sessions[agent_id].stop)
        finally:
            agent_sessions.pop(agent_id, None)
            active_agent_channels.pop(channel, None)
            agent_channel_by_id.pop(agent_id, None)

    ended_at = datetime.now(timezone.utc).isoformat()
    duration_seconds = max(1, int(time.time() - meeting["started_ts"]))
    events = room_events.get(channel, [])
    chats = [event for event in events if event.get("type") == "chat"]
    confusion = [event for event in events if event.get("type") == "confusion"]
    suggestions = [event for event in events if event.get("type") == "agent_state" and event.get("state") == "suggesting"]
    spoken = [event for event in events if event.get("type") == "agent_state" and event.get("state") == "speaking"]
    participant_names = sorted({participant["name"] for participant in meeting["participants"].values()})
    report = {
        "session_id": session_id,
        "title": meeting["title"],
        "subject": meeting["subject"],
        "started_at": meeting["started_at"],
        "ended_at": ended_at,
        "duration_seconds": duration_seconds,
        "participants": participant_names,
        "participant_count": len(participant_names),
        "chat_messages": len(chats),
        "confusion_signals": len(confusion),
        "suggestions": len(suggestions),
        "spoken_interventions": len(spoken),
        "transcript_entries": len(transcript),
        "transcript": transcript[-30:],
        "highlights": [
            f"{len(participant_names)} participant(s) joined the session.",
            f"{len(chats)} session-specific chat message(s) were exchanged.",
            f"ClassMind observed {len(confusion)} confusion signal(s) and produced {len(suggestions)} suggestion(s).",
            f"{len(spoken)} teacher-approved or automatic intervention(s) were spoken.",
        ],
    }
    meeting["status"] = "ended"
    meeting["ended_at"] = ended_at
    session_reports[session_id] = report
    if active_meeting_id == session_id:
        active_meeting_id = None
    await room_hub.broadcast(session_id, {"type": "session_ended", "report": report})
    return report


@app.post("/api/classes/{code}/end")
def end_class(code: str):
    classes = read_classes()
    item = next((x for x in classes if x["code"] == code.upper()), None)
    if not item:
        raise HTTPException(404, "Class code not found")
    item["status"] = "completed"
    write_classes(classes)
    return public_class(item)


async def register_confusion_signal(channel: str, room_code: str, user: dict):
    now = time.time()
    signals = room_signals.setdefault(channel, [])
    signals.append({"user_id": user["id"], "at": now})
    room_signals[channel] = [signal for signal in signals if now - signal["at"] <= 90]
    policy = room_policies.get(channel, {"mode": "approval", "repeat_threshold": 2, "wait_seconds": 3})
    unique_students = {signal["user_id"] for signal in room_signals[channel]}
    count = len(unique_students)
    if count < policy["repeat_threshold"]:
        event = {
            "type": "agent_state",
            "state": "waiting",
            "message": f"{count} independent signal(s); waiting for {policy['repeat_threshold']} before intervening",
        }
        room_events.setdefault(channel, []).append(event)
        await room_hub.broadcast(room_code, event)
        return

    event = {
        "type": "agent_state",
        "state": "waiting",
        "message": f"Threshold reached; observing for {policy['wait_seconds']} seconds before intervening",
    }
    room_events.setdefault(channel, []).append(event)
    await room_hub.broadcast(room_code, event)
    task = room_evaluation_tasks.get(channel)
    if not task or task.done():
        room_evaluation_tasks[channel] = asyncio.create_task(
            evaluate_confusion_after_wait(channel, room_code, policy.copy())
        )


async def evaluate_confusion_after_wait(channel: str, room_code: str, policy: dict):
    try:
        await asyncio.sleep(policy["wait_seconds"])
        now = time.time()
        valid = [signal for signal in room_signals.get(channel, []) if now - signal["at"] <= 90]
        unique_students = {signal["user_id"] for signal in valid}
        if len(unique_students) < policy["repeat_threshold"]:
            return
        suggestion = (
            "Let’s pause for a quick check. Tell me which step feels unclear, and we’ll work through one example together."
        )
        event = {
            "type": "agent_state",
            "state": "suggesting",
            "message": f"{len(unique_students)} independent signals persisted after the wait window",
            "suggestion": suggestion,
        }
        room_events.setdefault(channel, []).append(event)
        await room_hub.broadcast(room_code, event)
        if policy.get("mode") == "automatic":
            agent_id = active_agent_channels.get(channel)
            session = agent_sessions.get(agent_id) if agent_id else None
            if session:
                await asyncio.to_thread(session.say, suggestion)
                speaking = {
                    "type": "agent_state",
                    "state": "speaking",
                    "message": "Automatic policy approved the intervention",
                }
                room_events[channel].append(speaking)
                await room_hub.broadcast(room_code, speaking)
        room_signals[channel] = []
    finally:
        room_evaluation_tasks.pop(channel, None)


@app.websocket("/api/meeting/{session_id}/events")
async def class_events(websocket: WebSocket, session_id: str, session: str = ""):
    user = login_sessions.get(session)
    if not user:
        await websocket.close(code=4401)
        return
    meeting = meeting_sessions.get(session_id)
    if not meeting or meeting["status"] != "live":
        await websocket.close(code=4404)
        return
    channel = meeting["channel"]
    await room_hub.connect(session_id, websocket)
    try:
        while True:
            message = await websocket.receive_json()
            message["user"] = user
            message["sent_at"] = datetime.now(timezone.utc).isoformat()
            event_type = message.get("type")
            if event_type in {"intervention", "chat", "hand_raise", "confusion", "agent_state"}:
                room_events.setdefault(channel, []).append(message)
                await room_hub.broadcast(session_id, message)
                if event_type == "confusion":
                    await register_confusion_signal(channel, session_id, user)
    except WebSocketDisconnect:
        room_hub.disconnect(session_id, websocket)


@app.get("/api/agora/token")
def agora_token(channel: str = "classmind-demo", uid: int = 0, session_token: str = ""):
    user = login_sessions.get(session_token)
    if not user:
        raise HTTPException(401, "Please sign in again")
    app_id = os.getenv("AGORA_APP_ID")
    certificate = os.getenv("AGORA_APP_CERTIFICATE")
    if not app_id or not certificate:
        raise HTTPException(503, "Agora credentials are not configured")
    try:
        from agora_token_builder import RtcTokenBuilder

        expires_at = int(time.time()) + 3600
        # Both roles publish audio in the interactive classroom. The application
        # role still controls camera, agent lifecycle, and teaching policy.
        role_publisher = 1
        token = RtcTokenBuilder.buildTokenWithUid(
            app_id, certificate, channel, uid, role_publisher, expires_at
        )
        return {
            "appId": app_id,
            "token": token,
            "channel": channel,
            "uid": uid,
            "expiresAt": expires_at,
            "role": user["role"],
            "rtcRole": "publisher",
            "media": "audio_video" if user["role"] == "teacher" else "audio",
        }
    except Exception as exc:
        raise HTTPException(500, f"Could not create Agora token: {exc}")
