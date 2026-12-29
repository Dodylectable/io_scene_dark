# ==========================================================================================
#   REMASTER DECORATIONS (sq_scripts\\content\\decorations\\<mission>.decoproject)
#       The Thief remaster adds its own set dressing (ivy, cobwebs, pipes, frames, statues, etc.)
#       to every mission when it loads, from a script table beside the mission. Nothing in the
#       .mis mentions these objects.
#
#   .decoproject: a table written as script source: missions -> <mission> -> groups -> <group> -> objects, each object a
#       {name, position vector, facing vector (bank, pitch, heading in degrees), scale vector}.
#   The names are archetypes: the mission's gamesys has some, dbmods\\ND-decorations.dml creates the rest:
#       CreateArch "<parent>" "<name>" { +ObjProp "ModelName" = "<model>" }
# ==========================================================================================

import re

MISSION_START = re.compile(r'\["missions"\]\s*=\s*\{')
ENTRY = re.compile(r'\["(\w+)"\]\s*=\s*(?:"([^"]*)"|vector\(([^)]*)\))')
OBJECT_BLOCK = re.compile(r'\{([^{}]*)\}')
CREATE_ARCHETYPE = re.compile(r'CreateArch\s+"([^"]*)"\s+"([^"]*)"(?:\s*\{([^{}]*)\})?', re.IGNORECASE)
MODEL_NAME = re.compile(r'ObjProp\s+"ModelName"\s*=?\s*"([^"]*)"', re.IGNORECASE)

class Decoration:
    """One placed decoration."""
    def __init__(self, name: str, position: tuple, facing: tuple, scale: tuple):
        self.name = name
        self.position = position
        self.facing = facing
        """Bank, pitch, heading in degrees."""
        self.scale = scale

def parse_vector(text: str) -> tuple | None:
    try: values = tuple(float(part) for part in text.split(","))
    except ValueError: return None
    return values if len(values) == 3 else None

def parse_decorations(data: bytes) -> list[Decoration]:
    """Every object of a .decoproject. An object is an innermost block with a name and a position."""
    text = data.decode("latin-1")
    start = MISSION_START.search(text)
    if start is None: return []
    out = []
    for block in OBJECT_BLOCK.finditer(text, start.end()):
        entries = {key: string or vector for key, string, vector in ENTRY.findall(block.group(1))}
        position = parse_vector(entries.get("position", ""))
        if position is None or not entries.get("name"): continue
        out.append(Decoration(entries["name"], position, parse_vector(entries.get("facing", "")) or (0.0, 0.0, 0.0),
                              parse_vector(entries.get("scale", "")) or (1.0, 1.0, 1.0)))
    return out

def parse_archetype_models(data: bytes) -> dict[str, str]:
    """Lower-case archetype name -> model of the archetypes a .dml creates (the parent's model when it names none)."""
    models: dict[str, str] = {}
    for parent, name, body in CREATE_ARCHETYPE.findall(data.decode("latin-1")):
        model = MODEL_NAME.search(body or "")
        models[name.lower()] = model.group(1) if model else models.get(parent.lower(), "")
    return models
