<div align="center">

<img src="docs/images/bmo-desk.jpg" alt="BMO on the desk at night, listening for 'hey bmo'" width="520">

# BMO

**A real-life BMO from *Adventure Time*: a living, talking, seeing companion built on a Raspberry Pi 5.**

Say "hey bmo" and it answers in BMO's voice, in English or Arabic, with a face that shows how it feels.
It recognises the people it knows, notices when you come home, remembers what you told it,
gets bored when ignored, plays pretend when it's alone, and writes its own diary every night.

![Raspberry Pi 5](https://img.shields.io/badge/Raspberry%20Pi-5%20%C2%B7%208%20GB-c51a4a)
![Python](https://img.shields.io/badge/Python-3.13-3776ab)
![Languages](https://img.shields.io/badge/speaks-English%20%2B%20Arabic-5bd68f)
![Status](https://img.shields.io/badge/status-alive-5bd68f)
[![Tests](https://github.com/ahmad3a4/bmo/actions/workflows/tests.yml/badge.svg)](https://github.com/ahmad3a4/bmo/actions/workflows/tests.yml)

</div>

---

## Contents

1. [Meet BMO](#meet-bmo)
2. [What BMO can do](#what-bmo-can-do)
3. [Voice commands](#voice-commands)
4. [How it works](#how-it-works)
5. [Performance](#performance)
6. [Hardware](#hardware)
7. [Installation](#installation)
8. [Configuration](#configuration)
9. [Windows PC control](#windows-pc-control)
10. [Data and privacy](#data-and-privacy)
11. [Project layout](#project-layout)
12. [Troubleshooting](#troubleshooting)
13. [Credits](#credits)

---

## Meet BMO

<p align="center">
<img src="docs/images/bmo-build.jpg" alt="The green 3D-printed BMO booting up" width="420"><br>
<em>The 3D-printed body during a boot. The arms and legs are part of the print.</em>
</p>

BMO is a 3D-printed BMO body with a Raspberry Pi 5 inside. The screen is its face, a USB microphone is its ears, a USB speaker is its voice and a Raspberry Pi camera is its eye. Everything BMO does is in this repository: hearing the wake word, understanding speech, thinking, talking, drawing its face, controlling the house, and the "inner life" that makes it feel alive.

### BMO's faces

The face is not a set of pictures. It is drawn live in code (`bmo/faces.py`), so it can blink, breathe, look around, ease smoothly from one expression to the next and move its mouth in time with speech. These are rendered directly from that code:

<img src="docs/images/bmo-faces.png" alt="Twelve of BMO's faces: idle, listening, thinking, talking, happy, laughing, excited, in love, sad, confused, music, sleepy">

There are 18 faces in total. Besides the 12 above: angry, upset, TV mode (square eyes), meme, camera and error. The brain can choose a face by ending its reply with a tag such as `[HAPPY]`, and some words in the reply also trigger one. Talking about music shows the headphones, and saying sorry shows the sad face.

---

## What BMO can do

### Talking and listening

- **Hands-free wake word.** A custom OpenWakeWord model listens for "hey bmo" all the time (`wakeword/hey bmo.onnx`). Without a wake word model, BMO falls back to push-to-talk with the Enter key.
- **Knows when you've finished.** Recording stops about a second after you stop talking. BMO decides this with webrtcvad speech detection on a filtered signal, not by loudness: the USB mic runs auto-gain and picks up fan rumble, so a volume threshold was never reliable. If it can't clearly tell, it listens for a fixed 3.5 seconds, and it keeps listening as long as you're still talking.
- **Hears quiet voices.** Every recording goes to speech-to-text, even when the voice was faint. Whisper's habit of "hearing" *Thank you.* in silence is filtered out, so false wakes end quietly instead of with a reply to nothing.
- **Interrupt it any time.** Saying "hey bmo" while it talks cuts it off and starts listening. While speaking, it uses a stricter wake threshold so its own voice can't wake it. Saying "stop", "cancel", "be quiet" or "shut up", or pressing Space, also interrupts.
- **Speech-to-text:** Groq's Whisper (`whisper-large-v3-turbo` for English, `whisper-large-v3` for Arabic and bilingual mode), with local Whisper as an offline fallback.
- **The brain:** Groq's `gpt-oss-120b` (or the faster `gpt-oss-20b`) with BMO's personality: short, playful, a little unhinged, and it swears back if you swear at it. A local Ollama model (`llama3.2:3b`) takes over if Groq is unreachable, and the conversation history is mirrored so nothing is lost when it switches.
- **The voice:** a custom Piper voice trained on BMO clips, run through sox for BMO's robot sound (pitch down, a short echo and a phaser). Piper runs inside BMO's own process, so a short reply starts playing in about half a second. Speech is lip-synced on the face, syllable by syllable.

### Conversation mode (no wake word)

Say "وضع المحادثة" / "خليك سامعني" or "conversation mode" and BMO stops waiting for "hey bmo". It answers whenever someone talks to it, so a back-and-forth flows like a normal conversation. Say "طفي وضع المحادثة" / "ارجع لكلمة التنبيه" or "stop conversation mode" to go back. The screen shows *وضع المحادثة: احكي معي عادي* while it's on.

Answering everything said in a room would be a disaster, so:
- **It finds speech itself.** The same webrtcvad detector that ends recordings runs on the wake-word loop's audio. It records in that same mic stream, starting a second before the speech began, so the first word isn't lost. Coughs and laughs under 0.4 s of speech are ignored.
- **It can't hear itself.** It doesn't listen while BMO talks (or for half a second after), while its lo-fi mode plays, or while a game or a reel is running. The log says why, e.g. `[CONVO] Not listening: relax mode is on.` Spotify doesn't pause it: the music plays on another device (the PC, a phone, the TV), which is often too far away for the mic to hear. When a song is loud enough to be caught, 15 seconds of sound with no pause while Spotify plays is dropped as the song.
- **It checks whether the words were for it.** Before the full brain, a one-word yes/no request (about 150 tokens instead of several thousand) asks: was this said to BMO, or are people talking to each other, on the phone, or is it the TV? It knows how long ago BMO spoke and what it said, so "and tomorrow?" right after a weather answer counts. Saying BMO's name, or "hey bmo" mid-sentence, skips the check. The log shows each decision: `[CONVO] Not for BMO (0.28s): …`. Tested on real sentences: "شو أخبار الطقس بكرا؟" and "can you play some music?" were answered; "وين حطيت مفاتيح السيارة؟" said to a friend, a phone call to mum and a question to a colleague were ignored.
- **It switches itself off.** After 10 minutes with nobody talking to it (`conversation_timeout_minutes`), BMO says so and goes back to the wake word. "hey bmo" works the whole time.

Overheard words that aren't for BMO are dropped: they're not kept in the chat history, memory or the diary, and the camera isn't used to see who said them.

### Two languages (English and Arabic)

With `"language": "auto"`, BMO is bilingual. Whisper works out which language you spoke on every turn. Speak Arabic and BMO answers in everyday **Saudi dialect**, not formal فصحى. Speak English and it answers in English. Each sentence is sent to the right voice based on its script:

| Reply language | Voice | If that fails |
|---|---|---|
| English | Piper "bmo" voice with robot effects | espeak |
| Arabic | Fish Audio "بيمو" BMO voice, streamed as it's generated | Groq Orpheus Saudi (Sultan), then the local Piper Arabic voice (Kareem) |

In a test on real recordings, the language was detected correctly 42 times out of 43, including Saudi speakers mixing English words into their Arabic. You can also force one language with `"language": "english"` or `"language": "arabic"`.

### BMO's inner life

This is what makes BMO different from a normal assistant: it does things on its own (`bmo/life.py`).

**Needs and moods.** BMO has two needs that drift over time. *Social* drops about 8 points an hour when nobody talks to it, and *fun* drops about 6 points an hour when nothing fun happens. Talking raises social, and games, jokes, roasts, music and selfies raise fun. Together with the clock, they give BMO a mood:

| Mood | When | What changes |
|---|---|---|
| Happy | Lots of company and fun | Cheerful replies |
| Content | Normal | Nothing special |
| Bored | Fun below 30 | Asks you to play; talks to itself when alone |
| Lonely | Social below 30 | Sad face when idle; "finally someone talks to me!" |
| Sleepy | Quiet hours (23:00 to 08:00) | Sleepy face; yawns if you wake it |

At the start of a conversation, the mood is quietly passed to the brain, so it colours the reply without BMO announcing it.

**Things BMO does on its own:**

| Behaviour | When it happens |
|---|---|
| **Greets you by name** | The camera sees someone it knows come back after at least an hour away. On a new day it's "good morning". |
| **Follows up** | You mentioned an exam, a trip, a party or feeling sick. When it's over, BMO asks how it went. Timing is worked out from what you said, e.g. the next day for an evening event. |
| **Gets your attention** | It's bored or lonely, someone is nearby, and nobody has talked to it for 45 minutes: "Psst, wanna play a game?" If it's ignored, it waits twice as long next time. |
| **Talks to itself** | It's alone and bored: plays detective, cooks something weird, chats with Football (its reflection), makes up a song. At most 6 times a day, at least 75 minutes apart. |
| **Writes a diary** | Every night at the start of quiet hours, it writes a short diary entry about its day from what actually happened. Ask "how was your day?" anytime. |

**It's never annoying by design.** It stays silent during quiet hours, while music, games or lo-fi mode are playing, and while anything is on screen. It leaves at least 20 minutes between unprompted lines and never talks over you. "Quiet mode" or "leave me alone" silences it for 3 hours, and "you can talk again" undoes that. Camera glances for noticing people happen about every 90 seconds while BMO is awake. They run entirely on the Pi and nothing is sent anywhere.

**In Arabic too.** With `"language": "arabic"`, BMO greets, follows up, plays pretend and writes its diary in your `arabic_dialect`, and understands "خليك هادي شوي", "ارجع احكي" and "كيف كان يومك؟". With `"auto"` it starts conversations in English and answers in your language.

### The camera eye

- **"What do you see?"** BMO takes a photo and describes it in character, using Groq's vision model (`qwen/qwen3.8-27b`).
- **"Read this"** reads text held up to the camera out loud.
- **"Roast me" / "rate my outfit"** gives a playful, good-natured roast of your outfit or vibe. It never comments on someone's body, race or age.
- **Selfies.** Say "selfie": the screen becomes a live mirrored camera preview at about 15 frames a second, BMO says "Selfie time!" and counts down 5 to 1 with big numbers on screen, then a shutter click, a white flash, and your photo for 4 seconds. The countdown is pre-recorded in BMO's voice, so the sound lands at the same instant as the number on screen. Photos are saved in `data/selfies/` and numbered in BMO's album.
- One thing uses the camera at a time. Vision, face recognition, selfies and BMO's glances take turns instead of failing with "camera busy".

### Gestures

BMO also watches for hand signs, so you can talk to it without saying a word:

| Sign | When | What BMO does |
|---|---|---|
| ✋ Open palm, held still | BMO is talking | Stops talking |
| 👋 Wave | BMO is idle | Starts listening, as if you said "hey BMO" |
| 👍 / 👎 Thumbs up / down | BMO just asked "are you sure?" | Yes / no |
| 👍 / 👎 Thumbs up / down | Any other time | A happy / sad face |
| ✌️ Peace sign, held | BMO is idle | Takes a selfie |
| 🤟 Love-you sign | BMO is idle | Says it loves you back |

It runs Google's MediaPipe gesture model on the Pi itself, about 45 ms a frame on a Pi 5, on a small 640×480 stream. It looks a few times a second, and faster once it sees a hand, so it costs about a third of one CPU core. Frames are never saved or sent anywhere. A sign has to be held for about half a second (a wave needs two swings), each sign has a short cooldown, and far-away or unsure hands are ignored, so people walking past don't set it off. It doesn't look while BMO is listening or thinking, and it lets go of the camera as soon as a selfie, a look or face recognition needs it.

The model (8 MB) downloads to `data/models/` the first time. Turn gestures off with `"gestures_enabled": false`.

### Recognising people

- **Face ID.** "Remember my face as Ahmad" takes 5 photos. BMO then recognises that face (OpenCV face detection with an LBPH recogniser) to greet people by name and to know who's talking when it can't tell from the voice.
- **Voice ID.** "Remember my voice as Ahmad" / "احفظ صوتي باسم أحمد" learns a voice (Resemblyzer). BMO then knows who's speaking on every turn, in parallel with speech-to-text, so it adds no delay.
- **Owner lock.** Set `voice_id_owner` and the risky commands only work in your voice: PC control, powering off the Pi, Instagram posting, self-coding, your email, and reading or deleting your notes. BMO politely refuses anyone else. Only the voice counts here, because a face match can be fooled with a photo.
- **Locked enrolment.** Once your voice is enrolled, only your voice can add or forget voices and faces, so a guest can't blend their voice into yours or register their face under your name.
- **"Are you sure?"** Powering BMO off, shutting down or restarting the PC, Instagram posts and stories, writing new skills and deleting all notes each need a "yes" first (or "نعم" / "ايه"). Any other answer, or silence, cancels.

### Memory

- **Facts about you.** BMO picks up things like "my name is…", "I'm 24 years old", "I live in…", "I like…", "I don't like…", "my job is…" and "my hobby is…", and keeps them in mind in every conversation. Once your voice is enrolled, it only learns these from you, so a guest saying "my name is Sara" doesn't rename you.
- **Conversation recall.** "What did I say about my trip?" searches past conversations by meaning, using local embeddings through Ollama. Without Ollama it looks for the words instead, and knows that "الامتحان", "امتحاني" and "بالامتحان" are the same one.
- **Mood journal.** At 21:30 BMO asks how your day was and logs your answer with a mood. "How have I been feeling?" / "كيف كان مزاجي؟" reads it back.
- All of these work in Arabic too: "شو بتعرف عني؟", "شو حكيتلك عن الامتحان؟", "اقرالي يومياتي", "انسى كل شي عني".
- "Forget everything" clears the current conversation. "Forget everything about me" wipes the facts, the recall memory and your journal: only your voice can ask for it, and BMO asks "are you sure?" first. Your notes, your alarms and BMO's own diary stay.
- **Only for you.** Once your voice is enrolled, "what do you remember about me", your journal, past chats, notes and BMO's diary are only read out to your voice. For anyone else, and for phones, the brain isn't told your facts or journal, and it doesn't see earlier turns about your email or notes. Ordinary chat from the last few minutes is shared, as it was said out loud in the room.

### Screen

- The face, with smooth movement, blinking, breathing, lip sync and mood faces when idle.
- **HUD bars:** clock and date, the current Spotify song and Instagram followers at the top, and CPU, RAM and temperature at the bottom.
- **Media:** memes (optionally on a topic), images from a URL or a local `pictures/` folder, the Instagram QR code, and the live selfie preview. "Close the image" brings the face back.
- Colour boost settings (`face_saturation_boost`, `face_brightness_boost`) compensate for screens that wash out colours.

### Around the house

- **Windows PC** through a small agent running on the PC: wake it (Wake-on-LAN), lock, sleep, restart, shut down, open and close apps ("open Valorant on my pc"), volume and mute, YouTube or Spotify, screenshots, read the clipboard, top processes, GPU temperature and how long you've been playing a game. See [Windows PC control](#windows-pc-control).
- **TV.** Android TV over ADB (power, volume, mute, open apps, YouTube search, inputs, channels, remote keys, pairing). Roku, HDMI-CEC, Samsung SmartThings and simple HTTP devices are also supported through `tv_type`.
- **Spotify.** Play, pause, resume, next and previous, volume, and what's playing. When music plays, the face switches to DJ mode with headphones.
- **Home Assistant.** Turn lights on and off by name.

### Instagram

BMO can run its own Instagram account:
- A daily post (10:00) and story (18:00) with a generated BMO "card" image, a caption in BMO's voice and hashtags on a theme you choose.
- It replies to new comments in character every 30 minutes (only with the `instagrapi` login; the browser login can't read comments yet).
- One job at a time: a second post, reel or story waits for the first.
- Follower stats on request and in the HUD, and the account's QR code on screen.

**Reels.** Say "make a reel" or "اعمل ريل" and BMO films one:

1. A 3-2-1 countdown on its screen over a live preview, then 8 seconds of video with a REC badge.
2. The vision model looks at the beginning, middle and end of the clip, and the brain writes a hook title, a one- or two-sentence voiceover about the people in it, and a caption with hashtags, in BMO's voice and in your language (Ammani Arabic, or English).
3. BMO says the voiceover in its own voice (Fish for Arabic, Piper for English).
4. ffmpeg edits a vertical 1080×1920 reel: the clip in the middle over a blurred copy of itself, the title at the top, the voiceover as big subtitles, and a gentle brightness lift when the room is dark.
5. The reel plays on BMO's screen with its sound, and BMO asks "بدك أنزلها ع الإنستغرام؟".

Nothing is posted until you say yes, or give a thumbs up (see [Gestures](#gestures)); only the owner's yes counts. Say nothing or "no" and the reel just stays in `data/reels/`, next to a `.json` with its title, voiceover and caption. Editing takes 15 to 20 seconds on a Pi 5. Posting goes through the same browser as the other posts (Instagram's web upload shares videos as reels), with instagrapi as the fallback. Without Instagram set up, BMO still makes and saves reels. Said no, then changed your mind? "انشر آخر ريل" / "post the last reel" offers the newest one again.

**Selfies.** "نزل السيلفي رقم 15 ع الانستغرام" or "post my last selfie": BMO shows that selfie, fits it to a square, writes a caption from what's in the photo, reads it out and asks first, the same way as a reel.

### Fun

- **Games.** "Let's play games" launches RetroArch fullscreen. BMO hides behind it and comes back the moment you quit.
- **Lo-fi mode.** "Chill", "relax" or "study mode" streams lo-fi radio with a music face.
- **Six seven.** Say "67", "six seven", "ستة سبعة", "سكس سفن" or "اعمل 67", and BMO does the 6-7 move: its arms come up on screen, palms up, bouncing like a scale with a 6 on one hand and a 7 on the other, while it says "سِكْس... سِفِن!" (or "Six... seven!" in English). In conversation mode it joins in whenever anyone in the room says it.
- Jokes, facts, things to do when you're bored, and memes.

### Helpers

Weather anywhere, news headlines, web search with a spoken summary, alarms, reminders and timers, notes ("note that…", find, list, delete), safe maths, Pi system status and which brain is active.

**Alarms, reminders and timers** work the same in Arabic and English, and all of them survive a restart.

- "Wake me up at 7" / "صحيني بكرا الساعة سبعة ونص" rings once. Say "every day" / "كل يوم" for a daily alarm.
- When an alarm rings, BMO listens without the wake word: "five more minutes" / "كمان خمس دقايق" or "snooze" / "غفوة" (10 minutes), or "I'm up" / "صحيت". For 15 minutes after that you can still say it with the wake word.
- "Remind me to call mom in 20 minutes" / "ذكرني الساعة خمسة أطلع الزبالة".
- "Set a timer for 10 minutes" / "حط تايمر ربع ساعة للأكل", then "how much time is left?" / "كم باقي على التايمر؟" and "cancel the timer" / "وقف التايمر".
- If BMO was off when one was due, it tells you when it starts. An alarm up to 10 minutes late still rings.

Clear sentences like these are understood on the Pi itself, in both languages (`bmo/alarm_phrases.py`, `bmo/alarm_phrases_en.py`), so they are quick and don't need the brain. Anything less clear goes to the brain.

### Teaches itself new skills

"Learn a new skill that tells the time in Tokyo" makes BMO write a new Python skill with `gpt-oss-120b`, test it and load it straight away. Skills it writes are saved in `dynamic_skills/` and load at every start. Only the owner's voice can do this.

### MCP servers

BMO can use any [MCP](https://modelcontextprotocol.io) server: Gmail, Google Calendar, Home Assistant, GitHub, a file folder, anything that has one. List the servers under `mcp_servers` in `config.json`, in the same shape Claude Desktop and most MCP server READMEs use, so their setup snippets paste straight in. BMO connects at start, gives their tools to the brain next to its own, and you ask for them in your own words, in English or Arabic ("شو آخر الإيميلات؟").

```json
"mcp_servers": {
  "gmail":  {"command": "npx", "args": ["-y", "<gmail-mcp-package>"], "env": {"...": "..."},
             "tools": ["search_emails", "read_email"]},
  "remote": {"url": "https://example.com/mcp", "headers": {"Authorization": "Bearer ..."}}
}
```

Local servers (`command`, `args`, `env`, `cwd`) run as child processes; remote ones (`url`, `headers`) use streamable HTTP, or SSE when the URL ends in `/sse` or `"transport": "sse"` is set. BMO's own extras, all optional:

| Key | What it does |
|---|---|
| `tools` | Only these tools (`*` wildcards work). Without it a server gets at most 10, since every tool description is sent with each request and the free Groq tier allows 8,000 tokens a minute |
| `confirm` | Tools BMO asks "are you sure?" about first (`["send_*", "delete_*"]`). Without it BMO asks for any tool that isn't marked read-only and whose name sounds like a change (send, delete, create, update, post…) |
| `timeout` | Seconds per tool call (30) |
| `disabled` | `true` keeps the entry without connecting |

MCP tools are owner-only (the owner's voice, once enrolled), their output goes back to the brain to be put into words, and a server that crashes reconnects on the next call. Each local server's own log is in `data/mcp_<name>.log`. Like the other skills they need the main brain model: while it rests after the free tier's daily limit, they wait too.

**Hidden instructions.** An email, a web page or a sign held up to the camera can contain text written to give BMO orders. So after BMO reads any of those, it may still look things up in that turn, but anything that *does* something (the TV, the PC, a post, a new note) needs a "yes" from you first. The text itself is dropped from the chat afterwards.

#### Gmail (built in, read-only)

BMO comes with its own Gmail MCP server (`bmo/mcp_servers/gmail.py`). It asks Google only for read access, so it can't send, change or delete anything, and your mail goes only between the Pi and Google. It has four tools: latest emails, unread count, search (Gmail search words like `from:sara newer_than:7d`) and reading one email. "شو آخر الإيميلات؟", "في إيميلات جديدة؟", "check my email" and "any new emails?" run instantly, even while the main brain model rests; anything else ("did Sara email me about dinner?", "اقرألي إيميل البنك") goes through the brain.

To connect it, once:

1. In the [Google Cloud console](https://console.cloud.google.com/), create a project and enable the **Gmail API**.
2. Under **Google Auth Platform**, set up the consent screen (audience *External*), add your Gmail address as a test user, then **Publish app**. In *Testing*, Google logs BMO out every 7 days.
3. Under **Clients**, create a client of type **Desktop app** and download its JSON to `data/gmail_credentials.json` on the Pi.
4. Run `python bmo/tools/gmail_setup.py` on the Pi's desktop, or `python bmo/tools/gmail_setup.py --manual` over SSH (open the link on any device, then paste back the address the browser ends on). Google warns the app isn't verified: it's your own, so press *Advanced → Go to BMO*.

The script saves the login to `data/gmail_token.json` and adds the `gmail` server to `config.json`. Restart BMO.

#### Smart home (built in, finds devices by itself)

BMO's smart-home MCP server (`bmo/mcp_servers/smarthome.py`) finds devices on the home Wi-Fi with no setup and controls them locally, with no cloud account:

| Devices | Setup |
|---|---|
| Shelly (every generation), WLED, Tasmota, TP-Link Kasa, Chromecast and Google Nest speakers | None: plug it in and BMO finds it |
| Yeelight | Turn on "LAN control" for the bulb in the Yeelight app |
| Philips Hue | Press the bridge's round button, then say "scan for devices" (lights and rooms both appear) |
| Tuya / Smart Life | Found and listed, but controlling them needs a Smart Life account link (not built yet) |

It listens for devices announcing themselves all the time, so a new one shows up within seconds, and every 10 minutes it pings the network, asks each device with a web page what it is, and sends the Yeelight and Kasa discovery broadcasts. Say "طفي الضو", "ولع ضو المطبخ", "شغل مروحة الصالون", "سكر كل الضواو" or "turn off the kitchen light": these run instantly, even while the main brain model rests. Through the brain: brightness and colours ("خلي ضو الصالون أحمر"), Nest speaker volume and pause, "شو الأجهزة اللي عندي؟", and renaming ("سمي هاد الضو ضو الصالون"). Arabic names find English ones ("ضو المطبخ" finds a Hue room called Kitchen). Devices and their names are kept in `data/smarthome.json`. The TV BMO already controls is left out, so the brain doesn't get two ways to it.

The TV skill finds the TV by itself too: when the router gives it a new address, BMO looks for it on the network and saves the new address in `config.json`.

### Web control page

BMO serves a small control page on port 8080 (`http://<pi-address>:8080`). It shows BMO's status and the current song, and lets you send a command or make BMO say something. The API endpoints `/api/command` and `/api/speak` need the `X-BMO-Token` header, which is the `api_token` from `config.json`, generated on the first start. `/api/status` is open.

### Phone remote

Say "show the remote" or "اعرض الريموت" and BMO puts a QR code on its screen. Anyone in the room scans it with their phone camera and gets a page (Arabic or English, with a switch) where they type their name and:

- **Ask BMO**: BMO reads the question out ("سؤال من سارة: …") and answers it aloud, and the answer shows up on every phone.
- **BMO, say this**: BMO reads the message out ("رسالة من عمر: …").
- **Quick buttons**: a joke, a selfie (BMO counts down and takes it), a hello, or a face: happy, love, sad, angry, wow.

The page shows what BMO is doing (listening, thinking, talking) and everything people sent, with BMO's replies. Messages wait their turn: BMO doesn't talk over itself or over someone speaking to it.

It is safe to hand out at work:

- Phones don't get your personal facts, your journal or what you talked about with BMO.
- Phones can only chat: no tools, so a phone can't touch the TV, PC, email, lights or power.
- Swear words are refused, in Arabic and English, before BMO says anything, and the brain is told a guest typed it so it keeps the answer clean.
- Each phone can send one message every 8 seconds, and at most 10 wait in line.
- The link carries a key that changes every time BMO starts, so an old link stops working.

The phone has to be on the same Wi-Fi as BMO. Turn the remote off with `"phone_remote": false`.

---

## Voice commands

Start with **"hey bmo"**, then just ask, in English or Arabic, in your own words. BMO's brain reads the whole sentence and decides whether you want something done or just want to talk, so "turn off the music" pauses Spotify, "شغل التلفزيون" turns the TV on, and "I have an exam next week" stays a chat instead of skipping your song. Two-step requests work too: "turn off the TV and pause the music".

The phrases below are examples, not a list to memorise. A few short ones ("pause", "next song", "what time is it", "roast me", "selfie", "volume 40", and in Arabic "كم الساعة؟" / "قديش الساعة" / "شو التاريخ") skip the brain and run instantly. In Arabic the time comes back the way people say it, in the chosen dialect: "الساعة تنتين إلا تلت الظهر". Arabic music commands run instantly too, with an Arabic answer: "شغل أغنية لفيروز", "شغل على سبوتيفاي عمرو دياب", "وقف الأغنية", "الأغنية الجاية", "اللي قبلها", "خلي الصوت على 40". So do the camera ones: "صورني سيلفي" (with an Arabic countdown), "شو شايف؟", "كيف شكلي؟", "طقطق علي"; the camera answers in the chosen dialect. Web searches too: "ابحث على جوجل عن أحمد ياسين", "دوّر لي على مطاعم في عمان", "شو آخر أخبار جي تي اي ستة؟"; BMO sums up the results in the chosen dialect, even while the main model is resting. Say "اسمي …" or "ناديني …" and BMO remembers your name. The TV ones run instantly too: "ضوّي التلفزيون", "طفي التلفزيون", "اشبك على التلفزيون", "علّي صوت التلفزيون" / "وطّي صوت التلفزيون", "اكتم التلفزيون", "turn off the tv"; longer TV requests ("شغل التلفزيون على نتفلكس") still go to the brain. So do email ("شو آخر الإيميلات؟") and smart-home ones ("طفي الضو", "شو الأجهزة اللي عندي؟"); see [MCP servers](#mcp-servers). Without internet, BMO falls back to matching phrases like these.

| Area | Say |
|---|---|
| **Chat** | anything: "how are you?", "tell me a story", "هلا بيمو، وش مسوي اليوم؟" |
| **BMO's day** | "how was your day?", "what did you do today?", "read me your diary", "what did you do yesterday?" |
| **Quiet** | "quiet mode", "leave me alone", "be quiet for a while" (3 hours) · "you can talk again" |
| **Conversation mode** | "وضع المحادثة", "خليك سامعني", "conversation mode", "keep listening" · "طفي وضع المحادثة", "ارجع لكلمة التنبيه", "stop conversation mode" |
| **Interrupt** | "stop", "cancel", "be quiet", "shut up", or "hey bmo" while it's talking (on its own; "how do I stop procrastinating?" is a question) |
| **Camera** | "what do you see?", "can you see me?", "what do I look like?", "read this", "look through your camera" |
| **Roast** | "roast me", "roast my fit", "rate my outfit", "judge my look" |
| **Selfie** | "selfie", "take a selfie" |
| **Faces** | "remember my face as Ahmad", "forget Ahmad's face", "whose faces do you know?" |
| **Voices** | "remember my voice as Ahmad", "forget Ahmad's voice", "who do you recognize?", "who's talking?" |
| **Memory** | "what do you remember about me?", "what did I say about …", "forget everything", "forget everything about me" |
| **Journal** | "read my journal", "how have I been feeling?" |
| **PC** | "turn on my pc", "open Valorant on my pc", "close Chrome on my pc", "lock my computer", "sleep my pc", "shut down my computer", "restart my pc", "mute my pc", "set volume to 40 on my pc", "open youtube on my pc", "take a screenshot", "read my clipboard", "what's running on my pc", "gpu temp", "how long have I been playing Valorant?" |
| **TV** | "turn on the tv", "turn off the tv", "tv volume up", "mute the tv", "open Netflix on the tv", "search cat videos on youtube" |
| **Spotify** | "play Daft Punk on spotify", "pause", "resume music", "next song", "previous song", "what is playing" |
| **Home** | "turn on the living room light", "turn off the bedroom light" |
| **Phone remote** | "show the remote", "phone remote", "اعرض الريموت", "كود الريموت" |
| **Instagram** | "post on instagram", "post a story", "make a reel", "اعمل ريل", "post the last reel", "انشر آخر ريل", "نزل السيلفي رقم 15 ع الانستغرام", "check instagram comments", "instagram followers", "show my instagram qr" |
| **Fun** | "let's play games", "stop games", "chill" / "relax" (lo-fi), "stop relax", "show me a meme", "show me a meme about cats", "tell me a joke", "tell me a fact", "I'm bored", "67" / "ستة سبعة" / "سكس سفن" |
| **Helpers** | "weather in Riyadh", "latest news", "search for …", "set a timer for 10 minutes", "wake me up at 7", "remind me to call mom in 20 minutes", "snooze", "how much time is left?", "what alarms do I have?", "cancel the gym alarm", "add a note to buy milk", "what's 15 times 37?" |
| **Arabic** | "شغل التلفزيون", "طفي التلفزيون", "كم الساعة؟", "صحيني بكرا الساعة سبعة", "حط تايمر عشر دقايق", "ذكرني أشرب موية بعد ساعة", "شو بتعرف عني؟", "احفظ صوتي باسم أحمد", "كيف كان يومك؟", or anything else in your own words |
| **Self-coding** | "learn a new skill that …", "write a skill to …" |
| **System** | "system status", "brain status", "close the image" |

Risky actions ask "are you sure?" first; see [Recognising people](#recognising-people).

---

## How it works

### One turn, start to finish

```mermaid
flowchart LR
    W["'hey bmo'<br/>OpenWakeWord"] --> R["Record<br/>webrtcvad endpointing"]
    R --> STT["Speech-to-text<br/>Groq Whisper"]
    R --> VID["Voice ID<br/>Resemblyzer"]
    R --> FID["Face ID<br/>OpenCV LBPH"]
    STT --> CMD{"Built-in<br/>command?"}
    CMD -- yes --> BI["Memory · journal · diary<br/>enrolment · quiet mode"]
    CMD -- no --> LLM["Brain with tools<br/>Groq gpt-oss"]
    LLM -- "tool call" --> OK{"Owner lock<br/>are you sure?"}
    OK --> SK["Skills<br/>PC · TV · Spotify · camera · alarms · …"]
    SK -- "result" --> LLM
    BI & SK & LLM --> LANG{"Reply<br/>language"}
    LANG -- English --> EN["Piper 'bmo' voice<br/>+ robot effects"]
    LANG -- Arabic --> AR["Fish Audio 'بيمو'<br/>→ Orpheus → Piper"]
    EN & AR --> OUT["Speaker<br/>+ lip-synced face"]
```

1. **Wake.** OpenWakeWord scores every 80 ms of audio against the "hey bmo" model. Above `wake_threshold`, BMO plays a chime and starts recording.
2. **Record.** Each 30 ms frame is high-passed at 200 Hz, which removes fan and table rumble, and classified as speech or not by webrtcvad. Recording stops once the last second is quiet, or after `no_speech_timeout` if no clear speech was heard.
3. **Understand.** The recording goes to Whisper. At the same time, voice ID and a camera face check run in parallel threads, so knowing who's talking costs no extra time.
4. **Decide.** Built-in commands are checked first (memory, journal, enrolment, quiet mode, BMO's day), then a handful of short exact phrases that run instantly ("pause", "next song").
5. **Think.** Everything else goes to the brain, with a few notes added: the time, who is speaking, BMO's current mood, a welcome back if they've been away, a follow-up if one is due, and "reply in the chosen dialect" (Ammani or Saudi) if you spoke Arabic. The brain also gets BMO's skills as tools (`bmo/skills/tools.py`): music, TV, PC, timers and alarms, notes, camera, screen, info, fun, BMO itself, Instagram and new skills, plus the tools of every connected MCP server (Gmail, smart home…), which it is told by name. If it calls one, the owner lock and "are you sure?" check run, then the skill. In English the result is spoken at once; in Arabic the brain words it in Arabic. If the request had two parts, the brain then calls the second tool. When the main Groq model hits its daily limit, the next brain in `llm_fallbacks` answers (Gemini, then the others), with tools only on models tested with them; each one rests while it's limited and comes back by itself. Only when none can answer do the old phrase table (`bmo/skills/registry.py`) and the offline brain (Ollama, if installed) take over.
6. **Speak.** The reply is split into sentences, each sentence goes to the English or Arabic voice by its script, and the mouth moves in time. When it's done, BMO goes straight back to listening.

### BMO's inner life loop

```mermaid
flowchart TD
    T["Every 20 seconds"] --> N["Update needs<br/>social −8/h · fun −6/h"]
    N --> M["Mood<br/>happy · content · bored · lonely · sleepy"]
    M --> F["Show the mood on the idle face"]
    M --> Q{"Quiet hours, quiet mode,<br/>busy, music or games?"}
    Q -- yes --> D["Stay silent<br/>write tonight's diary"]
    Q -- no --> G["Glance through the camera<br/>(every 90 s, on the Pi only)"]
    G --> K{"Someone it knows<br/>back after 60+ min?"}
    K -- yes --> GR["Greet by name<br/>+ ask a due follow-up"]
    K -- no --> P{"Someone nearby,<br/>bored or lonely,<br/>45+ min without a chat?"}
    P -- yes --> EN["Try to get their attention<br/>(backs off if ignored)"]
    P -- no --> S{"Alone and<br/>bored or lonely?"}
    S -- yes --> SO["Talk to itself<br/>(max 6 a day)"]
```

When BMO asks something on its own, such as a greeting with a question, a follow-up or the nightly check-in, it listens once for your answer without the wake word. If nobody answers, it goes back to idle and gives people more space next time.

### What runs at the same time

| Worker | Job |
|---|---|
| Main loop | Wake word, recording, understanding, deciding, replying |
| Speech worker | Speaks queued sentences one by one with lip sync |
| Face and screen | Redraws the face and HUD several times a second |
| Inner life | Needs, moods, glances, things BMO does on its own, the diary (every 20 s) |
| Journal | Nightly check-in at `checkin_time` |
| Alarms | Fires saved alarms, reminders and timers, on the second |
| Instagram | Scheduled posts, stories and comment replies, one job at a time |
| Backup | Checks every hour that today's copy of your data exists |
| Web server | Control page and API on port 8080 |

### When something fails

| Part | First choice | Then | Then |
|---|---|---|---|
| Wake word | OpenWakeWord "hey bmo" | Push-to-talk (Enter key) | |
| Speech-to-text | Groq Whisper | Local Whisper (`tiny.en`) | |
| Brain | Groq `gpt-oss` with tools | Phrase table for commands, Ollama `llama3.2:3b` for chat | "My brain is offline" |
| English voice | Piper "bmo" + robot effects | espeak | |
| Arabic voice | Same voice on your PC (S2-Pro, unlimited) | Fish Audio "بيمو" | Groq Orpheus Saudi (Sultan), then Piper Arabic (Kareem) |
| Camera | `rpicam-still` / `rpicam-vid` | Camera features turn themselves off | |
| Optional pieces | TV, Spotify, Home Assistant, GPIO LEDs, Instagram | Missing or failing ones are skipped; BMO keeps running | |

---

## Performance

Measured on this Raspberry Pi 5:

| Step | Time |
|---|---|
| Recording ends after you stop talking | about 0.75 s (when speech is clearly detected) |
| Speech-to-text (Groq Whisper) | 0.3–0.5 s |
| Brain reply (Groq `gpt-oss`) | 0.3–1.0 s |
| A command through the brain (decide + run) | about 0.2–0.6 s more than before; "pause", "next song" and a few other short phrases skip it |
| English voice starts after the reply is ready | about 0.4–0.5 s |
| Arabic voice (Fish Audio) starts | about 0.8 s |
| Selfie preview | about 15 frames a second |
| Selfie countdown sound vs screen | 0.04 s apart |

Accuracy checks from development:

| Test | Result |
|---|---|
| Language detection on 43 real clips (English and Saudi Arabic) | 42 correct |
| Word errors on 25 real Saudi speakers, `whisper-large-v3` | 38.6% (turbo: 43.3%) |
| Arabic BMO voice read back by Whisper | 4.3% of characters wrong |
| Speech detection in 15 s of real room noise | correctly ignored; gives up after the timeout |
| Brain choosing the right action, 59 test sentences in English and Arabic (`tests/commands.json`) | 58 of 59 on the first run, 59 of 59 after clarifying the camera tool; 0.2–0.9 s per decision |
| Chat sentences that used to trigger commands ("I have an exam next week", "do you know any stories?", "turn off the music" powering off) | all handled correctly, by the brain and by the offline phrase table |

The speed work that got it here: Piper moved into BMO's own process (short replies used to start about 2 seconds late), the speaker now starts after 0.1 s of audio instead of waiting for half a second, and recording stops when you stop talking instead of after a fixed window.

---

## Hardware

| Part | Notes |
|---|---|
| Raspberry Pi 5 (8 GB) | Runs everything. The heavy AI work happens in the cloud (Groq, Fish Audio) or locally where it's light. |
| Screen | An HDMI display behind BMO's screen window. This BMO runs at 1024×768. |
| Microphone | A USB microphone ("USB PnP Sound Device"). Set `input_device` to part of its name. |
| Speaker | A USB audio device. BMO finds it automatically. |
| Camera | Raspberry Pi camera, OV5647 (5 MP), on the camera port. |
| Body | 3D-printed BMO case with the D-pad, triangle and round buttons, arms and legs. |
| Optional | 4 status LEDs on GPIO 17 (idle), 27 (listening), 22 (thinking) and 23 (speaking), each through a 220 Ω resistor. Enable with `led_enabled`. |
| Power | A good 5 V USB-C supply for the Pi 5 (the official 27 W one). |

Tips from building it:
- **Keep the microphone away from fans** and anything that vibrates. The USB mic's auto-gain turns itself down when there's rumble, which makes your voice faint.
- **Point the camera where people sit or stand**, so greetings and "can you see me?" work.

---

## Installation

These steps assume Raspberry Pi OS (64-bit). This BMO runs Debian 13 "trixie" with Python 3.13.

**1. Get the code**

```bash
git clone https://github.com/ahmad3a4/bmo.git ~/aria
cd ~/aria
```

**2. Run the setup script**

```bash
bash setup.sh
```

It takes about 10 minutes the first time (more on slow internet), needs about 4 GB of space, and asks a few questions: your name, English or Arabic, and your Groq key (free at [console.groq.com/keys](https://console.groq.com/keys)). It then:

- installs the system packages: sound, screen, ffmpeg, and the extras for the camera, TV, lo-fi mode and Instagram
- installs the Python packages into `myenv/`, in the exact versions BMO was tested with (`constraints.txt`)
- downloads a voice, and the offline Arabic one if you chose Arabic
- saves your settings in `config.json`, which only your user can read
- offers Ollama (a brain without internet) and starting BMO by itself when the Pi starts
- checks that everything works, and says what is missing

You can run it again at any time: it keeps your settings and only adds what is missing. `bash setup.sh --yes` asks nothing.

**3. BMO's own voice** (optional)

Put `bmo.onnx` and `bmo.onnx.json` in `voices/` and set `"voice_model": "bmo"`. Voice models are not stored in git because of their size, so a new BMO starts with a British Piper voice.

**4. More settings** (optional)

Everything else is in `config.json`; see [Configuration](#configuration). For the full BMO experience:

```json
{
  "user_name": "Ahmad",
  "groq_api_key": "gsk_...",
  "language": "auto",
  "input_device": "usb pnp",
  "voice_id_owner": "Ahmad",
  "fish_audio_api_key": "sk-fish-...",
  "fish_audio_model": "s2.1-pro-free"
}
```

Anything you leave out uses the defaults in `bmo/config.py`.

**5. Run**

```bash
source myenv/bin/activate
python aria.py              # with the face on screen
python aria.py --headless   # without a screen
python aria.py --test       # what is installed, what is missing, and how to fix it
```

Run `aria.py` from the project root, not as `python -m bmo`, so the skills BMO writes for itself in `dynamic_skills/` can be imported.

Keyboard: **Enter** for push-to-talk, **Space** to interrupt, **Esc** to quit.

If you let `setup.sh` start BMO with the Pi, its log is in `journalctl -t bmo -f` (with a screen) or `journalctl -u bmo -f` (without). To undo it, delete `~/.config/autostart/bmo.desktop`, or run `sudo systemctl disable --now bmo`.

**6. Teach BMO who you are**

Say "hey bmo, remember my face as Ahmad" and "hey bmo, remember my voice as Ahmad". `setup.sh` already made you the owner (`voice_id_owner`), so from then on the risky commands only answer to you.

**Without the script.** The packages by hand:

```bash
python3 -m venv myenv
myenv/bin/pip install -r requirements.txt -c constraints.txt
myenv/bin/pip install --no-deps -r requirements-nodeps.txt
```

`requirements.txt` takes PyTorch from its CPU-only index: the ordinary build adds over 3 GB of NVIDIA files. MediaPipe (for [gestures](#gestures)) goes in without its dependencies, because it asks for the desktop OpenCV, which clashes with the headless one BMO uses.

**Optional pieces**

| Feature | What to do |
|---|---|
| Spotify | Add `spotify_client_id` and `spotify_client_secret`, then run `python bmo/tools/spotify_setup.py` once. |
| Gmail (read-only) | Put a Google *Desktop app* OAuth client in `data/gmail_credentials.json`, then run `python bmo/tools/gmail_setup.py` once. See [Gmail](#gmail-built-in-read-only). |
| Windows PC | See [Windows PC control](#windows-pc-control). |
| Android TV | Turn on ADB debugging on the TV, set `tv_type` to `adb` and `adb_tv_ip`, then say "connect to the tv". |
| Home Assistant | Set `home_assistant_url` and a long-lived `home_assistant_token`. |
| Instagram | Set `instagram_username` and `instagram_password`, or import a browser session with the scripts in `bmo/tools/`. |
| Arabic BMO voice | Add a Fish Audio API key as `fish_audio_api_key`. Use `"fish_audio_model": "s2.1-pro-free"` for Fish's free model. |
| Unlimited Arabic voice | Run `install_pc_voice.ps1` on a Windows PC with an NVIDIA card (8 GB is enough), then set `"pc_tts_url": "http://<pc-address>:3030"`. It runs Fish's open S2-Pro model locally, cloning the voice from `data/fish_voice_ref/` (an audio clip plus a `.txt` of its words). Non-commercial use only. |
| Lo-fi mode | Needs `mpv` (or VLC's `cvlc`) for the radio streams. |
| Games | Install RetroArch (`sudo apt install retroarch`), or point `retroarch_bin` at it. |

---

## Configuration

`config.json` only needs the values you want to change. Everything else falls back to `bmo/config.py`.

### Core

| Key | Default | What it does |
|---|---|---|
| `assistant_name` | `BMO` | BMO's name |
| `user_name` | — | Your name; BMO treats you as its creator and best friend |
| `language` | `english` | `english`, `arabic`, or `auto` (bilingual, detected every turn) |
| `groq_api_key` | — | Needed for speech-to-text, the brain and vision |
| `groq_model` | `turbo` | `turbo` / `fast` = gpt-oss-20b, `smart` = gpt-oss-120b |
| `groq_backup_models` | `["qwen/qwen3.8-27b", "openai/gpt-oss-20b"]` | Tried in order while the main model is rate limited (each Groq model has its own daily quota), so BMO keeps talking |
| `llm_fallbacks` | `[]` | Brains to try, in order, after the main Groq model, from any OpenAI-compatible provider: `{"provider": "gemini", "model": "gemini-3-flash-preview", "reasoning_effort": "low", "tools": true}`. Providers: `groq`, `gemini`, `mistral`, `openrouter`, `orcarouter`, `kimi`, `cerebras` (or give a `url`). `tools: true` gives that model BMO's skills; leave it off until a model is tested with them. A model that hits its limit rests as long as its provider says; one that refuses for lack of credit, a plan or a valid key rests 6 hours. When set, it replaces `groq_backup_models` (list those in it too) |
| `provider_keys` | `{}` | API keys for those providers: `{"gemini": "...", "mistral": "..."}` |
| `ollama_model` | `llama3.2:3b` | Offline fallback brain |
| `whisper_model` | `tiny.en` | Local Whisper, used only if Groq is unreachable |
| `chat_memory_turns` | `12` | How many back-and-forth turns BMO keeps in mind |
| `brain_tools` | `true` | The brain picks skills itself. `false` goes back to phrase matching only |

### Hearing

| Key | Default | What it does |
|---|---|---|
| `wake_word_model` | `hey bmo` | A model in `wakeword/` (`hey bmo`, `alexa`, `hey_jarvis`) |
| `wake_threshold` | `0.5` | Lower wakes more easily, and also on more noise |
| `wake_threshold_during_tts` | `0.6` | Stricter threshold while BMO talks, so it can't wake itself |
| `silence_duration` | `1.5` | Seconds of quiet before BMO decides you've finished |
| `no_speech_timeout` | `3.5` | How long BMO listens when it can't clearly hear speech |
| `max_record_seconds` | `25` | The longest a single recording can be |
| `conversation_mode` | `false` | Start in [conversation mode](#conversation-mode-no-wake-word): answer without the wake word |
| `conversation_timeout_minutes` | `10` | Back to the wake word after this long with nobody talking to BMO (`0` = never) |
| `conversation_max_seconds` | `15` | The longest stretch of speech conversation mode records in one go |
| `input_device` / `output_device` | auto | Part of the device name (e.g. `usb pnp`) or its number |
| `input_sample_rate` | auto | Force a microphone sample rate |
| `silence_threshold` | `0.006` | Only used if webrtcvad isn't installed |
| `whisper_model` | `tiny.en` | Pi-side Whisper for English |
| `local_whisper_model` | `""` | Pi-side Whisper used while both Groq speech models (`whisper-large-v3`, then `whisper-large-v3-turbo`, each with its own daily quota) rest. Empty: `whisper_model` in English, `small` for Arabic (English-only models can't hear Arabic). With faster-whisper installed, a 2-second command takes about 7 s on a Pi 5 |
| `stt_local_preload` | `true` | Load it at startup in the background (about 500 MB), so it's ready the moment Groq rests |

### Voice

| Key | Default | What it does |
|---|---|---|
| `voice_model` | `en_GB-alan-medium` | Piper voice in `voices/`; use `bmo` for BMO's voice |
| `robotic_fx` | `true` | BMO's robot effect on the English voice |
| `sound_effects` | `true` | Wake, done and error chimes |
| `fish_audio_api_key` | — | Fish Audio key for the Arabic BMO voice |
| `fish_audio_voice` | `33c6…9286` | The Fish voice to use (the "بيمو" voice) |
| `fish_audio_model` | `s2.1-pro` | `s2.1-pro-free` for Fish's free model |
| `fish_audio_enabled` | `true` | Fish speaks Arabic. The brain then writes like a person talking, with voice directions Fish acts out (`[بنبرة متحمسة]`, `[ضحكة قصيرة]`, `<emphasis>…</emphasis>`), and each reply goes to Fish in one piece. The screen and the offline voice drop the directions. `false` skips Fish but keeps the key, so Arabic uses BMO's own voice (`arabic_voice_model`) |
| `stt_prompt` | `بيمو، سبوتيفاي، فيروز، …` | Words speech recognition should expect, so names come out right (without it, فيروز was heard as فيروس). Add your own names here. If Whisper "hears" only these words in silence, BMO ignores it |
| `arabic_dialect` | `saudi` | Which spoken Arabic BMO uses: `saudi`, or `amman` (Jordanian, urban Ammani: شو، هسّا، بدّي، ق said as ء) |
| `arabic_brain_tashkeel` | `true` | Adds vowel marks (tashkeel) for the dialect to Arabic replies, so the voice says dialect words right. `false` lets Piper add them, which it does the formal (فصحى) way |
| `arabic_tashkeel_model` | `""` | Empty: the chat brain writes the vowel marks into its own replies (sounded best in testing). A Groq model name such as `qwen/qwen3.8-27b` adds them in a second step instead (about 0.3 s, its own daily quota); if it changes any words, Piper marks that reply |
| `pc_tts_url` | — | Your PC's s2.cpp voice server, e.g. `http://192.168.100.148:3030`. Used first for Arabic; Fish cloud covers while the PC is off |
| `pc_tts_reference` | `data/fish_voice_ref/bemo_sample_0.mp3` | The clip the PC clones the voice from; its words go in a `.txt` with the same name |
| `arabic_tts_voice` | `sultan` | Groq Orpheus Saudi voice used when Fish fails |
| `arabic_tts_model` | `canopylabs/orpheus-arabic-saudi` | Groq's Arabic voice model |
| `arabic_fallback_voice_model` | `ar_JO-kareem-low` | Local Piper Arabic voice, the last fallback |

### Eyes, faces and people

| Key | Default | What it does |
|---|---|---|
| `vision_model` | `qwen/qwen3.8-27b` | Groq vision model for "what do you see" and roasts |
| `face_id_enabled` / `face_id_threshold` | `true` / `70` | Face recognition; lower is stricter |
| `voice_id_enabled` / `voice_id_threshold` | `true` / `0.65` | Voice recognition; higher is stricter. Below about `0.6` other people can pass as you: `python bmo/tools/voice_check.py` measures the right value for your voice |
| `voice_id_owner` | — | Your name; locks risky commands to your voice |
| `face_saturation_boost` / `face_brightness_boost` | `1.0` / `1.0` | Make the face colours pop on a dull screen |
| `gestures_enabled` | `true` | Hand signs through the camera; see [Gestures](#gestures) |
| `gesture_min_score` / `gesture_min_hand` | `0.55` / `0.08` | How sure the model must be, and the smallest hand it reacts to (share of the picture's height) |

### Inner life

| Key | Default | What it does |
|---|---|---|
| `life_enabled` | `true` | Turns the whole inner life on or off |
| `life_quiet_start` / `life_quiet_end` | `23:00` / `08:00` | BMO never talks on its own in this window |
| `life_away_minutes` | `60` | How long someone must be gone before BMO greets them |
| `life_idle_minutes` | `45` | How long without attention before BMO tries to get some |
| `life_min_gap_minutes` | `20` | Minimum time between unprompted lines |
| `life_glance_seconds` | `90` | How often BMO glances through the camera while awake |
| `life_talk_to_self` | `true` | Let BMO play pretend when it's alone |
| `checkin_enabled` / `checkin_time` | `true` / `21:30` | The nightly "how was your day?" |

### Memory

| Key | Default | What it does |
|---|---|---|
| `backup_enabled` / `backup_dir` / `backup_keep` | `true` / `~/bmo-backups` / `14` | A daily copy of `config.json` and your data; see [Data and privacy](#data-and-privacy) |
| `log_level` | `info` | How much BMO writes in its log: `debug`, `info`, `warning` or `error` |
| `log_to_file` | `true` | Keep the log in `data/logs/bmo.log` too, without what people say |
| `semantic_memory_enabled` | `true` | "What did I say about…" recall |
| `semantic_embed_model` | `all-minilm` | Ollama embedding model for recall |
| `semantic_recall_threshold` | `0.35` | How closely a memory must match to be recalled |

### House and accounts

| Key | Default | What it does |
|---|---|---|
| `pc_ip` / `pc_mac` | — | Your PC's address, and its MAC for Wake-on-LAN |
| `pc_agent_token` | — | Shared secret with the PC agent |
| `tv_type` | `cec` | `adb`, `roku`, `cec`, `samsung` (SmartThings) or `http` |
| `adb_tv_ip` / `adb_tv_port` | — / `5555` | Android TV address |
| `smartthings_token` / `smartthings_device_id` | — | For Samsung TVs |
| `spotify_client_id` / `spotify_client_secret` / `spotify_redirect_uri` | — / — / `http://127.0.0.1:8888/callback` (Spotify no longer accepts `localhost`) | Spotify app credentials |
| `home_assistant_url` / `home_assistant_token` | — | Home Assistant |
| `news_count` | `5` | Headlines per news request |
| `mcp_servers` | `{}` | MCP servers whose tools BMO can use; see [MCP servers](#mcp-servers) |
| `mcp_max_result_chars` | `3000` | Longest tool output handed to the brain |
| `api_token` | generated | Token for the web API |
| `web_port` | `8080` | Port of the web control page and the phone remote |
| `phone_remote` | `true` | The phone remote: a QR code on the screen, questions from phones; see [Phone remote](#phone-remote) |
| `retroarch_bin` | `retroarch` | RetroArch command |
| `led_enabled` + `led_*_pin` | `false`, 17 / 27 / 22 / 23 | Optional GPIO status LEDs |

### Instagram

| Key | Default | What it does |
|---|---|---|
| `instagram_username` / `instagram_password` | — | Account login |
| `instagram_post_enabled` / `instagram_post_time` | `true` / `10:00` | Daily post |
| `instagram_announce` | `true` | Say Instagram news out loud ("I replied to … on Instagram!"), unprompted |
| `instagram_story_enabled` / `instagram_story_time` | `true` / `18:00` | Daily story |
| `instagram_replies_enabled` / `instagram_reply_interval_minutes` | `true` / `30` | Replying to comments |
| `instagram_theme` | BMO adventures… | What posts are about |
| `instagram_headless` | — | Run the browser automation without a window |

---

## Windows PC control

BMO controls a Windows PC through `bmo_pc_agent.py`, a small HTTP agent on port 8080 of the PC. Every request carries a shared token, and the agent refuses anything without it.

1. Copy `bmo_pc_agent.py` and `install_pc_agent_task.ps1` to a folder on the PC (for example `C:\BMO`).
2. In PowerShell, from that folder:
   ```powershell
   .\install_pc_agent_task.ps1 -Token "<pc_agent_token from config.json>"
   ```
   This saves the token for your user and creates a task that starts the agent at every login, with no console window. If you leave out `-Token`, it asks for it without showing what you type.
3. Allow port 8080 through Windows Firewall, and set your network to Private.
4. Set `pc_ip` and `pc_mac` in BMO's `config.json` (the MAC address is for "turn on my pc" over Wake-on-LAN).

The agent can open and close apps, lock, sleep, restart and shut down, change and mute the volume, open YouTube or Spotify, take screenshots, read the clipboard, list the top processes, read the GPU temperature and tell you how long a game has been running. Logs go to `pc_agent_log.txt` next to the agent.

---

## Data and privacy

Everything personal stays in `data/`, which is excluded from git.

**Backups.** Once a day BMO saves `config.json` and the files below that can't be made again (not reels or caches) to `~/bmo-backups`, and keeps the last 14. They hold your keys and personal data, so only your user can read them. `backup_dir` can point to a USB stick, which also survives a dead SD card. To make one now, run `myenv/bin/python -m bmo.backup`. To restore, stop BMO and run `unzip -o ~/bmo-backups/bmo-YYYY-MM-DD.zip -d ~/aria`. "Forget everything about me" also takes your memory out of the backups.

**Damaged files.** Files in `data/` are written all-or-nothing, so a power cut can't leave half of one. If one is damaged anyway, BMO keeps it as `<name>.broken-<date>` and starts a fresh one.

| File / folder | What it holds |
|---|---|
| `memory.json` | Facts BMO learned about you |
| `semantic_memory.json` | Past conversation snippets for recall |
| `journal.json` | Your nightly check-in answers and moods |
| `voiceprints.json` | Voice enrolments |
| `known_faces/` | Face enrolments |
| `selfies/` | Selfies |
| `life_state.json` | BMO's needs, mood, the day's events and pending follow-ups |
| `bmo_diary.json` | BMO's diary |
| `alarms.json`, `reminders.json`, `timers.json` | Saved alarms, reminders and running timers |
| `ig_*.json`, `ig_tmp/` | Instagram session and history |
| `reels/` | Reels BMO made, each with a `.json` of its title, voiceover and caption |
| `logs/` | BMO's log, without what people say, who was recognised, or any keys. If BMO starts by itself with the Pi, the system journal (`journalctl`) also keeps what it shows on screen, and that does include what people say |
| `cache/` | Pre-rendered sounds (for example the selfie countdown) |

`config.json` (all keys and passwords) is excluded from git too. Use `config.example.json` as the template.

**What leaves the Pi:**
- Recorded speech goes to Groq for speech-to-text.
- Conversation text goes to Groq for the brain.
- Arabic replies go to Fish Audio, or Groq, to be spoken.
- Camera photos are sent only when you ask BMO to look ("what do you see", "read this", "roast me"), and for a reel: three frames go to the vision model (Groq, or Gemini as backup), and the voiceover's text to Fish Audio. A reel only goes to Instagram after you say yes.
- Questions typed on the phone remote go to the brain, like spoken ones. The remote's page and messages stay on your Wi-Fi.
- While [conversation mode](#conversation-mode-no-wake-word) is on, anything said near BMO goes to Groq for speech-to-text, and its text gets the short "was this for BMO?" check, even when the answer is no. Turn it off (or let it time out) when people want privacy.

**What stays on the Pi:**
- The camera glances for greetings, and face recognition. Each glance overwrites the last one in `/tmp`.
- Gesture recognition. Its frames are only held in memory.
- Voice recognition, the inner life, the diary, and the recall memory, which uses local Ollama embeddings.

---

## Project layout

```
aria.py                     Entry point (run from the project root)
bmo/
  agent.py                  BMO itself: starts every part, then waits, listens and answers
  core/                     What the agent is made of:
    listening.py            Wake word, conversation mode, push-to-talk, recording
    speaking.py             The lines to say, the moving mouth, being interrupted
    actions.py              Owner lock, "are you sure?", the brain, running a skill
    commands.py             Memory, journal, quiet mode, voice and face ID, answered at once
    presence.py             Gestures, alarms, the evening check-in, the inner life
    screen.py               The face and everything else on the screen
    voices.py  devices.py  shared.py    Which voice, microphone and sounds, settings and states
  brain.py                  Speech-to-text, the brain (Groq / Ollama), voices, memory
  life.py                   Inner life: needs, moods, things BMO does on its own, diary
  vad.py                    Speech endpointing (started talking? finished?)
  conversation.py           Conversation mode: speech as the trigger, "was it for BMO?"
  camera.py                 Shared camera access, one user at a time
  gestures.py               Hand signs through the camera (MediaPipe)
  reels.py                  Reels: film, write, voice, edit, preview, post after a yes
  face_id.py                Face recognition
  voiceprint.py             Voice recognition
  journal.py                Nightly check-in and mood journal
  semantic_memory.py        "What did I say about…" recall
  faces.py                  The code-drawn animated face
  hud.py                    Top and bottom status bars
  media.py                  Memes, images and the live camera preview on screen
  alarms.py                 Alarms, snooze, reminders and timers
  alarm_phrases.py          "صحيني بكرا الساعة سبعة" → an alarm, without the brain
  alarm_phrases_en.py       "Set a five-minute timer" → a timer, without the brain
  voice_commands.py         Memory, journal, diary and voice/face ID commands, in both languages
  ambient.py                Lo-fi mode
  games.py                  RetroArch launcher
  tv.py                     TV control (ADB, Roku, CEC, SmartThings, HTTP)
  self_coder.py             Writes new skills
  mcp_client.py             MCP servers as tools for the brain
  mcp_servers/gmail.py      BMO's own read-only Gmail MCP server
  mcp_servers/smarthome.py  Smart-home MCP server that finds devices by itself
  app.py                    Web control page and API (port 8080)
  remote.py                 Phone remote: QR code, messages from phones, swear filter
  config.py                 Default settings
  self_test.py              python aria.py --test: what is missing, and how to fix it
  log.py                    BMO's log: on the screen and in data/logs/bmo.log
  storage.py                Loads and saves JSON files safely (all or nothing)
  backup.py                 Daily copy of config.json and data/
  paths.py                  Every file path in one place
  skills/
    tools.py                Skills as tools for the brain, instant phrases, "are you sure?" list
    registry.py             Phrase patterns → actions (offline fallback)
    router.py               Runs the action
    vision.py               "What do you see", "read this", roasts
    selfie.py               Live preview, countdown, saved photo
    pc_control.py           Talks to the Windows PC agent
    spotify.py  home_assistant.py  notes.py  misc.py
  instagram/                Scheduler, captions, card images, browser automation:
                            web.py (login, photo, reel), story.py, page_js.py (scripts for the page)
  tools/                    One-off scripts (first settings, voice check, Spotify login, Instagram session import)
bmo_pc_agent.py             The agent that runs on your Windows PC
install_pc_agent_task.ps1   Starts the PC agent at Windows login
setup.sh                    Installs everything on a Raspberry Pi
requirements*.txt           Python packages; constraints.txt has the tested versions
download_arabic_voice.sh    Downloads the offline Arabic voice
wakeword/                   Wake word models ("hey bmo")
assets/                     Face detection model
sounds/                     Chimes
web/                        Control page, and remote.html for the phone remote
docs/images/                Pictures for this README
dynamic_skills/             Skills BMO wrote for itself
tests/                      test_offline.py runs everything, with no internet needed;
                            test_pretend.py has the pretend microphone, TV and Instagram page.
                            run_brain_corpus.py sends the sentences in commands.json to the real brain
.github/workflows/          Runs test_offline.py on GitHub at every push
voices/                     Piper voices (not in git)
data/                       Everything personal (not in git)
```

---

## Troubleshooting

**Where is the log?**
On the screen or in the journal while BMO runs, and in `data/logs/bmo.log` afterwards (the last 5 MB). `⚠` means something went wrong and BMO found another way; `✗` means it couldn't do what it was asked. To see only those:

```bash
grep -E "⚠|✗" data/logs/bmo.log
```

**Something doesn't work after installing or updating.**
Run `python aria.py --test`. It loads every package and the wake word model for real, and names the fix for whatever is missing.

**BMO doesn't hear me, or only sometimes.**
Each recording logs how much speech was heard, e.g. `[REC] Finished. Duration: 1.9s, speech: 0.9s (strong)`. If you often see `(none)` or `(weak)` while talking, your voice is reaching the mic too quietly. Move the mic closer to where you talk and away from fans. A better USB microphone helps more than any setting.

**BMO wakes up by itself.**
`wake_threshold` is too low. False wakes are harmless, because BMO gives up quietly if nobody speaks. But a very low threshold also lets a TV or video wake it.

**The Arabic voice sounds robotic or different.**
Look for `[TTS] ⚠ Fish Audio HTTP 402` in the log. It means your Fish account has no API credit for the chosen model. Set `"fish_audio_model": "s2.1-pro-free"` or add credit. Without Fish, BMO uses Groq's Saudi voice, which the free Groq plan limits to 100 requests a day, and then the local voice.

**BMO doesn't greet me when I come home.**
Greetings need a face enrolment ("remember my face as …") and the camera able to see you. BMO also stays quiet during quiet hours, in quiet mode, and while music, games or anything on screen is active.

**"Chill" starts music instead of quieting BMO.**
"Chill" is lo-fi mode. To make BMO stop talking on its own, say "quiet mode" or "leave me alone".

**A command goes to chat, or a chat triggers a command.**
Add the sentence to `tests/commands.json` with what should happen, run `myenv/bin/python tests/run_brain_corpus.py --only "<words>"`, and adjust the tool descriptions in `bmo/skills/tools.py`. When Groq is down, BMO uses the stricter phrase table, so say it plainly: "play Daft Punk on spotify", "next song".

**BMO says a command is owner-only, but it's me.**
Your voice wasn't recognised this time (a cold, a noisy room). Say it again closer to the mic, or refresh your profile with "remember my voice as Ahmad". Don't just lower `voice_id_threshold`, because that lets other people in: stop BMO and run `python bmo/tools/voice_check.py`, which measures a safe value.

**The log shows `onnxruntime … Failed to detect devices under /sys/class/drm`.**
Harmless. ONNX Runtime looks for a GPU the Pi doesn't have.

**Conversation mode answers things that weren't for it, or ignores you.**
Every decision is logged: `[CONVO] For BMO (0.21s): …` or `[CONVO] Not for BMO (0.28s): …`. When it ignores you, say its name in the sentence ("بيمو، …"), which always counts. When it answers the room, keep it for one-on-one chats and turn it off in a busy room.

**"BMO is already running (process N)."**
Only one BMO can run at a time: two would fight over the mic, the camera and port 8080. Stop the other one with `kill N`, or close its window.

**"Camera busy — skipped."**
Something else was using the camera at that moment. BMO's camera features take turns and retry.

---

## Credits

Made by **Ahmad** ([@ahmad3a4](https://github.com/ahmad3a4)).

BMO and *Adventure Time* belong to Cartoon Network. This is a personal fan project with no connection to them.

Built with [OpenWakeWord](https://github.com/dscripka/openWakeWord), [Piper](https://github.com/OHF-Voice/piper1-gpl), [Whisper](https://github.com/openai/whisper), [Groq](https://groq.com), [Ollama](https://ollama.com), [Fish Audio](https://fish.audio), [webrtcvad](https://github.com/wiseman/py-webrtcvad), [OpenCV](https://opencv.org), [Resemblyzer](https://github.com/resemble-ai/Resemblyzer), [sox](https://sourceforge.net/projects/sox/), RetroArch and the Raspberry Pi camera stack.
