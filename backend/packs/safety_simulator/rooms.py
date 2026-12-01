"""
rooms.py - VR training rooms, built by our team for each client.

One folder per room:   backend/packs/safety_simulator/rooms/<room-id>/room.json   (+ optional 3D models)

A room is DATA, not code: a 3D scene (objects with positions, sizes, labels) plus the ORDERED steps a trainee must
do on those objects, plus the scoring rules. The trainer only picks a room and assigns it; the server scores
every action against the room's steps. One room player draws it on a VR headset (WebXR) and a desktop browser;
Meta Ray-Ban Display glasses (no 3D) show the same steps as a list.

Units: metres. Axes: x = right, y = up, z = towards the trainee (the trainee starts at `scene.spawn` and looks at
-z). The room floor is centred on (0, 0, 0) and is `scene.environment.size` = [width, height, depth] big.

load_rooms() refuses an invalid room with a clear message (file + field), so a typo is caught by the tests and
at start-up instead of showing a broken room to a trainee.
"""
import hashlib
import json
import re
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

ROOMS_DIR = Path(__file__).resolve().parent / "rooms"
ID = r"^[a-z0-9][a-z0-9-]{1,47}$"            # room ids: lower-case, digits, dashes (also the folder name)
OBJECT_ID = r"^[a-z0-9][a-z0-9_]{0,39}$"
TENANT = r"^[a-z0-9][a-z0-9_.-]{0,62}$|^\*$"  # "*" = every client (demo rooms only)
COLOR = r"^#[0-9a-fA-F]{6}$"
MODEL_EXT = (".glb", ".gltf")
MAX_STEPS = 50
MAX_OBJECTS = 200


class RoomError(ValueError):
    """An invalid room definition. The message names the file and the problem."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


Vec3 = tuple[float, float, float]


class Environment(Strict):
    size: Vec3 = (10.0, 3.2, 8.0)                     # width, height, depth of the room
    floor: str = Field("#3b4148", pattern=COLOR)
    walls: str = Field("#e6e8eb", pattern=COLOR)
    light: float = Field(1.0, ge=0.2, le=3.0)          # overall brightness

    @field_validator("size")
    @classmethod
    def _size(cls, v):
        if not all(2.0 <= x <= 100.0 for x in v):
            raise ValueError("each room dimension must be between 2 and 100 metres")
        return v


class Spawn(Strict):
    position: Vec3 = (0.0, 1.6, 2.5)                   # eye height ~1.6 m
    look_at: Vec3 = (0.0, 1.2, 0.0)


class SceneObject(Strict):
    id: str = Field(pattern=OBJECT_ID)
    label: str = Field(min_length=1, max_length=60)    # shown on hover / in the glasses list
    shape: Literal["box", "cylinder", "sphere", "panel", "model"]
    position: Vec3                                      # centre of the object
    size: Vec3 = (0.3, 0.3, 0.3)                        # box/panel: w,h,d; cylinder: diameter,height,diameter
    rotation_y: float = Field(0.0, ge=-360, le=360)     # degrees around the vertical axis
    color: str = Field("#9aa4ae", pattern=COLOR)
    text: Optional[str] = Field(None, max_length=400)   # panel: text printed on it (a sign, a work order)
    model: Optional[str] = Field(None, max_length=120)  # shape=model: file inside the room folder
    interactive: bool = True                            # can the trainee select it? (walls of a machine: no)

    @field_validator("size")
    @classmethod
    def _positive(cls, v):
        if not all(0.01 <= x <= 50 for x in v):
            raise ValueError("each size must be between 0.01 and 50 metres")
        return v

    @model_validator(mode="after")
    def _shape_fields(self):
        if self.shape == "model" and not self.model:
            raise ValueError("shape 'model' needs a 'model' file")
        if self.shape != "model" and self.model:
            raise ValueError("'model' is only used with shape 'model'")
        if self.text and self.shape != "panel":
            raise ValueError("'text' is only used with shape 'panel'")
        return self


class Scene(Strict):
    environment: Environment = Environment()
    spawn: Spawn = Spawn()
    objects: list[SceneObject] = Field(min_length=1, max_length=MAX_OBJECTS)


class Step(Strict):
    id: str = Field(pattern=OBJECT_ID)
    label: str = Field(min_length=1, max_length=80)            # "Press the emergency stop"
    target: str = Field(pattern=OBJECT_ID)                     # object the trainee must select
    instruction: str = Field(min_length=1, max_length=400)     # shown when the step starts
    hint: str = Field("", max_length=300)                      # on request (costs nothing, is logged)
    on_wrong: str = Field(min_length=1, max_length=300)        # feedback after a wrong selection
    on_right: str = Field("", max_length=300)                  # optional feedback after the right one


class Scoring(Strict):
    start: int = Field(100, ge=1, le=1000)
    penalty: int = Field(10, ge=0, le=1000)            # points lost per wrong selection
    pass_mark: int = Field(80, ge=0, le=1000)          # score needed to pass
    time_limit_s: Optional[int] = Field(None, ge=30, le=4 * 3600)   # None = no limit
    # guided: the trainee sees each step's instruction. exam: only "Step 3 of 8" - they must know the procedure.
    mode: Literal["guided", "exam"] = "guided"

    @model_validator(mode="after")
    def _marks(self):
        if self.pass_mark > self.start:
            raise ValueError("pass_mark cannot be higher than start")
        return self


class Room(Strict):
    id: str = Field(pattern=ID)
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")   # bump on every change; assignments keep their copy
    title: str = Field(min_length=3, max_length=80)
    description: str = Field("", max_length=600)
    clients: list[str] = Field(min_length=1)           # tenant ids that may use this room, or ["*"]
    scene: Scene
    steps: list[Step] = Field(min_length=1, max_length=MAX_STEPS)
    scoring: Scoring = Scoring()

    @field_validator("clients")
    @classmethod
    def _clients(cls, v):
        bad = [c for c in v if not re.match(TENANT, c)]
        if bad:
            raise ValueError(f"invalid client id(s): {bad}")
        if "*" in v and len(v) > 1:
            raise ValueError('use either ["*"] or a list of client ids, not both')
        return v

    @model_validator(mode="after")
    def _consistent(self):
        objects = {o.id: o for o in self.scene.objects}
        if len(objects) != len(self.scene.objects):
            raise ValueError("object ids must be unique")
        labels = [o.label.lower() for o in self.scene.objects if o.interactive]
        if len(set(labels)) != len(labels):            # the glasses list and voice choose objects by name
            raise ValueError("labels of interactive objects must be unique")
        if len({s.id for s in self.steps}) != len(self.steps):
            raise ValueError("step ids must be unique")
        for s in self.steps:
            o = objects.get(s.target)
            if o is None:
                raise ValueError(f"step '{s.id}' targets unknown object '{s.target}'")
            if not o.interactive:
                raise ValueError(f"step '{s.id}' targets '{s.target}', which is not interactive")
        w, h, d = self.scene.environment.size
        for o in self.scene.objects:                   # catches a typo like x: 30 instead of 3.0
            x, y, z = o.position
            if abs(x) > w / 2 or abs(z) > d / 2 or not 0 <= y <= h:
                raise ValueError(f"object '{o.id}' at {list(o.position)} is outside the {w} x {h} x {d} m room")
        return self

    @property
    def revision(self) -> str:
        """Content fingerprint: changes with any edit, even when someone forgets to bump `version`."""
        return hashlib.sha256(json.dumps(self.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()[:12]

    def open_to(self, tenant_id: str) -> bool:
        return self.clients == ["*"] or tenant_id in self.clients

    def public(self) -> dict:
        """What a trainee's device needs to draw and play the room. Steps keep their order and wording, so the
        room can show 'Step 2 of 5: <label>'; scoring is done on the server."""
        data = self.model_dump(mode="json")
        data.pop("clients")
        data["revision"] = self.revision
        return data

    def summary(self) -> dict:
        return {"id": self.id, "version": self.version, "revision": self.revision, "title": self.title,
                "description": self.description, "steps": len(self.steps), "pass_mark": self.scoring.pass_mark,
                "time_limit_s": self.scoring.time_limit_s}


def _error(path: Path, exc: Exception) -> RoomError:
    if isinstance(exc, ValidationError):
        lines = []
        for e in exc.errors():
            where = ".".join(str(p) for p in e["loc"]) or "room"
            lines.append(f"  {where}: {e['msg']}")
        return RoomError(f"{path}: invalid room\n" + "\n".join(lines))
    return RoomError(f"{path}: {exc}")


def load_room(folder: Path) -> Room:
    path = folder / "room.json"
    try:
        room = Room.model_validate(json.loads(path.read_text("utf-8")))
    except (OSError, json.JSONDecodeError, ValidationError) as exc:
        raise _error(path, exc) from exc
    if room.id != folder.name:
        raise RoomError(f"{path}: id '{room.id}' must match its folder name '{folder.name}'")
    for o in room.scene.objects:                       # model files must exist INSIDE the room folder
        if o.model:
            f = (folder / o.model).resolve()
            if folder.resolve() not in f.parents or f.suffix.lower() not in MODEL_EXT or not f.is_file():
                raise RoomError(f"{path}: object '{o.id}': model '{o.model}' must be a .glb/.gltf file in {folder}")
    return room


def load_rooms(root: Path = ROOMS_DIR) -> dict[str, Room]:
    """Every room under `root`, by id. Raises RoomError on the first invalid one."""
    rooms = {}
    if not root.exists():
        return rooms
    for folder in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))):
        room = load_room(folder)
        rooms[room.id] = room
    return rooms


def catalog(rooms: dict[str, Room], tenant_id: str) -> list[dict]:
    """Rooms one client may use, for the trainer's room picker."""
    return [r.summary() for r in sorted(rooms.values(), key=lambda r: r.title) if r.open_to(tenant_id)]


def _check(argv: list[str]) -> int:
    """Check rooms before a restart:  python backend/packs/safety_simulator/rooms.py [room folder ...]
    With no folder: every room (what the server will load). A folder may be a draft (e.g. rooms/_template)."""
    try:
        if argv:
            rooms = {}
            for a in argv:
                r = load_room(Path(a).resolve())
                rooms[r.id] = r
        else:
            rooms = load_rooms()
    except RoomError as exc:
        print(f"FAILED\n{exc}")
        return 1
    for r in rooms.values():
        who = "all clients (demo)" if r.clients == ["*"] else ", ".join(r.clients)
        limit = f"{r.scoring.time_limit_s // 60} min" if r.scoring.time_limit_s else "no time limit"
        print(f"OK  {r.id}  v{r.version}  rev {r.revision}  {len(r.steps)} steps  {r.scoring.mode}  {limit}  -> {who}")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(_check(sys.argv[1:]))
