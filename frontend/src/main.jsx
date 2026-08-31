import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  BrainCircuit,
  Check,
  ChevronRight,
  CircleStop,
  Clock3,
  Hand,
  LogOut,
  MessageSquare,
  Mic,
  MicOff,
  Radio,
  RotateCcw,
  Send,
  ShieldCheck,
  Sparkles,
  Subtitles,
  Users,
  Video,
  VideoOff,
  X,
} from "lucide-react";
import "./styles.css";
const API = import.meta.env.VITE_API_URL || "http://localhost:8000";
function App() {
  const [auth, setAuth] = useState(() => {
      try {
        return JSON.parse(localStorage.getItem("classmind_auth"));
      } catch {
        return null;
      }
    }),
    [screen, setScreen] = useState(auth ? "lobby" : "login"),
    [room, setRoom] = useState(null),
    [rtc, setRtc] = useState(null),
    [remoteUsers, setRemoteUsers] = useState([]),
    [muted, setMuted] = useState(false),
    [cameraOff, setCameraOff] = useState(false),
    [joining, setJoining] = useState(false),
    [socket, setSocket] = useState(null),
    [events, setEvents] = useState([]),
    [agent, setAgent] = useState(null),
    [panel, setPanel] = useState("chat"),
    [agentState, setAgentState] = useState({
      state: "offline",
      message: "Not connected",
    }),
    [policy, setPolicy] = useState({
      mode: "approval",
      repeat_threshold: 2,
      wait_seconds: 3,
    }),
    [history, setHistory] = useState([]),
    [report, setReport] = useState(null),
    [toast, setToast] = useState("");
  const rtcRef = useRef(null),
    socketRef = useRef(null);
  useEffect(() => {
    if (!auth?.sessionToken) return;
    let cancelled = false;
    fetch(
      `${API}/api/auth/session?session_token=${encodeURIComponent(auth.sessionToken)}`,
    ).then(async (response) => {
      if (!response.ok && !cancelled) {
        localStorage.removeItem("classmind_auth");
        setAuth(null);
        setScreen("login");
        setToast("Your session expired. Please sign in again.");
      }
    });
    return () => {
      cancelled = true;
    };
  }, []);
  useEffect(() => {
    return () => {
      rtcRef.current?.audioTrack?.close();
      rtcRef.current?.videoTrack?.close();
      void rtcRef.current?.client?.leave();
      socketRef.current?.close();
    };
  }, []);
  useEffect(() => {
    if (!agent?.agentId) return;
    const poll = setInterval(async () => {
      try {
        const r = await fetch(`${API}/api/agent/${agent.agentId}/history`);
        if (r.ok) {
          const d = await r.json();
          setHistory(normalizeHistory(d.history));
        }
      } catch {}
    }, 2500);
    return () => clearInterval(poll);
  }, [agent]);
  async function login(name, role) {
    const r = await fetch(`${API}/api/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, role }),
    });
    if (!r.ok)
      throw Error("Could not sign in. Check that the server is running.");
    const d = await r.json();
    localStorage.setItem("classmind_auth", JSON.stringify(d));
    setAuth(d);
    setScreen("lobby");
  }
  function logout() {
    localStorage.removeItem("classmind_auth");
    setAuth(null);
    setScreen("login");
  }
  async function joinMeeting() {
    setJoining(true);
    try {
      const joined = await fetch(`${API}/api/meeting/join`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_token: auth.sessionToken }),
      });
      if (!joined.ok) {
        const problem = await joined.json();
        if (joined.status === 401) logout();
        throw Error(problem.detail || "Could not join the meeting");
      }
      const data = await joined.json(),
        channel = data.classroom.channel,
        sessionId = data.classroom.session_id,
        tokenRes = await fetch(
          `${API}/api/agora/token?channel=${encodeURIComponent(channel)}&uid=${data.participant.uid}&session_token=${encodeURIComponent(auth.sessionToken)}`,
        );
      if (!tokenRes.ok) throw Error("Agora authorization failed");
      const cfg = await tokenRes.json(),
        { default: AgoraRTC } = await import("agora-rtc-sdk-ng"),
        client = AgoraRTC.createClient({ mode: "rtc", codec: "vp8" }),
        sync = () => setRemoteUsers([...client.remoteUsers]);
      client.on("user-joined", sync);
      client.on("user-left", sync);
      client.on("user-unpublished", sync);
      client.on("user-published", async (u, t) => {
        await client.subscribe(u, t);
        if (t === "audio") u.audioTrack?.play();
        sync();
      });
      await deadline(
        client.join(cfg.appId, cfg.channel, cfg.token, cfg.uid),
        12000,
        "Agora connection timed out. Use Chrome.",
      );
      let audioTrack = null,
        videoTrack = null,
        mediaWarning = "";
      if (auth.user.role === "teacher") {
        [audioTrack, videoTrack] =
          await AgoraRTC.createMicrophoneAndCameraTracks();
        await client.publish([audioTrack, videoTrack]);
      } else {
        try {
          audioTrack = await AgoraRTC.createMicrophoneAudioTrack();
          await client.publish(audioTrack);
        } catch {
          mediaWarning =
            "You joined, but your microphone is blocked. Allow microphone access and rejoin to speak.";
        }
      }
      const rtcConnection = { client, audioTrack, videoTrack, uid: cfg.uid };
      rtcRef.current = rtcConnection;
      setRtc(rtcConnection);
      setRemoteUsers([...client.remoteUsers]);
      setRoom(data.classroom);
      setEvents([]);
      setHistory([]);
      const ws = new WebSocket(
        `${API.replace(/^http/, "ws")}/api/meeting/${sessionId}/events?session=${encodeURIComponent(auth.sessionToken)}`,
      );
      ws.onmessage = (e) => {
        const evt = JSON.parse(e.data);
        setEvents((o) => [...o, evt].slice(-120));
        if (evt.type === "agent_state") setAgentState(evt);
        if (evt.type === "policy") setPolicy(evt.policy);
        if (evt.type === "session_ended" && auth.user.role === "student") {
          setToast("The teacher ended this session.");
          void leaveRtcOnly();
        }
      };
      socketRef.current = ws;
      setSocket(ws);
      let active = await fetch(
        `${API}/api/agent/status?channel=${encodeURIComponent(channel)}`,
      ).then((r) => r.json());
      if (auth.user.role === "teacher" && !active.agentId) {
        const ar = await fetch(`${API}/api/agent/start`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            channel,
            session_token: auth.sessionToken,
          }),
        });
        if (!ar.ok) throw Error((await ar.json()).detail);
        active = await ar.json();
      }
      setAgent(active.agentId ? active : null);
      setAgentState({
        state: active.agentId ? "listening" : "waiting",
        message: active.agentId
          ? "Listening without interrupting"
          : "Waiting for teacher to start ClassMind",
      });
      const existing = await fetch(
        `${API}/api/meeting/events?session_id=${sessionId}&session_token=${encodeURIComponent(auth.sessionToken)}`,
      ).then((r) => r.json());
      setEvents(existing.events || []);
      setPolicy(existing.policy || policy);
      setScreen("meeting");
      setMuted(false);
      setToast(mediaWarning || `${auth.user.role} joined the Agora room`);
    } catch (e) {
      setToast(e.message || "Could not join");
    } finally {
      setJoining(false);
    }
  }
  async function leaveRtcOnly(nextScreen = "lobby") {
    const connection = rtcRef.current;
    connection?.audioTrack?.close();
    connection?.videoTrack?.close();
    await connection?.client?.leave();
    socketRef.current?.close();
    rtcRef.current = null;
    socketRef.current = null;
    setRtc(null);
    setSocket(null);
    setAgent(null);
    setEvents([]);
    setHistory([]);
    setRoom(null);
    setScreen(nextScreen);
  }
  async function leave() {
    try {
      if (auth.user.role === "teacher") {
        const response = await fetch(
          `${API}/api/meeting/${room.session_id}/end?session_token=${encodeURIComponent(auth.sessionToken)}`,
          { method: "POST" },
        );
        if (!response.ok) throw Error("Could not generate the session report");
        const result = await response.json();
        setToast("");
        setReport(result);
        await leaveRtcOnly("report");
      } else {
        await leaveRtcOnly("lobby");
      }
    } catch (error) {
      setToast(error.message || "Could not leave the session cleanly");
    }
  }
  function sendEvent(e) {
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(e));
  }
  async function askAgent(message) {
    await fetch(`${API}/api/agent/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message,
        agent_id: agent?.agentId || "",
        channel: room.channel,
        session_token: auth.sessionToken,
      }),
    });
  }
  async function approveAndSpeak(text) {
    if (!agent?.agentId || !text) return;
    const response = await fetch(`${API}/api/agent/speak`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        agent_id: agent.agentId,
        text,
        session_token: auth.sessionToken,
      }),
    });
    if (!response.ok) throw Error("ClassMind could not speak");
  }
  async function updatePolicy(next) {
    setPolicy(next);
    await fetch(
      `${API}/api/meeting/policy?session_id=${room.session_id}&session_token=${encodeURIComponent(auth.sessionToken)}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(next),
      },
    );
  }
  function toggleMute() {
    if (!rtc?.audioTrack) return;
    rtc.audioTrack.setMuted(!muted);
    setMuted(!muted);
  }
  function toggleCamera() {
    rtc?.videoTrack?.setMuted(!cameraOff);
    setCameraOff(!cameraOff);
  }
  return (
    <div className="app">
      <Header auth={auth} screen={screen} onLogout={logout} />
      <main>
        {screen === "login" && <Login onLogin={login} />}{" "}
        {screen === "lobby" && (
          <Lobby
            auth={auth}
            joining={joining}
            onJoin={joinMeeting}
            onLogout={logout}
          />
        )}{" "}
        {screen === "meeting" && (
          <Meeting
            auth={auth}
            room={room}
            rtc={rtc}
            remoteUsers={remoteUsers}
            agent={agent}
            muted={muted}
            cameraOff={cameraOff}
            panel={panel}
            setPanel={setPanel}
            events={events}
            history={history}
            agentState={agentState}
            policy={policy}
            onPolicy={updatePolicy}
            onSend={sendEvent}
            onAskAgent={askAgent}
            onSpeak={approveAndSpeak}
            onMute={toggleMute}
            onCamera={toggleCamera}
            onLeave={leave}
          />
        )}
        {screen === "report" && report && (
          <SessionReport
            report={report}
            onNewSession={() => {
              setReport(null);
              setScreen("lobby");
            }}
          />
        )}
      </main>
      {toast && (
        <div className="toast">
          <Check size={17} />
          {toast}
          <button onClick={() => setToast("")}>
            <X size={15} />
          </button>
        </div>
      )}
    </div>
  );
}
function Login({ onLogin }) {
  const [name, setName] = useState(""),
    [role, setRole] = useState("student"),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  return (
    <section className="auth-page">
      <div className="auth-copy">
        <span className="kicker">
          <Sparkles />
          Agora Conversational AI
        </span>
        <h1>
          An AI co-teacher
          <br />
          <em>inside the call.</em>
        </h1>
        <p>
          ClassMind joins the Agora room, listens patiently, supports chat, and
          responds at the right learning moment.
        </p>
      </div>
      <form
        className="auth-card"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError("");
          try {
            await onLogin(name, role);
          } catch (e) {
            setError(e.message || "Could not sign in");
          } finally {
            setBusy(false);
          }
        }}
      >
        <div className="card-icon">
          <BrainCircuit />
        </div>
        <h2>Sign in to ClassMind</h2>
        <p>Choose the role you will use in the meeting.</p>
        <label>
          Display name
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Your name"
            required
          />
        </label>
        <div className="role-picker">
          <button
            type="button"
            className={role === "teacher" ? "selected" : ""}
            onClick={() => setRole("teacher")}
          >
            <ShieldCheck />
            Teacher<small>Publish audio/video and manage AI</small>
          </button>
          <button
            type="button"
            className={role === "student" ? "selected" : ""}
            onClick={() => setRole("student")}
          >
            <Users />
            Student<small>Use microphone, chat and signal confusion</small>
          </button>
        </div>
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        <button className="primary wide" disabled={busy}>
          {busy ? "Signing in…" : "Continue"}
          <ChevronRight />
        </button>
      </form>
    </section>
  );
}
function Lobby({ auth, joining, onJoin, onLogout }) {
  return (
    <section className="lobby">
      <span className="kicker">
        <Radio />
        Meeting ready
      </span>
      <h1>ClassMind Live Classroom</h1>
      <p>
        Signed in as <b>{auth.user.name}</b> ·{" "}
        <span className="role-chip">{auth.user.role}</span>
      </p>
      <div className="lobby-card">
        <div className="preview">
          <div className="initials">{initials(auth.user.name)}</div>
          <span>
            {auth.user.role === "teacher"
              ? "Your camera starts after joining"
              : "Your microphone starts after joining"}
          </span>
        </div>
        <div className="lobby-info">
          <h2>AI co-teacher demonstration</h2>
          <ul>
            <li>Agora RTC room</li>
            <li>Gemini Live voice agent</li>
            <li>Chat and live transcript sidebar</li>
          </ul>
          <button className="primary wide" onClick={onJoin} disabled={joining}>
            {joining ? "Joining Agora…" : "Join meeting"}
            <ChevronRight />
          </button>
          <button className="text-button" onClick={onLogout}>
            Switch account
          </button>
        </div>
      </div>
    </section>
  );
}
function Meeting(p) {
  const {
      auth,
      room,
      rtc,
      remoteUsers,
      agent,
      muted,
      cameraOff,
      panel,
      setPanel,
      events,
      history,
      agentState,
      policy,
      onPolicy,
      onSend,
      onAskAgent,
      onSpeak,
      onMute,
      onCamera,
      onLeave,
    } = p,
    agentRemote = remoteUsers.find((u) => String(u.uid) === "9001"),
    humans = remoteUsers.filter((u) => String(u.uid) !== "9001");
  return (
    <section className="meeting">
      <div className="meeting-top">
        <div>
          <span className="kicker">
            <Radio />
            Live · {auth.user.role} · session {room.session_id}
          </span>
          <h1>ClassMind Live Classroom</h1>
        </div>
        <div className="meeting-status">
          <span>
            <i />
            {humans.length + 1 + (agentRemote ? 1 : 0)} participants
          </span>
          <button className="danger" onClick={onLeave}>
            <CircleStop />
            {auth.user.role === "teacher" ? "End session" : "Leave"}
          </button>
        </div>
      </div>
      <div className="meeting-body">
        <div className="stage">
          <div className="tiles">
            <Tile
              name={`You · ${auth.user.role}`}
              letters={initials(auth.user.name)}
              track={rtc?.videoTrack}
              cameraOff={cameraOff}
            />
            {humans.map((u) => (
              <Tile
                key={u.uid}
                name={`Participant ${u.uid}`}
                letters={String(u.uid).slice(-2)}
                track={u.videoTrack}
              />
            ))}
            <Tile
              name={`ClassMind AI · ${agentRemote ? "connected" : "joining"}`}
              letters="AI"
              track={agentRemote?.videoTrack}
              bot
              state={agentState.state}
            />
          </div>
          <div className="controls">
            <button
              className={muted || !rtc?.audioTrack ? "off" : ""}
              onClick={onMute}
              disabled={!rtc?.audioTrack}
              title={
                rtc?.audioTrack
                  ? undefined
                  : "Microphone permission is unavailable"
              }
            >
              {muted || !rtc?.audioTrack ? <MicOff /> : <Mic />}
              <span>
                {!rtc?.audioTrack
                  ? "Mic unavailable"
                  : muted
                    ? "Unmute"
                    : "Mute"}
              </span>
            </button>
            {auth.user.role === "teacher" && (
              <>
                <button className={cameraOff ? "off" : ""} onClick={onCamera}>
                  {cameraOff ? <VideoOff /> : <Video />}
                  <span>{cameraOff ? "Camera on" : "Camera off"}</span>
                </button>
              </>
            )}{" "}
            {auth.user.role === "student" && (
              <>
                <button onClick={() => onSend({ type: "hand_raise" })}>
                  <Hand />
                  <span>Raise hand</span>
                </button>
                <button onClick={() => onSend({ type: "confusion" })}>
                  <BrainCircuit />
                  <span>I’m confused</span>
                </button>
              </>
            )}
            <button
              className={panel === "chat" ? "active" : ""}
              onClick={() => setPanel("chat")}
            >
              <MessageSquare />
              <span>Chat</span>
            </button>
            <button
              className={panel === "transcript" ? "active" : ""}
              onClick={() => setPanel("transcript")}
            >
              <Subtitles />
              <span>Transcript</span>
            </button>
          </div>
        </div>
        <Sidebar
          auth={auth}
          panel={panel}
          setPanel={setPanel}
          events={events}
          history={history}
          agent={agent}
          agentState={agentState}
          policy={policy}
          onPolicy={onPolicy}
          onSend={onSend}
          onAskAgent={onAskAgent}
          onSpeak={onSpeak}
        />
      </div>
    </section>
  );
}
function Tile({ name, letters, track, cameraOff, bot, state }) {
  const ref = useRef(null);
  useEffect(() => {
    if (track && ref.current && !cameraOff) {
      track.play(ref.current);
      return () => track.stop();
    }
  }, [track, cameraOff]);
  return (
    <article className={`tile ${bot ? "bot" : ""}`}>
      <div ref={ref} className="video-area">
        {(!track || cameraOff) && <div className="tile-avatar">{letters}</div>}
      </div>
      <div className="tile-label">
        <span>{name}</span>
        {bot && <b className={`agent-dot ${state}`} />}
      </div>
    </article>
  );
}
function Sidebar(p) {
  const {
    auth,
    panel,
    setPanel,
    events,
    history,
    agent,
    agentState,
    policy,
    onPolicy,
    onSend,
    onAskAgent,
    onSpeak,
  } = p;
  return (
    <aside className="sidebar">
      <nav>
        <button
          className={panel === "chat" ? "active" : ""}
          onClick={() => setPanel("chat")}
        >
          <MessageSquare />
          Chat
        </button>
        <button
          className={panel === "transcript" ? "active" : ""}
          onClick={() => setPanel("transcript")}
        >
          <Subtitles />
          Transcript
        </button>
        <button
          className={panel === "agent" ? "active" : ""}
          onClick={() => setPanel("agent")}
        >
          <BrainCircuit />
          ClassMind
        </button>
      </nav>
      {panel === "chat" && (
        <Chat events={events} onSend={onSend} onAskAgent={onAskAgent} />
      )}{" "}
      {panel === "transcript" && (
        <Transcript history={history} events={events} />
      )}{" "}
      {panel === "agent" && (
        <AgentPanel
          role={auth.user.role}
          agent={agent}
          state={agentState}
          policy={policy}
          onPolicy={onPolicy}
          onAskAgent={onAskAgent}
          onSpeak={onSpeak}
        />
      )}
    </aside>
  );
}
function Chat({ events, onSend, onAskAgent }) {
  const [text, setText] = useState(""),
    chats = events.filter((e) =>
      ["chat", "hand_raise", "confusion"].includes(e.type),
    );
  async function submit(e) {
    e.preventDefault();
    const m = text.trim();
    if (!m) return;
    onSend({ type: "chat", message: m });
    setText("");
    if (m.toLowerCase().includes("@classmind"))
      await onAskAgent(m.replace(/@classmind/gi, "").trim());
  }
  return (
    <div className="side-content">
      <div className="side-heading">
        <h2>In-call messages</h2>
        <p>Type @ClassMind to ask the AI.</p>
      </div>
      <div className="messages">
        {chats.length ? (
          chats.map((e, i) => (
            <div
              className={`message ${e.user?.role === "agent" ? "agent-message" : ""}`}
              key={i}
            >
              <div>
                <b>{e.user?.name || "Participant"}</b>
                <small>{e.user?.role}</small>
              </div>
              <p>
                {e.type === "hand_raise"
                  ? "Raised a hand"
                  : e.type === "confusion"
                    ? "Needs clarification"
                    : e.message}
              </p>
            </div>
          ))
        ) : (
          <Empty text="No messages yet" />
        )}
      </div>
      <form className="composer" onSubmit={submit}>
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Message everyone or @ClassMind"
        />
        <button>
          <Send />
        </button>
      </form>
    </div>
  );
}
function Transcript({ history, events }) {
  const signals = events
    .filter((e) => e.type === "agent_state")
    .filter(
      (event, index, all) =>
        index === 0 ||
        event.state !== all[index - 1].state ||
        event.message !== all[index - 1].message,
    );
  return (
    <div className="side-content">
      <div className="side-heading">
        <h2>Live transcription</h2>
        <p>Gemini Live user and agent transcripts.</p>
      </div>
      <div className="transcript-feed">
        {history.length ? (
          history.map((h, i) => (
            <div className="transcript-line" key={i}>
              <span>{h.role}</span>
              <p>{h.text}</p>
            </div>
          ))
        ) : (
          <Empty text="Waiting for someone to speak…" />
        )}
      </div>
      <div className="state-log">
        {signals.slice(-3).map((s, i) => (
          <span key={i}>
            <i className={s.state} />
            {s.state}: {s.message}
          </span>
        ))}
      </div>
    </div>
  );
}
function AgentPanel({
  role,
  agent,
  state,
  policy,
  onPolicy,
  onAskAgent,
  onSpeak,
}) {
  const copy = {
    offline: "Not in the room",
    listening: "Listening without interrupting",
    waiting: "Waiting for repeated evidence",
    suggesting: "Intervention threshold reached",
    speaking: "Speaking to the class",
  };
  return (
    <div className="side-content">
      <div className="agent-card">
        <div className="agent-orb">AI</div>
        <div>
          <h2>ClassMind AI</h2>
          <p>{agent ? "Agora participant UID 9001" : "Waiting for teacher"}</p>
        </div>
      </div>
      <div className="agent-state">
        <span className={`state-pill ${state.state}`}>{state.state}</span>
        <h3>{copy[state.state] || state.message}</h3>
        <p>{state.message}</p>
      </div>
      <div className="policy-box">
        <h3>Intervention policy</h3>
        <p>Listen first, wait for repetition, then follow the selected mode.</p>
        {role === "teacher" ? (
          <>
            <div className="mode-row">
              {["approval", "automatic", "muted"].map((m) => (
                <button
                  key={m}
                  className={policy.mode === m ? "selected" : ""}
                  onClick={() => onPolicy({ ...policy, mode: m })}
                >
                  {m}
                </button>
              ))}
            </div>
            <label>
              Repeated signals required <b>{policy.repeat_threshold}</b>
              <input
                type="range"
                min="1"
                max="5"
                value={policy.repeat_threshold}
                onChange={(e) =>
                  onPolicy({ ...policy, repeat_threshold: +e.target.value })
                }
              />
            </label>
            <button
              className="secondary wide"
              onClick={() =>
                onAskAgent(
                  "Several students are confused. Give one concise clarification and a check question.",
                )
              }
            >
              Ask ClassMind to clarify
            </button>
            {state.state === "suggesting" && state.suggestion && (
              <button
                className="primary wide"
                onClick={() => onSpeak(state.suggestion)}
              >
                <Mic />
                Approve &amp; speak
              </button>
            )}
          </>
        ) : (
          <p className="managed">Managed by the teacher</p>
        )}
      </div>
    </div>
  );
}
function SessionReport({ report, onNewSession }) {
  const metrics = [
    { icon: Users, value: report.participant_count, label: "Participants" },
    {
      icon: MessageSquare,
      value: report.chat_messages,
      label: "Chat messages",
    },
    {
      icon: BrainCircuit,
      value: report.confusion_signals,
      label: "Confusion signals",
    },
    {
      icon: Subtitles,
      value: report.transcript_entries,
      label: "Transcript entries",
    },
  ];
  return (
    <section className="report-page">
      <div className="report-hero">
        <span className="kicker">
          <Check />
          Session completed
        </span>
        <h1>Class report</h1>
        <p>
          Session {report.session_id} ·{" "}
          {formatDuration(report.duration_seconds)}
        </p>
      </div>
      <div className="report-metrics">
        {metrics.map(({ icon: Icon, value, label }) => (
          <article key={label}>
            <Icon />
            <strong>{value}</strong>
            <span>{label}</span>
          </article>
        ))}
      </div>
      <div className="report-columns">
        <article className="report-card">
          <h2>Session summary</h2>
          <ul>
            {report.highlights.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
          <div className="report-detail">
            <Clock3 />
            <span>
              Started {new Date(report.started_at).toLocaleString()} · Ended{" "}
              {new Date(report.ended_at).toLocaleTimeString()}
            </span>
          </div>
        </article>
        <article className="report-card transcript-report">
          <h2>Transcript preview</h2>
          {report.transcript.length ? (
            report.transcript.slice(-6).map((item, index) => (
              <div className="report-line" key={index}>
                <b>{item.role}</b>
                <p>{item.text}</p>
              </div>
            ))
          ) : (
            <Empty text="No spoken transcript was captured in this session" />
          )}
        </article>
      </div>
      <button className="primary report-action" onClick={onNewSession}>
        <RotateCcw />
        Start a new session
      </button>
    </section>
  );
}
function Empty({ text }) {
  return (
    <div className="empty-mini">
      <Sparkles />
      <span>{text}</span>
    </div>
  );
}
function Header({ auth, screen, onLogout }) {
  return (
    <header>
      <a className="brand" href="#">
        <span>
          <BrainCircuit />
        </span>
        ClassMind<small>for Agora</small>
      </a>
      <div className="header-right">
        {screen === "meeting" && (
          <span className="live">
            <i />
            Agora live
          </span>
        )}
        {auth && (
          <>
            <span className="user-badge">{initials(auth.user.name)}</span>
            {screen !== "meeting" && (
              <button
                className="logout"
                onClick={onLogout}
                aria-label="Sign out"
              >
                <LogOut />
              </button>
            )}
          </>
        )}
      </div>
    </header>
  );
}
function initials(n = "User") {
  return n
    .split(/\s+/)
    .map((x) => x[0])
    .join("")
    .slice(0, 2)
    .toUpperCase();
}
function deadline(p, ms, msg) {
  return Promise.race([
    p,
    new Promise((_, r) => setTimeout(() => r(Error(msg)), ms)),
  ]);
}
function normalizeHistory(raw) {
  const list = Array.isArray(raw)
    ? raw
    : raw?.contents || raw?.items || raw?.history || [];
  return list
    .map((x) => ({
      role: x.role || x.user_role || x.speaker || "speaker",
      text: x.text || x.content || x.transcript || JSON.stringify(x),
    }))
    .filter((x) => x.text);
}
function formatDuration(seconds = 0) {
  const minutes = Math.floor(seconds / 60);
  const remaining = seconds % 60;
  return minutes ? `${minutes}m ${remaining}s` : `${remaining}s`;
}
createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
