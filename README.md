# ClassMind for Agora

ClassMind is an AI co-teacher that joins an Agora classroom as a real participant. Teachers and students enter the same live session while ClassMind listens, transcribes, answers chat questions, detects repeated confusion, and follows a teacher-controlled intervention policy.

## Current capabilities

- Teacher and student sign-in with role-aware controls.
- Agora audio/video classroom with student mute and unmute.
- A real Agora Conversational AI agent powered by Gemini Live.
- Session-specific chat with `@ClassMind` answers.
- Live user and ClassMind transcription.
- Wait-before-intervening logic based on independent student signals.
- Teacher approval, automatic, and muted intervention modes.
- A unique Agora channel and clean event stream for every class session.
- End-of-session report with duration, participants, chat activity, learning signals, interventions, and transcript preview.

## Stack

- React + Vite
- FastAPI
- Agora Web SDK and Agora AgentKit
- Gemini Live and Gemini text generation

## Run locally

1. Copy `.env.example` to `backend/.env` and add your Agora and Gemini credentials.

2. Start the API:

   ```bash
   cd backend
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   uvicorn app.main:app --reload --port 8000
   ```

3. Start the React app in another terminal:

   ```bash
   cd frontend
   npm install
   npm run dev
   ```

4. Open `http://localhost:5173` in Chrome. Use separate browser profiles or Incognito windows to test teacher and student roles on one computer.

## Configuration

Backend secrets stay in `backend/.env` and must never be committed:

- `AGORA_APP_ID` and `AGORA_APP_CERTIFICATE` mint short-lived RTC tokens.
- `AGORA_CUSTOMER_ID` and `AGORA_CUSTOMER_SECRET` authorize Agora AgentKit.
- `GEMINI_API_KEY` powers the live voice agent and ClassMind chat.
- `FRONTEND_ORIGIN` controls the allowed frontend origin.

For a separately hosted frontend, copy `frontend/.env.example` to `frontend/.env` and set `VITE_API_URL` to the public HTTPS backend URL.

## Multi-user testing

Local testing on one computer does not require hosting. Use different browser profiles so each participant has separate local storage. Testing across different laptops or phones should use an HTTPS frontend and backend (or a secure HTTPS development tunnel) because browsers require a secure context for microphone and camera access.
