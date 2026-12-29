# ==========================================================================================
#   DARK ENGINE COMMON
#       What is specific to Looking Glass' Dark Engine and its games: units, light colors,
#       the creature joint names, the packed normal the model formats share and the
#       resource locator that finds a file in loose folders and in the games' archives.
#
#       Pure Python on purpose: the parsers import from here and run outside Blender.
# ==========================================================================================

import os, zipfile

# ------------------------------------------------------------------------------------------
# UNITS
# ------------------------------------------------------------------------------------------

FEET_TO_METERS = 0.3048
"""Dark units are treated as feet: a human model stands about 6 units tall and the burrick about 6.6. This is an assumption drawn
from the shipped models, not something the game states."""

# ------------------------------------------------------------------------------------------
# LIGHT COLOR
# ------------------------------------------------------------------------------------------

def light_hue_to_rgb(hue: float, saturation: float) -> tuple[float, float, float]:
    """A light's hue and saturation as the Thief engine turns them into a color: the hue (0 to 1) runs red, green, blue
    and back to red, and the saturation blends that color with white (0 is white)."""
    hue = (hue % 1.0) * 3.0
    if hue < 1.0: r, g, b = 1.0 - hue, hue, 0.0
    elif hue < 2.0: r, g, b = 0.0, 2.0 - hue, hue - 1.0
    else: r, g, b = hue - 2.0, 0.0, 3.0 - hue
    white = 1.0 - saturation
    return (r * saturation + white, g * saturation + white, b * saturation + white)

# ------------------------------------------------------------------------------------------
# CREATURE JOINTS
# ------------------------------------------------------------------------------------------

HUMANOID_JOINT_NAMES = ("LToe", "RToe", "LAnkle", "RAnkle", "LKnee", "RKnee", "LHip", "RHip", "Butt", "Neck", "LShoulder", "RShoulder",
                        "LElbow", "RElbow", "LWrist", "RWrist", "LFinger", "RFinger", "Abdomen", "Head", "Tail")
"""Joint ids of the humanoid creature layout (two torsos, five limbs in the CAL). The ids follow the limb chains of every humanoid
CAL (hip -> knee -> ankle -> toe, shoulder -> elbow -> wrist -> finger); id 20 is the burrick's tail. Other creature layouts (spiders,
fish, the robots) number their joints differently, so they get plain `Joint_<id>` names."""

def joint_name(joint_id: int, humanoid: bool) -> str:
    """The bone name of a creature joint."""
    if humanoid and joint_id < len(HUMANOID_JOINT_NAMES): return HUMANOID_JOINT_NAMES[joint_id]
    return f"Joint_{joint_id}"

# ------------------------------------------------------------------------------------------
# PACKED NORMALS
# ------------------------------------------------------------------------------------------

def unpack_normal(packed: int) -> tuple[float, float, float]:
    """Object lights and mesh vertices pack a unit normal in one u32: X in the top 10 bits, Y in the next 10, Z in the next 10
    (bits 31 -> 22, 21 -> 12, 11 -> 2), each a signed fraction of 1 << 14 once shifted into the top of a short."""
    x = (((packed >> 16) & 0xFFC0) ^ 0x8000) - 0x8000
    y = (((packed >> 6) & 0xFFC0) ^ 0x8000) - 0x8000
    z = (((packed << 4) & 0xFFC0) ^ 0x8000) - 0x8000
    return (x / 16384.0, y / 16384.0, z / 16384.0)

# ------------------------------------------------------------------------------------------
# RESOURCE LOCATOR
# ------------------------------------------------------------------------------------------
# The games keep their resources in ZIP archives renamed to .crf (Thief Gold, Thief II, System Shock 2: RES\obj.crf holds what
# would be the obj\ folder) or .kpf (the remasters), plus loose folders that override them. The Thief remaster's KPFs hold full
# paths from their root; System Shock 2's keeps the original game under data/ and data/res/.
# A remaster's own assets are a mod over the original data: "extracted" or mods\thiefee.kpf for Thief, "(MODS) sshock2ee" (.kpf or
# extracted) for System Shock 2. The other mods beside them (fixed missions, community patches) only count for a mission
# that names a gamesys they hold (use_gamesys), so an original mission keeps the original data.

ROOT_MARKERS = ("obj", "mesh", "fam", "res", "extracted", "thief.kpf", "sshock2.kpf", "dark.gam", "shock2.gam", "shock.cfg")
"""A folder holding one of these is taken as a game (or extracted assets) root."""

BASE_ARCHIVES = ("thief.kpf", "sshock2.kpf")
"""The remasters' archives of original data; the folder holding one is the install."""

REMASTER_PACK_ENDING = "ee"
"""The remasters' own asset packs end in it: thiefee, sshock2ee."""

CAMPAIGN_PACKS = ("scp",)
"""Mods in the install folder that bring their own missions and gamesys."""

TEXTURE_EXTENSIONS = (".dds", ".png", ".tga", ".gif", ".pcx")
"""Texture lookup order: the remaster's DDS first, then the originals' GIF / PCX."""

class ResourceLocator:
    """Finds game files by their path relative to the game root ("obj/burrick.bin", "fam/core/floor.pcx"), case-insensitively,
    in loose folders first and then in the archives."""

    def __init__(self, start_path: str, extra_roots: list[str] | None = None, fallback_roots: list[str] | None = None):
        """extra_roots are searched before the game root found above start_path (a fan mission's own folder),
        fallback_roots after it (the game folder the user picked for a file that lives outside the install)."""
        self.roots: list[str] = []
        """Folders searched for loose files, highest priority first."""

        self.archives: list[tuple[zipfile.ZipFile, str, dict[str, str]]] = []
        """(archive, path prefix inside the game root, lower-case name -> real name)."""

        self.installs: list[str] = []
        """The folders add_root has gone through."""

        self.optional_archives: list[str] = []
        """Mod archives left out until a mission names their gamesys (use_gamesys)."""

        self.loose_cache: dict[str, dict[str, str]] = {}
        """Folder -> lower-case entry name -> real name, filled on first use."""

        for root in (extra_roots or []):
            if root and os.path.isdir(root): self.add_root(root)
        root = self.find_root(start_path)
        if root:
            # An extracted pack inside an install (extracted\, (MODS) sshock2ee\): its files first, then the whole install's.
            install = self.find_install(root)
            if install and os.path.normcase(install) != os.path.normcase(root): self.roots.append(os.path.normpath(root))
            self.add_root(install or root)
        for root in (fallback_roots or []):
            if root and os.path.isdir(root): self.add_root(self.find_install(root) or root)

    @staticmethod
    def find_root(path: str) -> str | None:
        """Walk up from a file to the first folder that looks like a game or extracted-assets root."""
        folder = os.path.dirname(os.path.abspath(path)) if os.path.isfile(path) else os.path.abspath(path)
        while True:
            try: entries = {name.lower() for name in os.listdir(folder)}
            except OSError: entries = set()
            if any(marker in entries for marker in ROOT_MARKERS) and os.path.basename(folder).lower() not in ("obj", "mesh", "fam", "motions"):
                return folder
            parent = os.path.dirname(folder)
            if parent == folder: return None
            folder = parent

    @staticmethod
    def find_install(folder: str) -> str | None:
        """The remaster install a folder is in: itself or one of the three folders above it, whichever holds the original data's KPF."""
        folder = os.path.normpath(os.path.abspath(folder))
        for _ in range(4):
            if any(os.path.isfile(os.path.join(folder, name)) for name in BASE_ARCHIVES): return folder
            parent = os.path.dirname(folder)
            if parent == folder: return None
            folder = parent
        return None

    def add_root(self, root: str) -> None:
        """Add a root folder: the remaster's extracted assets first, the folder itself, then its archives (the remaster's pack, the other
        KPFs, the original data, then the CRFs in the root and in the patch, RES, Data and Data/res folders)."""
        root = os.path.normpath(os.path.abspath(root))
        if root in self.installs: return
        self.installs.append(root)
        try: names = sorted(os.listdir(root))
        except OSError: return
        packs = [name for name in names if name.lower() == "extracted" or
                 (name.lower().endswith(REMASTER_PACK_ENDING) and os.path.isfile(os.path.join(root, name, "modinfo.json")))]
        for folder in [os.path.join(root, name) for name in packs] + [root]:
            if os.path.isdir(folder) and folder not in self.roots: self.roots.append(folder)
        for sub in ("data", "data/res"):
            folder = self.find_folder(root, sub)
            if folder and folder not in self.roots: self.roots.append(folder)

        archives = [os.path.join(root, name) for name in names if name.lower().endswith(".kpf")]
        mods = os.path.join(root, "mods")
        if os.path.isdir(mods): archives += [os.path.join(mods, name) for name in sorted(os.listdir(mods)) if name.lower().endswith(".kpf")]
        def order(path):
            name = os.path.basename(path).lower()
            if name in BASE_ARCHIVES: return 2
            return 0 if name[:-4].endswith(REMASTER_PACK_ENDING) else 1
        for path in sorted(archives, key=order):
            stem = os.path.basename(path).lower()[:-4]
            in_mods = os.path.dirname(path) == mods
            if stem in CAMPAIGN_PACKS or (in_mods and not stem.endswith(REMASTER_PACK_ENDING)): self.optional_archives.append(path)
            else: self.add_archive(path, "")
        # Patches first: System Shock 2's patch_ext.crf and patch/*.crf override its Data/res/*.crf.
        for name in names:
            if name.lower().endswith(".crf"): self.add_archive(os.path.join(root, name), os.path.splitext(name)[0].lower() + "/")
        for sub in ("patch", "res", "data", "data/res"):
            folder = self.find_folder(root, sub)
            if folder:
                for name in sorted(os.listdir(folder)):
                    if name.lower().endswith(".crf"): self.add_archive(os.path.join(folder, name), os.path.splitext(name)[0].lower() + "/")

    def use_gamesys(self, name: str) -> None:
        """Bring in the mod that holds a mission's gamesys (the fixed Thief missions, the System Shock 2 community patch), right
        after the remaster's own assets."""
        for path in list(self.optional_archives):
            try:
                with zipfile.ZipFile(path) as archive: found = name.lower() in {entry.lower() for entry in archive.namelist()}
            except (OSError, zipfile.BadZipFile): continue
            if not found: continue
            self.optional_archives.remove(path)
            self.add_archive(path, "")
            entry = self.archives.pop()
            place = next((i for i, (archive, _, _) in enumerate(self.archives)
                          if not os.path.basename(archive.filename).lower()[:-4].endswith(REMASTER_PACK_ENDING)), len(self.archives))
            self.archives.insert(place, entry)

    def find_folder(self, root: str, relative: str) -> str | None:
        """A sub-folder of root by case-insensitive path."""
        folder = root
        for part in relative.split("/"):
            real = self.loose_entries(folder).get(part)
            if real is None: return None
            folder = os.path.join(folder, real)
        return folder if os.path.isdir(folder) else None

    def add_archive(self, path: str, prefix: str) -> None:
        """Index a KPF / CRF archive. A CRF's names are relative to the folder it stands for (obj.crf -> "obj/"); a KPF's are full."""
        try: archive = zipfile.ZipFile(path)
        except (OSError, zipfile.BadZipFile): return
        index = {name.lower().replace("\\", "/"): name for name in archive.namelist()}
        # The extension patches (patch_ext.crf) hold full paths like a KPF.
        if prefix and not any(key.startswith(prefix) for key in index) and any("/" in key for key in index) and prefix.startswith("patch"): prefix = ""
        # System Shock 2's remaster keeps the original game under data/ and data/res/.
        for folder in ("data/res/", "data/"):
            for key, name in list(index.items()):
                if key.startswith(folder): index.setdefault(key[len(folder):], name)
        self.archives.append((archive, prefix, index))

    def loose_entries(self, folder: str) -> dict[str, str]:
        """A folder's entries by lower-case name."""
        entries = self.loose_cache.get(folder)
        if entries is None:
            try: entries = {name.lower(): name for name in os.listdir(folder)}
            except OSError: entries = {}
            self.loose_cache[folder] = entries
        return entries

    def find_loose(self, relative: str) -> str | None:
        """The disk path of a loose file, matching each path part case-insensitively."""
        parts = [part for part in relative.lower().replace("\\", "/").split("/") if part]
        for root in self.roots:
            folder = root
            for part in parts:
                real = self.loose_entries(folder).get(part)
                if real is None: break
                folder = os.path.join(folder, real)
            else:
                if os.path.isfile(folder): return folder
        return None

    def read(self, relative: str) -> bytes | None:
        """A file's bytes, or None when no root or archive has it."""
        loose = self.find_loose(relative)
        if loose:
            with open(loose, "rb") as handle: return handle.read()
        key = relative.lower().replace("\\", "/")
        for archive, prefix, index in self.archives:
            if prefix:
                if not key.startswith(prefix): continue
                name = index.get(key[len(prefix):])
            else: name = index.get(key)
            if name is not None: return archive.read(name)
        return None

    def close(self) -> None:
        """Release the archive handles."""
        for archive, _, _ in self.archives: archive.close()
        self.archives.clear()
