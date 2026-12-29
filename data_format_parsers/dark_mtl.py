# ==========================================================================================
#   MATERIAL SCRIPTS (*.mtl, *.inc)
#       Text files beside a texture (same folder, same name) that NewDark and the remaster read
#       to draw it: render passes, each naming a texture, a blend and options. Thief: The Dark
#       Project Remastered ships one per replaced texture; the family ones only hold an include
#       of a shared script under fam/_ND/<family>/ that names the replacement DDS.
#
#       // comment, # comment      (whole lines)
#       include <path>                 relative to the folder of the file holding the line
#       terrain_scale <w> <h>          texel size world texture coordinates are measured in
#       ani_rate <ms>, ani_mode WRAP | REVERSE | PINGPONG, ani_frames <count>
#                                      how the script's own texture plays its frames (<name>_1, <name>_2, etc.); the texture's
#                                      archetype wins over the first two unless force_ani_settings is there. ani_frames 1 stops it
#       render_material_only 1         the passes replace the texture; without it they're drawn on top of it (highlights)
#       render_pass
#       {
#          texture <path>              from the resource root, no extension; $TEXTURE = the texture
#                                      the script belongs to
#          texture *_ <count> <path>   a sequence: <path>, <path>_1, etc., at most count (0: all). * counts a number at the end up
#          texture { <path> <path> }   a sequence by name
#          ani_rate <ms>, ani_mode     how the pass plays its sequence; these don't come from the script's own
#          blend <src> <dst>
#          shaded 0 | 1
#                                      default SRC_ALPHA INV_SRC_ALPHA; SRC_ALPHA ONE adds the pass to what is below
#          alpha <a>, rgb <r> <g> <b>  multiply the texture
#          uv_mod SCALE <u> <v>        2 = repeats twice as often
#          uv_mod SCROLL <u> <v>       repeats per second
#          uv_source ENVIRONMENT, mipmap_bias ...
#       }
#   Passes add up in file order. The reflective template: gloss map (<name>_s, unshaded), times an environment map, times the
#   lit texture, plus the lit texture, plus a rim highlight; so the texture itself is the main color and the rest is a sheen.
#   shaded 0 draws a pass at full brightness, without the lightmap or the object's light.
# ==========================================================================================

def read_numbers(words: list[str], default: tuple) -> tuple:
    """The numbers of an option, or the default when it holds something else ("alpha func WAVE ...", etc.)."""
    try: numbers = tuple(float(word) for word in words)
    except ValueError: return default
    return numbers if len(numbers) == len(default) else default

class MaterialPass:
    def __init__(self):
        self.texture = ""
        self.blend = ""
        self.uv_source = ""
        self.shaded = True
        self.alpha = 1.0
        self.color: tuple[float, float, float] = (1.0, 1.0, 1.0)
        self.scale: tuple[float, float] = (1.0, 1.0)
        """How much more often the texture repeats."""
        self.scroll: tuple[float, float] = (0.0, 0.0)
        """Repeats per second."""
        self.sequence: list[str] = []
        """The textures of a sequence that names them all."""
        self.numbering = ""
        """"*" or "*_" for a sequence of numbered textures."""
        self.frame_count = 0
        """The most frames a numbered sequence plays, 0 for all."""
        self.frame_time = 0.0
        """Seconds per frame, 0 when not given."""
        self.modes: set[str] = set()

    def read_texture(self, words: list[str]) -> None:
        names = [word.strip('"') for word in words if word not in ("{", "}")]
        if not names: return
        if names[0] in ("*", "*_") and len(names) > 2:
            self.numbering, self.frame_count, self.texture = names[0], int(read_numbers(names[1:2], (0.0,))[0]), names[2]
        else:
            self.texture = names[0]
            if len(names) > 1 and words[0] == "{": self.sequence = names

    def frame_name(self, number: int) -> str:
        """The texture of a numbered sequence's frame."""
        if number == 0: return self.texture
        stem = self.texture.rstrip("0123456789")
        digits = self.texture[len(stem):]
        if self.numbering == "*" and digits: return f"{stem}{int(digits) + number:0{len(digits)}d}"
        separator = "_" if self.numbering == "*_" and not self.texture.endswith("_") else ""
        return f"{self.texture}{separator}{number}"

    def additive(self) -> bool:
        """Whether the pass brightens what is below it instead of covering it. A pass without a blend covers."""
        return self.blend.upper().split()[1:2] == ["ONE"]

class MaterialScript:
    """One .mtl / .inc file: its includes, terrain scale and render passes, in file order."""
    def __init__(self, text: str):
        self.includes: list[str] = []
        self.terrain_scale: tuple[int, int] | None = None
        self.passes: list[MaterialPass] = []
        self.replaces_texture = False
        self.frame_time = 0.0
        """Seconds per frame, 0 when not given."""
        self.frame_count = 0
        """0: as many as there are files."""
        self.modes: set[str] = set()
        self.forces_animation = False
        current = None
        for raw_line in text.splitlines():
            line = raw_line.split("//")[0].strip()
            if not line or line.startswith("#"): continue
            if line == "{": continue
            if line == "}":
                current = None
                continue
            words = line.split()
            keyword = words[0].lower()
            if keyword == "render_pass":
                current = MaterialPass()
                self.passes.append(current)
            elif current is not None:
                option = words[1].upper() if len(words) > 1 else ""
                if keyword == "texture": current.read_texture(words[1:])
                elif keyword == "blend": current.blend = " ".join(words[1:])
                elif keyword == "uv_source" and len(words) > 1: current.uv_source = words[1]
                elif keyword == "shaded" and len(words) > 1: current.shaded = words[1] != "0"
                elif keyword == "alpha": current.alpha = read_numbers(words[1:2], (current.alpha,))[0]
                elif keyword == "rgb": current.color = read_numbers(words[1:4], current.color)
                elif keyword == "uv_mod" and option == "SCALE": current.scale = read_numbers(words[2:4], current.scale)
                elif keyword == "uv_mod" and option == "SCROLL": current.scroll = read_numbers(words[2:4], current.scroll)
                elif keyword == "ani_rate": current.frame_time = read_numbers(words[1:2], (0.0,))[0] / 1000.0
                elif keyword == "ani_mode": current.modes = {word.upper() for word in words[1:]}
            elif keyword == "render_material_only": self.replaces_texture = len(words) < 2 or words[1] != "0"
            elif keyword == "ani_rate": self.frame_time = read_numbers(words[1:2], (0.0,))[0] / 1000.0
            elif keyword == "ani_mode": self.modes = {word.upper() for word in words[1:]}
            elif keyword == "ani_frames": self.frame_count = int(read_numbers(words[1:2], (0.0,))[0])
            elif keyword == "force_ani_settings": self.forces_animation = len(words) < 2 or words[1] != "0"
            elif keyword == "include" and len(words) > 1: self.includes.append(words[1])
            elif keyword == "terrain_scale" and len(words) > 2:
                try: self.terrain_scale = (int(float(words[1])), int(float(words[2])))
                except ValueError: pass

    def diffuse_pass(self) -> MaterialPass | None:
        """The pass that carries the texture's color: the one drawing $TEXTURE when there is one (its script belongs to that
        texture), else the first shaded pass with a texture of its own, else the first such pass at all. The reflective
        materials (windows, glass, metal) draw their gloss map first, unshaded, and the texture over it."""
        own = [p for p in self.passes if p.texture and p.uv_source.upper() != "ENVIRONMENT"]
        for wanted in (lambda p: p.texture.upper() == "$TEXTURE", lambda p: p.shaded, lambda p: True):
            found = next((p for p in own if wanted(p)), None)
            if found: return found
        return None
