# Jarvis — One companion. Every device.

**Live:** [https://jarvis-kumar-shaurya.vercel.app/](https://jarvis-kumar-shaurya.vercel.app/) — landing page at `/`, the app at `/mobile/`

## What it is

Jarvis is a personal AI assistant that lives entirely in the cloud. Open the web app, sign in with Google, add your own free Gemini API key, and start chatting. Your chats, notes, memories, and reminders are stored per user in the cloud, so the same account shows the same state on your laptop, phone, or tablet.

There is no shared server API key: every user brings their own Gemini key (free from Google AI Studio), so nobody can spend anyone else’s quota.

**Current status (December 2026):** Jarvis is live and usable today, and it is still in active development — it is not a finished product yet. The features listed below as available now are the ones you can use; anything still being worked on is marked as in development.

## Features

- **Chat that remembers the thread** — Jarvis keeps your conversation history, so it can follow up and answer in context.
- **Streaming replies** — replies appear as they are written, so you can start reading before Jarvis has finished.
- **Quick-action shortcuts** — save up to 20 prompts you use often and send any of them with one tap from the chat view.
- **Recurring reminders and today's briefing** — reminders can repeat daily or weekly, and a Today's briefing card in the Companion lets you read the day's briefing and listen to it with the Listen button.
- **35 tools** — files and notes, reminders, user-approved memory, web search, daily briefing, browser help on domains you approve, and read-only Google apps (Gmail, Calendar, Drive, Docs, Sheets, Slides, Contacts, Tasks, Forms).
- **Wake word "Hey Jarvis"** — opt-in voice wake-up in the Companion. It listens only while the tab is open and only when you turn it on in Settings.
- **Companion app** — the app at `/mobile/` (also `/companion/`): chat, voice input with spoken replies you can pause, replay, and follow with live progress, an editable transcript, stop control, a 3-step setup wizard, synced chat history, an installable app, and a virtual-human avatar that shows what Jarvis is doing right now.
- **Devices that work together** — link your phone, tablet, and laptop with a one-time 6-digit code, then send a command from one device and have it run on another. Tablets can send commands too, and a paired laptop can be controlled from the Companion — volume, brightness, and Wi-Fi status.
- **Push notifications (opt-in)** — due reminders reach you even when the app is closed, and a daily briefing arrives every morning at 7:00 AM India time. Both are off until you turn them on in Settings.
- **Chrome extension** — "Jarvis Companion" reads the page you choose and summarises it, now through the cloud app. Connect it with a token from Settings → Browser extension.
- **Landing page** — a black-hole themed homepage at `/` with live backend status.
- **Confirmations first** — anything that changes your data asks for your approval before it happens, and every action is logged for you to review.
- **Safety by design** — Jarvis never submits forms, quizzes, exams, or purchases, and never asks you to share passwords or API keys in chat.

## What's available now — and what's next

- **Available now, in the cloud app** — chat with history, streaming replies, quick-action shortcuts, voice input with spoken replies, files and notes, reminders (including daily and weekly repeats), memory, web search, daily briefing, browser help on domains you approve, read-only Google apps, push notifications, and the Chrome extension.
- **Available with a paired laptop** — phone → laptop commands, laptop → phone actions, and device controls (volume, brightness, Wi-Fi status).
- **In development** — choosing between several paired devices (one laptop can be paired at a time today).

## How to start

1. **Open the app** — the Companion at `/mobile/` (or the landing page at `/`, then "Open Companion").
2. **Sign in with Google** — one tap. Google handles sign-in; no password is typed into Jarvis.
3. **Add your free Gemini key** — Settings → Your Gemini key. Get one free from [Google AI Studio](https://aistudio.google.com/) (Get API key → copy → paste → Save). Your key is encrypted on the server and never shown again.
4. **Start chatting** — ask questions, take notes, set reminders, get a briefing. Sign in on another device and everything is there.

## Usage limits

- **30 Gemini calls per hour, 100 per day, per user** — a guard against runaway use, even with your own key.
- **First reply can take a few seconds** — the app wakes up after being idle. Your sign-in and data are unaffected.

## Privacy

- Sign-in is required for everything except the public health check and the sign-in flow itself — without it, nothing loads.
- You only ever see your own data. Your chats, notes, memories, and reminders belong to your Google account alone.
- Your Gemini key is encrypted, never shown again, and never shared with anyone.
- No telemetry. Push notifications are opt-in: due reminders and the daily briefing are sent only if you turn them on in Settings, and only about your own reminders and notes.
- Chat text is sent to Gemini only when you ask, using your own key.
- Jarvis never asks for your passwords, API keys, or card details in chat — and never submits anything in your name.

## Things to know

- **Google apps in the cloud app** — Gmail, Calendar, Drive, Docs, Sheets, Slides, Contacts, Tasks, and Forms are available read-only from Settings → Connectors. If you connected Google before, reconnect once to grant the new read-only access.
- **Windows-only features** (like opening apps on your laptop) do not work in the cloud app — they need the paired laptop.
- **Browser help** works only on domains you approve, and never submits forms or completes checkouts.
- **Wake word works while the tab is open** — "Hey Jarvis" listens in the Companion tab (Chrome) and only when you turn it on in Settings. It is not an always-on background listener.
- **Notifications need opt-in** — turn on reminders and the daily briefing in Settings → Notifications; otherwise nothing is pushed.

## If something goes wrong

- **Chat replies "add your Gemini key"** — no key is saved for your account yet. Go to Settings → Your Gemini key, paste a key from [Google AI Studio](https://aistudio.google.com/), and save it.
- **"Sign-in required"** — your session expired (24 hours). Sign in with Google again from Settings.
- **"Too many requests"** — you hit the hourly or daily cap. Wait a bit and try again.

## Author

**Kumar Shaurya**

- GitHub: [https://github.com/Kshaurya-07](https://github.com/Kshaurya-07)
