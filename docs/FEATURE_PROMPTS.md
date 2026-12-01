# Feature prompts for another bot (version 2, with lessons learned)

Each section is one prompt for an AI coding assistant (Claude) working in another
bot's codebase. Copy the text inside a block as it is.

**How to use them**
- Give them one at a time, in this order. 2 and 3 need 1. 5 needs 4 and 6. 13
  needs 11 and 14.
- Every prompt asks the assistant to read that bot's code first and adapt the
  idea. None of them assumes this bot's file names.
- If the assistant can read this bot's code (for example at
  `D:\story_bot_studio\story_bot_studio`), add this line to a prompt: "This
  bot's code does the same thing; use it as a reference."
- The "Lessons" lines in each prompt are mistakes that were actually found while
  building and testing these features. Keep them in the prompt.

Start every session with this prompt:

```
Before writing code: read how this bot writes scripts, renders videos, builds
metadata, uploads (including any queue / retry / "upload now" path), cross-posts
to other platforms, stores data (which database, and whether CI pushes it
anywhere public), and how its dashboard is built. Do one feature at a time,
write tests for each, run the whole test suite after each, and never change
anything on YouTube or any live platform without asking me first.
```

---

## 1. Video QA gate (nothing publishes without passing)

```
Add a mandatory Video QA step between "video rendered" and "video published".
First read how this bot writes scripts, renders, builds metadata and uploads, and
tell me where the gate will sit (every upload path: the direct upload, the
pending/daily queue, any dashboard "upload now" button, and every cross-post to
other platforms) before you write code.

Build real automated checks, each returning issues with severity
(critical / review / major / minor), scene number, time in the video, evidence and fix:
- Script: stock filler sentences (also the bot's own padding templates), a sentence
  reused in 2+ other videos, the same sentence in more than one scene, near-duplicate
  scenes (difflib >= 0.85), an ending that trails off.
- Facts (history/documentary/true stories): the script must come from a traceable
  source (e.g. a Wikipedia article); every dated or named line is checked against
  the FULL article text; no source = critical; unsupported claims = review
  (critical if more than 30% of scenes); a future year told in past tense and
  impossible dates (Feb 30) = critical.
- Storyboard: write each scene's real start time at render (scene_timings.json),
  its narration and the footage actually on screen; flag stock footage whose
  description shares no word with the narration or the video's title; more than
  half of the scenes unrelated = critical.
- Render (ffprobe/ffmpeg JSON output): video and audio streams, audio not silent
  (volumedetect max), orientation, 16:9 / 9:16, at least 1080p, H.264/AAC, video
  not shorter than the narration, Shorts at most 3 minutes.
- Subtitles: text matches the final narration (difflib >= 0.85).
- Metadata: no filler/repeated sentences, at most 15 hashtags, description within
  YouTube's 5000 chars, chapters start at 0:00, are >= 10 s apart and match real
  scene starts, every stock clip credited, fact videos carry their source link.

Verdict: any critical or 4+ majors = blocked (never published anywhere, including
cross-posting, and can never be approved); any review item = held (approve /
reject); else pass. Save the report as JSON next to the video and in a database
table linked to the video row. Dashboard page with reports, issues, storyboard,
Approve / Reject for held videos.

Fix the causes too: remove any code that pads scripts with stock sentences (a draft
that is too short is asked for again, then dropped - never padded), and build
YouTube chapters from the real scene timings (no fixed intervals; no timings = no
chapters).

Lessons from building this before:
- The queued/daily uploader rebuilt the metadata at upload time and lost credits,
  source link and footer. Save the checked metadata as metadata.json next to the
  video and upload exactly that. Keep metadata.json, scene_timings.json and
  qa_report.json when the run folder is cleaned and in the CI artifact.
- Put the gate inside the queued uploader and inside the one function every
  cross-post goes through, not only in the main pipeline.
- If the gate itself crashes, hold the video for review; never let it through.
- Videos made before the gate existed have no report: let them keep the old
  behaviour instead of stranding them.
- Storyboard false positives to avoid: an AI picture generated from that scene's
  own line is related by definition; a "like and subscribe" line can show any
  footage; a clip record whose name is only an id ("jsc2025m000255") cannot be
  judged; match words on their first five letters (volcano/volcanic).
- Run every check on real past scripts and on synthetic renders (silent audio,
  640x360, filler sentence, Feb 30, 28 hashtags, unrelated footage) and show me
  the verdicts and any false positives.
```

## 2. Re-edit instead of discarding a failed video

```
Depends on the Video QA gate. When a video is blocked ONLY because stock footage
does not match its narration (every critical is a footage one and there are fewer
than 4 majors), do not drop it: remake the flagged scenes with a picture generated
from that scene's own line (no stock at all for those scenes), keep every other
scene and the narration, re-join, and run QA again. At most 2 re-edits, then it
stays blocked. Other problems (facts, script, render, metadata) are never
re-edited. Keep a state file in the run folder (attempts, scenes excluded from
stock) so a resumed render honours it.
Lessons: delete the flagged scenes' rendered files, their clip files AND any
"overlay already applied" markers, or the remade scene loses its overlays. After
the re-join, every overlay applied to the whole video (e.g. an animated hook) must
be applied again. Test with a real blocked report: show which scenes it remakes
and that passing videos are untouched.
```

## 3. Bot-to-bot API with keys, permissions and per-channel access

```
Give this bot an HTTP API (/api/v1) so other bots can read and manage it, and let
it connect to other bots' APIs.
- Dashboard tab "Bot API": create keys with a name, permissions (read / write) and
  the channels the key may use (tick boxes + "All channels, new ones too").
  Requests are checked against a SHA-256 hash. Keep the key itself only in a
  git-ignored credentials file (NOT in a database that CI pushes anywhere) so a
  Copy button can fetch it; never put it in the HTML or the session/flash cookie.
  The Copy endpoint requires a custom header (forces a CORS preflight). Revoke and
  Delete buttons.
- Endpoints with "Authorization: Bearer <key>": GET /api/v1 (no key: name,
  version, endpoint list), /status, /channels (only the key's channels), a
  channel's videos and topics, POST topics (into a topic bank; optionally build
  the video), POST generate, POST a video's title/description/tags (check the
  video belongs to that channel and YouTube's limits; uploaded video = change on
  YouTube, not uploaded yet = change the saved metadata), GET job status.
  A channel the key was not given is neither listed nor reachable (404).
- If the server may listen beyond localhost, answer other machines only on
  /api/v1; every dashboard page stays local-only.
- "Connected bots": add another bot by name, URL and key, Test (calls /api/v1
  and /api/v1/status), Remove, and a helper call(name, method, path, body).
- Never return tokens or passwords of any platform. Write docs/BOT_API.md.
Test with a real server: no key 401, read key on write 403, other channel 404,
revoked 401, connect the bot to itself and call it.
```

## 4. AI SEO Expert (on real data)

```
Add an "SEO Expert" tab, per channel.
Data: the channel's latest uploads (YouTube Data API: titles, tags, descriptions,
views, length, privacy), YouTube Analytics when connected (per-video views,
minutes watched, average view duration and % watched, retention curve and where
viewers drop, search terms, traffic sources; try impressions/CTR and say when the
API refuses), YouTube search suggestions as free keyword demand
(suggestqueries.google.com, client=firefox, ds=yt: demand, not volume), and
competitors' best recent videos if the bot tracks competitors.
Features: a channel audit (score, strengths, problems with evidence and fix,
keywords with intent, title formulas, next topics with a first-line hook, each
addable to a topic bank that the daily run uses before choosing a subject
itself) and per-video optimisation (3 titles under 70 chars, description whose
first 150 chars carry the keyword, 10-15 tags under 480 chars, 3 hashtags).
Apply only the ticked parts on YouTube. Use the stronger model available.
Every applied change is recorded with the video's views; 7 days later views per
day after vs before is shown (better / worse / same). The model must name videos
by title and list missing data instead of guessing.
Lessons:
- When the Analytics API is disabled in the Google Cloud project, Google answers
  403 for every query: detect it once and say "enable YouTube Analytics API in
  project X" with the link, instead of ten 403 lines.
- The model once used the whole old title as the "keyword": require 1-4 words
  taken from search terms / demand data, and reject longer ones.
- Always keep, with their blank lines: the Source line, the whole Credits block and
  the "Watch next" links. Strip stock filler sentences.
- Hooks and topics must be true: on a fact channel check every proposed
  title+hook against its subject's Wikipedia article (send the intro plus the
  paragraphs that share words with the claim, not just the first 2500 chars) and
  drop the unsupported ones, listing why. Opinion/teaser words and questions are
  fine; concrete claims (names, numbers, dates, events) must be in the source.
  (A model wrote "Hedy Lamarr invented Wi-Fi" and "Elvis was drafted in 1957".)
```

## 5. Autopilot: SEO, thumbnails and cleanup without clicking

```
Run once a day per channel inside the scheduled job (and from a "now" button):
pick public videos at least 3 days old that do worse than the channel's median
views per day and were not changed in the last 30 days; give the 2 weakest new
SEO (from the SEO Expert), 1 a new thumbnail (from the Thumbnail Studio, only if
it passes the card check and its shape fits the video), clean stock filler
sentences out of up to 10 descriptions (no AI), and measure changes that are a
week old. Log everything (show the log on the SEO tab); one daily summary
notification. Setting: AUTOPILOT=off|all|seo|thumbnails (default off) and
AUTOPILOT_SKIP=channel_a,channel_b; in CI read them from repository variables.
Add a CLI one-video trial (--channel --video --what seo|thumbnail|cleanup) that
runs even when the autopilot is off. Before enabling, run it on ONE video live and
show me the before/after as YouTube returns it.
Lesson: YouTube's read right after an update can still return the old text;
re-read after a few seconds before reporting.
```

## 6. Thumbnail Studio + verification + no picture-less cards

```
Thumbnail Studio tab: pick a video, design 1-3 cards in the channel's own style
from its title and an optional direction, "Redraw with my text" (same picture,
edited words, no new AI image), "Set on YouTube" (refuse if the card fails the
check, if a 16:9 card would go on a Short or a 9:16 card on a long video, or if
the video is not on this login's channel - compare videos.list snippet.channelId
with channels.list(mine)).
To make Redraw possible, every card design must save its plan (the words and the
scene) and its picture next to the card, and accept "reuse the saved picture".
The direction is passed to every card-planning prompt.
Verification: store every card the bot sets, as made (never reshape it). Once the
video is public compare what YouTube shows with the stored card: Shorts
sardefault.jpg (what the Shorts shelf shows) - but it returns 404 for many Shorts,
so fall back to maxresdefault.jpg, where the tall card sits in the middle; long
videos mqdefault.jpg. Cut YouTube's picture to the card's shape around its centre
before comparing. If different, set the stored card again after confirming the
video belongs to this login's channel; max 4 tries per video.
A card with no picture (image service down) must never be made or uploaded: every
fallback that paints a gradient / plain colour / "painted sky" instead of a
picture must raise "not ready", so the video is held and its thumbnail is made
again on a later run. A missing thumbnail file means "make it again", never
"video lost". Thumbnail Studio must show progress in place (fetch + poll the job),
not reload the page for each card.
```

## 7. Competitor hook analysis

```
From the competitors' best videos of the last 30 days (views per day vs their
usual, title, start of description, tags: all public data) produce hook patterns
and why they work, title formulas, thumbnail text styles, gaps nobody covers, what
underperforms, and 8 original hooks + titles for us, each addable to the topic
bank. Never copy a title, line or thumbnail: drop any suggested title too close to
a competitor's (most words shared, or 3 words in a row). Hooks must be true: on a
fact channel check each against its Wikipedia article (as in prompt 4) and drop
the unsupported ones. Ask the model to name the person or thing in the title (no
anonymous "this star" teasers - they cannot be checked). Store and show the
latest analysis; with no competitor videos say so and do not call the model.
```

## 8. Sound design

```
Add hits, transitions and an ambient bed under the narration, synthesised with
ffmpeg (lavfi noise, sine sweeps, envelopes) so nothing is downloaded or licensed.
A palette per channel style (e.g. space: boom + whoosh + machine hum; history /
nature: boom + deep whoosh + wind; ocean: boom + deep whoosh + deep water;
cartoon: sparkle + pop), placed from the real scene timings: a hit on the first
frame, a transition 0.35 s before each cut, a bed at about -32 dB with fades. Mix
before the background music, passing the voice through unchanged (no limiter, no
normalising). Test on a synthetic video and show the levels and a waveform: the
narration level must not move by more than ~1 dB.
Lesson: transitions at -20 dB were inaudible; about -12 dB is right. They land in
the short pause each scene has before its cut, so test with a voice that has that
pause, and measure the pause's level before and after.
```

## 9. Motion graphics with Remotion

```
Add a remotion/ project (React) rendering transparent overlays (VP8 WebM,
yuva420p) from JSON props: HookTitle (the hook's words pop in, key word in the
channel's accent colour, top of frame), YearCounter (counts to the future year a
scene names, for science/space/money channels), Timeline (a marker travelling to a
past year, for history/nature/biography channels). At most 3 overlays per video,
laid over the scene clips with ffmpeg before the scenes are joined; if the video
opens with a preview/teaser montage, lay the hook over that opener instead and do
not burn a static title there. Year counter fallback: if no scene names a year,
use the year in the title on scene 2. Skip silently if Node/Remotion fails. Pin
exact versions, bundle OFL fonts with their licences, add Node + npm ci +
`npx remotion browser ensure` to the CI workflow, keep node_modules out of git.
Note Remotion's licence (free for individuals and companies up to 3 people).
Show me a frame of each overlay.
Lessons: an "overlay applied" marker must be deleted whenever the video it was laid
on is rendered again (resume, re-edit), or the new video has no hook. The opener's
blur must reach the bottom of the frame, or other scenes' captions stay readable
under the hook.
```

## 10. Cartoon channels: animate, never stock

```
If a channel is a cartoon/doodle channel, it must never receive real stock footage
(check any "stock footage for all channels" setting: only naming the channel
explicitly may bring footage back) and its scenes should be animated in layers:
cut the character from the picture (a small open model run on the CPU, e.g.
IS-Net via OpenCV), move background and character separately (camera drift,
breathing, bob, a squash on landing) with themed floating sprites. Render one test
scene and show me 4 frames.
```

## 11. Phone notifications with Approve / Reject (Telegram)

```
Send Telegram messages (bot token + chat id in .env; dashboard card: save token,
"Connect & test" finds the chat from getUpdates and sends a test message,
"Send to CI"): video uploaded (link), held for review (top issues + Approve /
Reject inline buttons, callback qa:approve:<id> / qa:reject:<id>), blocked
(reason), daily autopilot summary, /status and /approve <id> on request. The
scheduled job reads button presses with getUpdates at its START (offset saved
with the bot's state) so an approval uploads in that same run. Obey only the
owner's chat id; a blocked video cannot be approved. Test with a fake Telegram
API: owner approve works, stranger ignored, blocked refused, /status answers,
a press is acted on only once.
```

## 12. Small guards worth copying

```
- Duplicate guard: before every upload read the channel's own upload list once per
  run (private and scheduled included) and block a title that matches an existing
  one (ignore the "| Channel" suffix, hashtags, emoji and punctuation; the same
  words in another order count).
- Never lose a waiting video: keep every file the uploader needs (video, thumbnail,
  metadata.json, qa_report.json, scene_timings.json, subtitles) in the CI artifact
  and the restore list; a missing thumbnail means "make it again", only a missing
  video means "lost".
- Free image allowance (Cloudflare Workers AI): the cheaper flux-1-schnell first
  for scene pictures, the better flux-2-klein first for thumbnails; remove the
  retired SDXL models; schnell accepts only prompt and steps (width, height or
  seed make it answer 400).
- Dashboard: tabs in a left sidebar on wide screens (MENU, separators between
  groups, the same sidebar on every page); on top of each channel show its Gmail,
  quota project, uploads today / limit, connection and other platforms.
- SQLite: never write on every connect (a migration UPDATE on every connect made
  every page take the write lock and fail with "database is locked" while a job
  wrote); give every connection a 30 s busy timeout.
- Dashboard errors: log the full traceback to logs/dashboard_errors.log and show
  its last line on the page instead of a bare "Internal Server Error".
- ffprobe: read only the first CSV field (a stream with an ICC colour profile is
  printed as "video," and a valid video was refused as having no video stream);
  better, use JSON output.
```

## 13. Channel Guardian (an "AI person" watching every channel)

```
Add a Channel Guardian that runs inside the scheduled job (after uploads) and from
a "Check now" button, and looks at every channel like a person on duty. First read
how this bot stores videos, runs, analytics and comments, and tell me what each
watcher will read before writing code.
Watchers, each producing findings (severity critical / warn / info, channel, title,
detail, what was done), de-duplicated by a key so the same problem is one row that
updates "last seen" and closes itself when it is gone:
- Health: uploads paused by a quota/backoff, a login that stopped working.
- Runs: the last scheduled runs failed (CI API with the run's own token).
- Videos: blocked by QA, stuck "waiting to upload" over 2 days (retry the upload
  ONCE by itself, remember that it did), held for approval over 1 day (remind).
- Thumbnails: the thumbnail health check (prompt 14), at most 3 fixes a day.
- Analytics: a day with zero views, views under 40% of the usual, or a spike
  (then add a follow-up topic about that video to the topic bank).
- Comments: new comments only (the first run only records a baseline; at most 5
  per run), classified by the AI as question / praise / spam / abuse; draft a
  short, true reply.
- Competitors: a video doing 5x their usual within 3 days of publishing.
- SEO topics: a channel audit once a week, and each day its best new topic (with
  a first-line hook) goes into the topic bank, so the owner does not have to choose.
Small, safe fixes are done alone and logged. Anything public or risky (reply to a
comment, hold a comment for review, pause or resume uploads) becomes a pending
action approved or rejected on the dashboard or with Telegram buttons (callback
g:approve:<id> / g:reject:<id>, owner's chat only). New warn/critical findings go to
the phone once; a short daily report once a day in the evening. Dashboard tab
"Guardian": waiting decisions first, open findings, resolved ones folded; two
parts: what the CI runs found (load the runs' database from wherever CI saves it,
e.g. a state branch) and what this PC found. Switch off with GUARDIAN=off.
Test with a fake YouTube and a fake Telegram: first run sends no old comments, a
stuck video is retried once, a spam comment asks before hiding, approve runs once.
```

## 14. Thumbnail health check and self-fix

```
Add a thumbnail health check for every public video of each channel: fetch what
YouTube shows (sardefault.jpg for Shorts with maxresdefault.jpg as fallback,
mqdefault.jpg for long videos) and label it: OK, the auto frame YouTube picked
(no custom card), a card of the wrong shape, a card with no picture (blank or
nearly one colour), text cut off, or a different card than the one we stored.
Save the result per video with a time.
Fix: if we stored the card made for this video (thumbnail memory, or the run's
thumbnail file), set it again when its shape fits; otherwise design a new one in
the channel's style from the video's current title and set it, only if it passes
the card check and its shape fits. At most 3 fixes per channel per day in the
scheduled job, plus "Fix" per video and "Fix all". Show the health as a small
table on the Thumbnail tab (picture, label, Fix button).
Run it read-only on the real channels first and show me every problem it finds
with the picture, so false positives are caught before any fix.
```

## 15. Why a competitor video is getting views

```
On a Competitors tab, under each competitor video add "Analyse". It reads the
public data (title, description, tags, views, views per day vs that channel's
usual, publish date, length) and the thumbnail image (send the image to a vision
model; say when it could not be attached) and returns: the hook (title +
thumbnail together), the curiosity or emotion used, thumbnail layout (text
words, colours, focus, faces present yes/no), the SEO (keywords in title / first
lines / tags), length and timing, 3 lessons, and 3 original title + hook ideas
for our channel, each addable to the topic bank or made into a video with one
click.
Rules: never identify a real person from their face (describe only "a person";
a name is fine only when written in the title or on the image), never copy their
title, lines or picture (drop ideas too close to their title), hooks must be true
(fact check as in prompt 4). Use published_at for age, not a "3d ago" text. Keep
the last analysis per video so a reload does not call the AI again.
```

## 16. When the PC's network blocks Telegram

```
Some owners' networks block api.telegram.org, so the dashboard's "Connect & test"
cannot reach Telegram. Add a CI workflow (manual run) that restores the private
settings, calls getMe, reads getUpdates for private chats (the owner pressed Start
on their own bot) and sends that chat a test message that contains its chat ID.
The CI log is public: print the bot name only, mask the chat ID (::add-mask::) and
never print the token. Dashboard card: "Find my chat from CI" starts it; the owner
reads the ID on the phone and pastes it; "Send to CI" updates the secret. If no
message was found, say exactly: open YOUR bot (not BotFather), press Start, run again.
Lessons for "Send to CI": `gh auth status` fails when ANY saved account's token
expired - check for a working token instead. Only the repository owner can set a
personal repo's secrets and variables: use the owner's gh token if it is signed
in, and say so plainly if it is not.
```

## 17. A simple, self-running dashboard

```
Make the dashboard say what the bot does by itself instead of asking the owner:
- Every platform's setup (YouTube, TikTok, Facebook, Analytics...) lives inside
  that platform's own tab, not in a separate Setup menu; old links and hints point
  to that tab, and a "Send to GitHub/CI" button sits where settings are changed
  (not only in a setup card that disappears once setup is done).
- On the SEO, Thumbnail and Competitors tabs, each automatic job shows an
  "Automatic" label with when it last ran and what it changed, and only a small
  "now" button; remove long explanations and walls of text.
- The SEO Expert picks topics by itself (weekly audit, a daily topic into the
  topic bank); QA checks and fixes; the owner only approves held videos.
- Thumbnail Studio must not reload the whole page for each card.
Check every tab on a wide and a phone-sized screen with screenshots (headless
Chrome cannot go below ~500 px wide: screenshot at 500, or the right side looks
cut off when it is not). On phones nothing may be wider than the screen: tables
scroll sideways, rows wrap.
```

## 18. Small fixes

```
- Animated hook over the opener (see prompt 9), no static title under it.
- Year counter fallback: if no scene names a year, use the year in the title on
  scene 2.
- Keep the scene timings file when cleaning a run folder and in the CI artifact, so
  chapters and QA can be built after a resumed run.
- Channels with "verified facts" on pick topics from their own genre only (filter
  the source subjects by genre before choosing; a mystery channel asks for
  mysteries, never the default heroes/sports list).
```

## 19. Prove it end to end (do this last)

```
Build one real video end to end on this PC with uploading switched off, through
every new step (timings, sound, overlays, Video QA, re-edit if needed, metadata),
keep the run folder, and show me: the QA verdict, the storyboard, 4 frames
(including the first 3 seconds), the metadata's credits and source line. Fix
anything it finds; unit tests alone did not catch three real bugs here (a valid
video refused because of an ICC colour profile, the hook missing after a re-edit,
captions readable under the opener). Then check the first scheduled CI run on the
new code: Node/Remotion installed, Telegram read, Guardian and autopilot ran.
```
