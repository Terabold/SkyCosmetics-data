# SkyCosmetics data

Skins, styles and animation timings that [SkyCosmetics](https://github.com/Terabold/SkyCosmetics) players get
without a mod update. The mod downloads one file, [`v1/supplement.json`](v1/supplement.json), every few hours (it
can be turned off in its Studio settings). Nothing about the player is sent: it is a plain download of a public file.

## Where the data comes from

Every hour a workflow rebuilds the file from public sources only:

- **The NEU repo.** It stays the main catalog the mod reads. Anything it already has is left out here.
- **Hypixel's item list** (`/v2/resources/skyblock/items`): skin items with their name, rarity and texture, often
  before they reach NEU.
- **Hypixel's auction house** (`/v2/skyblock/auctions`): skin items, skinned pets and styles of swappable helmet
  skins, with the texture Hypixel itself gave each item.
- **`curated/`**: skins and timings measured in game and reviewed by hand.

## Safety rules

- Only Mojang skin textures (`textures.minecraft.net`) are ever published; the mod rejects anything else.
- An auction texture is published only where it cannot be a single frame of an animation. Animation frames and
  timings come from NEU or from reviewed in-game recordings.
- NEU entries always win over this file, and a timing a player measured in their own game wins over a published one.

## Format

`v1/supplement.json` uses the mod's own file formats: `skins` and `animated` like `captured.json`, `timings` like
`timings.json`. The version in the path changes only if the format does.

Thanks to the NEU repo maintainers (MIT license); this repository credits and complements their work.
