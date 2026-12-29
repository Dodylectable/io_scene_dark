# io_scene_dark
A Blender 4.X+ plugin to import models, creatures, animations and levels from the Dark Engine games developed by Looking Glass Studios *(Including Nightdive Studios' remasters)*.

The [wiki](https://github.com/Dodylectable/io_scene_dark/wiki) has everything you need to know about importing from each game and what isn't covered yet.

# Supported Games
| Game                           | Version                                  |
| ------------------------------ | ---------------------------------------- |
| Thief: The Dark Project / Gold | Originals, Including the Remaster        |
| Thief II: The Metal Age        | Original                                 |
| System Shock 2                 | Original, Including the Remaster         |

# File Support
*010 Editor Binary Templates for the file formats can be found [here](https://github.com/Dodylectable/Research/tree/main/010%20Editor/Looking%20Glass%20Studios%20Dark%20Engine%20(PC)) on my personal repository*
| Asset Type                | File Type          | Import Support              | Export Support |
| ------------------------- | ---------------    | --------------------------- | -------------- |
| Static Model              | .bin (`obj`)       | Yes                         | No             |
| Creature                  | .bin (`mesh`)      | Yes                         | No             |
| Creature Skeleton         | .cal               | Yes, with the creature      | No             |
| Creature Motion           | .mi / .mc          | Yes                         | No             |
| Level / Mission           | .mis / .cow        | Yes                         | No             |
| Object Database (Gamesys) | .gam               | Yes, with the level         | No             |
| Texture                   | .gif / .pcx / .dds | Yes, with models and levels | No             |

# Features
- **Global**: Batch importing, and progress printed in the System Console. *(In case you're curious or troubleshooting)*
- **Global**: Textures and models are read straight from the games' .crf and .kpf archives, no need to extract everything first.
- **Models / Levels**: An import option to use the game's original normals or to recalculate them. *(Looks smoother)*
- **Models / Levels**: The ability to assign random colors to materials or not. *(To help with distinguishing submeshes)*
- **Models**: Remastered creatures come in with both meshes, in an **Original** and a **Remastered** collection, with their skeletons and mouth shapes.
- **Animations**: Creature motions from every game can be put on creatures, in a level too.
- **Levels**: World geometry, objects, loot, doors, lights and creatures with their own rigs, sorted into collections. Creatures carry their keys, purses and quivers.
- **Levels**: **Game Lighting** shows levels the way the games light them, with their lightmaps and skies. Turn it off to light them yourself.
- **Levels**: Flames, smoke, steam and other particle effects as moving Geometry Nodes, with color pickers for each kind.
- **Levels**: Water, lava, screens and other animated textures that move with the timeline.
- **Levels**: The set dressing that Thief: The Dark Project Remastered adds to its missions.

# Installation Instructions
1. Grab the latest release from the Releases page.
2. In Blender, go to Edit > Preferences > Add-ons > Install from Disk and select the downloaded .zip file, then tick the plugin.
3. The importers are in File > Import > **Looking Glass Studios' Dark Engine**.

# Importing A Level
1. Go to File > Import > **Looking Glass Studios' Dark Engine** > **Level / Mission (.mis)** and pick a mission. *(Thief II and System Shock 2 are the easiest, their missions sit loose in the game's folder)*
2. If the mission isn't in the game's folder then set **Game Folder** at the bottom of the import options.
3. Switch the viewport to **Rendered** view and play the timeline for the flames, water and screens.

# Usage Notes
- The .CRF and .KPF archives are renamed .ZIP files. Take the model, motion or mission you want out of them with any archive program.
- For files outside of the game's folder set **Game Folder** in the import options. *(The plugin finds textures, skeletons and object data through it)*
- To put a motion on a creature; Select its armature first.
- Large levels take a few seconds and look best in **Rendered** view.
- If playback is slow; Untick the level's `_Effects` collection in the Outliner.
- Collections that come in hidden stay out of renders too until you turn on their camera icon.

# Credits
- Looking Glass Studios, Irrational Games, Nightdive Studios and everyone who worked on these amazing games and their remasters.
