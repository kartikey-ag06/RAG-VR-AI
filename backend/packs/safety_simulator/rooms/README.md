# How we build a training room

A **room** is one practice scenario for one client: a 3D space with objects, the **ordered steps** a trainee
must do on those objects, and the scoring rules. It is **data, not code**: one `room.json` file (plus optional
3D model files) in its own folder. The same file drives all three devices:

| Device | What the trainee sees |
| --- | --- |
| VR headset (Quest, any WebXR browser) | the 3D room; point and pull the trigger (or pinch) to select |
| Desktop / laptop browser | the same 3D room; drag to look, WASD to walk, click to select |
| Meta Ray-Ban Display glasses | no 3D: the current step and the room's objects as a list (`/safety-simulator/glasses`) |

The trainer never edits rooms. They pick one of their organisation's rooms and assign it to a trainee.

---

## The workflow (about 30 minutes for a simple room)

1. **Copy the template.** Pick an id: lower-case letters, digits and dashes, e.g. `acme-valve-isolation`.
   ```bash
   cp -r backend/packs/safety_simulator/rooms/_template backend/packs/safety_simulator/rooms/acme-valve-isolation
   ```
   Folders whose name starts with `_` (like `_template`) are never loaded, so drafts can live there too.
2. **Edit `room.json`.** Set `id` (the same as the folder name), `title`, `clients` and the objects and steps.
   See the field reference below.
3. **Check it.** This runs the same checks as the server:
   ```bash
   python backend/packs/safety_simulator/rooms.py backend/packs/safety_simulator/rooms/acme-valve-isolation
   # OK  acme-valve-isolation  v0.1.0  rev 92cdcf9e46cd  3 steps  guided  5 min  -> acme
   ```
   On a mistake it prints `FAILED` plus the file and field, e.g. `step 'close_valve' targets unknown object 'valv'`.
4. **Preview it.** Restart the server (rooms are read at start-up). Sign in with a trainer key of that client,
   open **Trainer workspace** and click **Preview in 3D**. Walk around and click every object: is each one easy to
   find from where the trainee starts? Then assign it to a test trainee key and play it once on each device
   (desktop, a headset if you have one, `/safety-simulator/glasses` at 600 × 600).
5. **Run the tests**: `python -m pytest -q tests/test_safety_rooms.py`. They load every room in the folder.
6. **Commit and open a PR.** After it is merged and deployed (a server restart), the client's trainers see the room.

> ⚠️ **An invalid `room.json` stops the whole simulator from loading** (for every client), with the reason shown
> on `/admin` (the module shows as *failed*). That is on purpose: a broken room never reaches a trainee. So always
> do step 3 and step 5 before you merge.

### Changing a room that is already in use

Edit it, bump `version` (`1.0.0` → `1.1.0`) and follow the same workflow. Safe by design:
- Every assignment keeps a **frozen copy** of the room version it was given. Trainees in the middle of an attempt and
  old scorecards are not affected. New assignments get the new version.
- The server tracks a **revision** (a fingerprint of the file content), so an edit is detected even if you forget
  to bump `version`. Still bump it, because the version is what people read on scorecards.
- Don't delete a room that clients still use. Remove the client from `clients` instead. Old scorecards keep their
  copy either way.

---

## Coordinates: where things go

All sizes and positions are in **metres**.

```
            back wall (z = -depth/2)
        ┌──────────────────────────┐
        │      [pump]   [valve]    │      y = up (0 = floor, eye height ≈ 1.6)
        │                          │      x = right
        │                          │      z = towards the trainee
        │            ▲             │
        │         trainee          │      the floor is centred on (0, 0, 0)
        └──────────────────────────┘
            front (z = +depth/2)
```

- `position` is the **centre** of the object. A 1 m tall box standing on the floor has `y = 0.5`.
- The trainee starts at `scene.spawn.position` (default `[0, 1.6, 2.5]`) and looks at `scene.spawn.look_at`.
- Put the objects of the procedure **in front of the spawn** (negative z), 1.5 to 4 m away, at 0.8 to 1.6 m height.
  Then nobody has to search for them on a desktop screen, and in VR they are within reach.
- Every object must be inside the room. The check refuses `x: 30` when you meant `x: 3.0`.

---

## Field reference

### Room
| Field | Required | Meaning |
| --- | --- | --- |
| `id` | yes | Same as the folder name. Never change it after clients use the room. |
| `version` | yes | `major.minor.patch`. Bump it on every change. |
| `title` | yes | Shown to trainers and trainees (3–80 characters). |
| `description` | no | One or two sentences for the trainer's room list. |
| `clients` | yes | Organisation ids that may use the room, e.g. `["acme"]`. `["*"]` = every client (**demo rooms only**). |
| `scene` | yes | `environment`, `spawn`, `objects` (below). |
| `steps` | yes | The procedure, **in order** (1–50 steps). |
| `scoring` | no | Defaults: start 100, penalty 10, pass mark 80, no time limit, guided. |

### `scene.environment` (all optional)
| Field | Default | Meaning |
| --- | --- | --- |
| `size` | `[10, 3.2, 8]` | Width, height, depth (2–100 m each). |
| `floor`, `walls` | grey | Colours as `#rrggbb`. |
| `light` | `1.0` | Brightness 0.2–3. |

### `scene.objects` (1–200)
| Field | Required | Meaning |
| --- | --- | --- |
| `id` | yes | Lower-case, digits, `_` (e.g. `main_isolator`). Steps point to this id. |
| `label` | yes | The name trainees see on hover, in the glasses list and in voice. **Use the name a worker would say**, e.g. "Main isolator switch". Labels of selectable objects must be unique. |
| `shape` | yes | `box`, `cylinder`, `sphere`, `panel` (a flat sign with text) or `model` (a 3D file). |
| `position` | yes | Centre `[x, y, z]`. |
| `size` | no | `[w, h, d]`, default 0.3 m each. A cylinder uses `[diameter, height, diameter]`. |
| `rotation_y` | no | Turn around the vertical axis, in degrees. |
| `color` | no | `#rrggbb`. |
| `text` | panel only | Text printed on the panel (a work order, a sign). Up to 400 characters, `\n` for a new line. |
| `model` | model only | A `.glb`/`.gltf` file **inside the room folder**, e.g. `"models/pump.glb"`. |
| `interactive` | no | `true` (default) = the trainee can select it. Set `false` for scenery (machine bodies, tables) so they are not offered in lists and can't cost points. |

### `steps`
| Field | Required | Meaning |
| --- | --- | --- |
| `id` | yes | Unique, e.g. `close_valve`. |
| `label` | yes | Short name for the scorecard: "Close valve V-1". |
| `target` | yes | The object id the trainee must select for this step. Must be `interactive`. |
| `instruction` | yes | Shown when the step starts (guided mode only). Say **what to achieve, not which object**: "Isolate the pump", not "Click the red valve". |
| `hint` | no | Shown when the trainee asks for one. It costs no points but is counted on the scorecard. |
| `on_wrong` | yes | Feedback after a wrong choice. Explain **why it is wrong / dangerous**: "The pump is still connected to the line. Close V-1 first." |
| `on_right` | no | Feedback after the right choice. Useful at the last step ("Safe to start the repair."). |

### `scoring`
| Field | Default | Meaning |
| --- | --- | --- |
| `start` | 100 | Points at the start. |
| `penalty` | 10 | Points lost per wrong choice. |
| `pass_mark` | 80 | Score needed to pass. It can't be higher than `start`. |
| `time_limit_s` | none | Seconds (30 – 14 400). The server ends the attempt when time is up. |
| `mode` | `guided` | `guided` shows each step's instruction. `exam` shows only "Step 3 of 8": the trainee must know the procedure. |

---

## 3D models (optional)

Simple shapes are enough for most procedures. To show the client's real equipment:

- Use **glTF binary (`.glb`)**. In Blender: *File → Export → glTF 2.0*, format *glTF Binary*. Many CAD tools
  export it too.
- Put the files inside the room folder, e.g. `rooms/acme-valve-isolation/models/pump.glb`. Only these file types are
  served: `.glb .gltf .bin .png .jpg .jpeg .webp .ktx2`. Room files are served only to keys of the room's clients,
  so client equipment stays private.
- The model is **scaled to fit inside `size`** and centred on `position`, so the units of the export don't matter.
- Keep each file **under ~5 MB** (simplify meshes, 1024 px textures). Headsets and glasses are on Wi-Fi.
- Make the part the trainee must select its **own object** (e.g. a separate `valve` cylinder on top of the pump
  model), so you control its label and size.

---

## Writing a good procedure: checklist

- [ ] The steps follow the client's real procedure. Have the client's safety person **review the step list**
      before you build it.
- [ ] Every step has a clear goal. The instruction never names the answer.
- [ ] Every `on_wrong` explains the risk, not just "wrong".
- [ ] Wrong answers are tempting: include objects a careless worker would reach for first (start button, guard).
- [ ] All selectable objects are visible from the spawn, or a few steps away.
- [ ] Labels are words a worker would say aloud (voice on the glasses picks by exact name).
- [ ] `clients` lists only that client. `["*"]` is only for our demo rooms.
- [ ] Pass mark and time limit were agreed with the client.
- [ ] Played once on desktop, in a headset and on the glasses page.

The scorecard records **simulation readiness for supervisor review**. It is not a competence certificate.
