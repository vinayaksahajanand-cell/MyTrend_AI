# Movie-scene template shortlist (first pass), 2026-11-30

Desk research only: no clip was opened, downloaded or rendered; no GPU, no Pod, no pipeline setting changed. **The face/camera/lighting/hands ratings below are my expectations from the scenes as described, NOT frame inspections; every row must be confirmed on the actual clip (see "Verify first").** Viral evidence is thin: the searches found news and listicles, no view-count ranking.

## Rights flag (read first)
`CLAUDE.md` still says "original or licensed templates and music only", and Indian fair dealing is narrow (criticism, review, news; commercial use weighs against; even 10-40 s clips have been refused, e.g. Super Cassettes v. Hamar TV). A commercial app that ships film clips as templates is not clearly covered. So: movie clips are fine for PRIVATE technical tests only (outputs stay in git-ignored folders, nothing shown publicly); before launch there are two routes, licensed clips (studios or aggregators) or scenes we shoot ourselves, and even recreating famous dialogue can still raise rights questions. This belongs on the existing "Indian tech-lawyer review" track. Not legal advice.

## What decides difficulty (from our own tests)
Good: one dominant face, face at least about 300 px in a 1080x1920 crop, mostly frontal, even light, one continuous shot of 5 s or more, no hand across the face, no glasses or sunglasses. Bad (seen in our frames): hands near the face (face painted onto the hand), glasses (ghost rim), motion blur and extreme turns (warped eye), dark scenes, heavy beards, small faces, two faces (our setup swaps one face per frame).

## The 10 candidates
Difficulty 1 = easiest, 5 = hardest. "Conf." = my confidence that I remember the scene's look correctly.
| # | Scene (industry, type) | How to identify the original | Face | Camera | Light | Head | Hands | Diff | Conf. |
|---|---|---|---|---|---|---|---|---|---|
| 1 | **Iron Man** (2008, Hollywood) "I am Iron Man" final line (hero dialogue) | Marvel's official YouTube channel; search "Iron Man I am Iron Man ending scene" | medium close-up, frontal, goatee | mostly static, some cuts | bright, even | small | low | **2** | med |
| 2 | **Dangal** (2016, Bollywood) Mahavir Phogat's "Mhaare chhoriyaan chhoron se kam hain ke?" (emotional dialogue) | film's official YouTube upload; search the dialogue | close/medium, frontal, moustache | steady | daylight | small | low | **3** | med |
| 3 | **DDLJ** (1995, Bollywood) Simran's "palat" turn (romantic; female face) | Yash Raj Films' official channel; search "DDLJ palat scene" | close-up, near frontal | slow | daylight | one clean turn | none expected | **3** (1995 source is SD: face size is the risk) | high |
| 4 | **Gladiator** (2000, Hollywood) "Are you not entertained?" (action/hero) | official studio clip; search the line | medium, beard, dust | moves | sun | large, shouting | low | **3** | med |
| 5 | **Once Upon a Time in Hollywood** (2019) Rick Dalton pointing at the TV (comedy/reaction) | named in meme listicles as a most-recycled reaction; search "Rick Dalton pointing" | medium, frontal | static | indoor | small | pointing arm (check it stays off the face) | **3** | low-med |
| 6 | **Titanic** (1997) "I'm flying" bow scene (romantic) | official clip; search "Titanic I'm flying scene" | two faces, 3/4 and profile | orbiting | golden hour | moderate, wind hair | arms outstretched | **4** (two faces) | high |
| 7 | **Hera Pheri** (2000, Bollywood) Baburao "Utha le re baba" (comedy) | search the dialogue; use the film's official upload | medium, frontal | static | indoor | moderate | animated gestures | **4** (glasses) | high |
| 8 | **Dhurandhar** (2025, Bollywood) Akshaye Khanna entry, "FA9LA" moment (hero entry) | named by exchange4media as one of December's most remixed film moments; search "Dhurandhar FA9LA entry" | unknown | entry shot, likely moving | likely dark | likely large | unknown | **4** (unverified; very current) | low |
| 9 | **KGF** (Rocky Bhai "Violence" dialogue; check whether Chapter 1 or 2) (South hero) | search the dialogue; use the official upload | dark, beard, possible sunglasses | slow | low-key | small | cigarette or hand near face possible | **4** | low-med |
| 10 | **Pushpa: The Rise** (2021, Telugu) "Pushpa naam sunke flower samjhe kya" with the chin-rub gesture (South hero) | named in coverage as the dialogue that became a reel format; search the dialogue | medium, beard | steady | daylight | small | **hand to chin on the key beat** | **5** | high |

## Best 5 (product value times feasibility)
1. **Iron Man "I am Iron Man"** (global hero line, easiest technically)
2. **Dangal dialogue** (Bollywood emotional, large Indian audience)
3. **DDLJ "palat"** (Bollywood romantic, and our only female pick; confirm resolution first)
4. **Dhurandhar entry** (the most current Indian trend in the research; only if the clip passes the check)
5. **Hera Pheri "Utha le re baba"** (comedy is the most shareable category; glasses make it a later test)

## Easiest 3 for the first technical tests
| Template | Why it suits face swapping |
|---|---|
| **Iron Man ending** | One dominant frontal face in a medium close-up, bright even light, little head movement, hands away from the face: the closest to the conditions where our pipeline looked best (male02 close-ups). |
| **Dangal dialogue** | Frontal face during speech in daylight with a steady camera; mouth movement tests expression handling; the older, moustached face tests identity transfer. |
| **DDLJ palat** | Close-up with a single clean head turn and daylight; it covers romantic and female faces (our earlier female template looked good). If the 1995 source is too soft or the face is under about 300 px, swap in Gladiator (HD, large face). |

Process per test: one 5-10 s single-shot segment, our current best configuration (swapper plus occlusion mask), one source image, judge by frames. No new experiment design is needed beyond that.

## Verify first (10 minutes per clip, owner or me once clips are available)
Open the clip, pick the cleanest single-shot 5-10 s window, note the start and end timestamps (record timestamps, not copies), and check: resolution of the face at a 1080x1920 crop (about 300 px or more), no cut inside the window, no glasses or sunglasses, no hand across the face, face visible for the whole window. Drop any that fail.

## Sources
- [Reels dialogue trends in India (Free Press Journal)](https://www.freepressjournal.in/viral/body-mein-sensation-reel-creator-asks-bihari-locals-about-instagram-trend-viral-video-will-make-you-laugh-out-loud)
- [Dhurandhar's FA9LA moment and content seeding (exchange4media)](https://www.exchange4media.com/media-others-news/how-dhurandhars-fa9la-moment-shows-the-rise-of-content-seeding-in-indian-cinema-150464.html)
- [Pushpa memes and reactions (Telangana Today)](https://telanganatoday.com/these-popular-pushpa-memes-will-surely-lighten-up-your-day)
- [Famous scenes that became memes (Den of Geek)](https://www.denofgeek.com/?p=1006054)
- [Movie moments that became memes (Bolavip)](https://spoiler.bolavip.com/en/movies/15-epic-movie-moments-that-transformed-into-meme-sensations)
- [Indian copyright law and fair dealing (BananaIP)](https://www.bananaip.com/intellepedia/indian-copyright-law-and-fair-dealing)
- [India's fair-use clarity problem for creators (Bar and Bench)](https://www.barandbench.com/columns/youtubers-in-peril-why-indias-fair-use-laws-need-urgent-clarification)
