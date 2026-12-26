# amber-loom

Scheduled cross-poster. A PC publisher puts each short on a draft release of this repo (a `video.mp4`, then a
`post.json` with the slot time and caption). `.github/workflows/social.yml` calls `social.py`, which posts every
short whose slot has passed to Instagram and TikTok.

- Post state is kept in `state.enc`, encrypted with the `STATE_KEY` secret, so a rerun only does what is left.
- All keys live in this repo's GitHub secrets; nothing secret is in the code.
- To test without posting, run the workflow by hand with dry run on.

## The studio (off by default)

`.github/workflows/studio.yml` makes a whole short film, from the idea to the booking, with nobody at a keyboard.
`studio/pipe.py` holds the steps; its state, the scripts and the films live only in a private store.

| Job | What it does | What it holds |
|---|---|---|
| reserve | carries on with unfinished work, or starts a new film if few are waiting | store, `STATE_KEY` |
| write | AI writes the script; a second AI checks every claim on primary pages | `STATE_KEY` in the opening step only; AI login, backup worker's token |
| plan, pick | plain code accepts the script, hands out the lines, picks the takes | store, `STATE_KEY` |
| voice | speaks two lines a machine, up to five machines; the voice packages run as a separate user behind walls | `STATE_KEY` in the opening step only, before any package is installed; nothing after it |
| scene | AI builds the film as a separate user behind walls | `STATE_KEY` in the opening step only; the AI login stays with the runner's user (`proxy.py`), the AI itself gets a stand-in value |
| stage | checks the files the AI left | store, `STATE_KEY` |
| render | up to eight machines run the AI-written code without network or keys; `film.py` inspects the built film first (`arms.py`: no arm whirls, snaps away for a frame or goes through a body, and no prop blinks or jumps when it is swapped) | `STATE_KEY` in the opening step only; nothing after it |
| finish | mix, 1080p and 1440p files, every machine check | store, `STATE_KEY` |
| judge, decide | AI reviews the pictures; plain code decides | judge: `STATE_KEY` in the opening step only, AI login, backup worker's token; decide: store, `STATE_KEY` |
| book | the only job with posting keys; no AI | posting keys, store, `STATE_KEY`, notice |
| fail | counts the try, tells the owner once | store, `STATE_KEY`, notice |

- Settings: `studio.json`. `enabled` is the off switch, `new_per_day` the daily cap, `waiting_max` how many booked films may
  wait. No new film starts while films begun in the last 24 hours have used `day_minutes` of model time. Only the word `true` turns it on; a file that cannot be read means off.
- A step is tried twice, then the film is skipped. A usage limit pauses it, at most three times per step. A film gets at most 14
  AI calls (refused ones count), 720 minutes of model time, two render runs per scene version and one fix round.
- A low score alone never drops a film: after its one fix round it is booked with the owner's standing override. A no from
  either judge on facts, safety, honesty or copying always stops it, whatever the average.
- A verdict is bound to the SHA-256 of both films, the script and the post; it is compared again right before each upload.
- When YouTube has a film and another platform fails, only the missing part is tried again until the slot, with a notice.
- `STATE_KEY` protects files that anyone can download, so make it random and at least 32 characters, for example
  `openssl rand -hex 32`. The studio stretches it with scrypt and refuses a shorter one. `social.py` uses the same secret for
  `state.enc`: after changing the secret, encrypt that file again with the new one.
- Walls (`sandbox.sh`, `walls.sh`, `probe.py`): code from an AI, and every voice package, runs as a user that can write only its
  own folder and a private `/tmp`, sees no other process, no system socket and no network (only the step that installs the
  voice and Whisper packages has one, with nothing private in reach). Each start proves this first and stops
  the job if any wall is missing. Only sealed files leave: each upload is preceded by a look at every file.
- Packages: exact versions with hashes in `studio/requirements`. To renew them, edit `in/*.in` and run `uv pip compile` with
  `--generate-hashes --python-version 3.11 --python-platform x86_64-manylinux_2_28`. Actions are pinned by commit.
- Every run starts at the last finished step, so running it often is safe. GitHub skips most timed runs,
  so the `wake` job in `social.yml` also starts it, about every hour, when no run works or waits.
- Test run: start it by hand with `dry_run` on. It makes a real film, posts nothing, keeps its work apart, and its run name
  starts with `[no-post]`. `force` makes one real run while the studio is off.
- Nothing private is in this repo. The private kit is pinned by the variable `KIT_SHA`; any other copy is refused. Bundles
  between jobs are encrypted, because artifacts of a public repo can be downloaded by anyone. Logs never carry scripts,
  scores or reasons; those are in the store.
- Tests: `python -m unittest discover -s studio/tests` (needs numpy, soundfile, scipy, pillow, cryptography, pyyaml).
- Before pushing: `cp tools/pre-push .git/hooks/pre-push`.

Secrets: `B2_KEY_ID`, `B2_APP_KEY`, `B2_BUCKET`, `STATE_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`, `SUBSCRIPTION_DISPATCH_TOKEN`,
`YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`, `META_PAGE_ID`, `META_PAGE_ACCESS_TOKEN`, `TELEGRAM_BOT_TOKEN`,
`TELEGRAM_CHAT_ID`, `NOTICE_LABEL`. Variable: `KIT_SHA`.
