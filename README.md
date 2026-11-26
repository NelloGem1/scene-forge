# 🎬 Scene Forge

**Turn any video's style into a ~2KB DNA fingerprint, then render infinite original videos that match it — on cheap local compute.**

No footage is copied. No YouTube ripping. Analyze videos you have rights to, learn their *craft*, and recreate the *pattern*.

## The Pipeline

```
video.mp4 ──► video_dna.py ──► dna/*.json (~2KB compressed style)
                                    │
POST /render {"dna":"<id>"} ──► scene_forge.py ──► new original .mp4
```

DNA captures: shot rhythm · color palette · audio energy · duration.
The renderer maps DNA onto a cinematic scene engine (establishing shots,
characters, lighting, particles, letterbox, film grain).

## Quickstart

```bash
pip install pillow
python scene_forge.py          # render farm on :8898 (4 parallel workers)
python video_dna.py my_clip.mp4 my-lesson   # -> lesson .md + DNA .json
```

```bash
curl -X POST localhost:8898/render -H "Content-Type: application/json" \
  -d '{"title":"MY CUT","dna":"my_clip"}'
# poll /status/<id> -> done -> /file/<id>
```

## API

| Endpoint | Purpose |
|---|---|
| `POST /render` | `{"title","scenes":[city,hero,fight,finale,button],"duration","dna"}` |
| `GET /status/<id>` | queued → rendering → done/error + progress |
| `GET /file/<id>` | download .mp4 |
| `GET /` | render gallery |

## Learn

`SCENE_CRAFT.md` — the complete dossier on how scenes are built:
shot vocabulary, composition, lighting, color grade, camera moves,
continuity rules, and the macro shot structure.

`video_dna.py` also writes auto-generated lessons into an academy
`learning/` folder — every analyzed video becomes a teaching module.

## Legal

For videos you own or have rights to analyze. DNA captures style
(metrics), never content — recreations are original renders.
