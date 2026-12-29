"""The color sets of the covers. The keys of the first five are also those of the older covers and page books."""

from __future__ import annotations

from dataclasses import dataclass

from kdp_autopilot.makers.covers.board import light, mix, readable


@dataclass(frozen=True)
class ColorSet:
    key: str
    label: str
    ground: str  # the cover itself
    title: str  # big words on the ground
    paper: str  # labels and cards
    ink: str  # words on paper
    accent: str  # badges and small lines on the ground
    accent2: str
    art: tuple[str, ...]  # what the pictures are colored with
    far: str = ""  # the furthest hills (the second accent when empty)

    @property
    def line(self) -> str:
        """Outlines of the pictures: a very dark shade of the cover's own color."""
        return mix(self.ground, "#0c0c14", 0.55) if light(self.ground) < 0.35 else self.ink


SETS: dict[str, ColorSet] = {s.key: s for s in (
    ColorSet("bright", "Bright", "#1d2b64", "#ffffff", "#fff9ec", "#1d2b64", "#ffc93c", "#ff6b5e",
             ("#ff6b5e", "#ffc93c", "#2ec4b6", "#4f83ff", "#ff9fb8", "#9270ea", "#fff1cf")),
    ColorSet("pastel", "Pastel", "#fbe4e1", "#5b3a63", "#fffaf6", "#5b3a63", "#e07f95", "#7fb8a4",
             ("#f7b9c4", "#fbd9a5", "#fff0b5", "#bde3c8", "#b7d9f5", "#cfc0f0", "#fffaf2"), "#f0a9ba"),
    ColorSet("ocean", "Ocean", "#0c3b5c", "#ffffff", "#f3faf8", "#0c3b5c", "#ffd166", "#35c4b5",
             ("#1180a8", "#35c4b5", "#a5e6df", "#ffd166", "#f6f2df", "#17618a", "#ff9168")),
    ColorSet("sunset", "Sunset", "#741d3c", "#fff2df", "#fff6ea", "#741d3c", "#ffb930", "#ff7f57",
             ("#ff7f57", "#ffb930", "#ffe2a8", "#db3d5d", "#96355f", "#ffd3c6", "#fff3e2")),
    ColorSet("forest", "Forest", "#1d4938", "#fdf6e3", "#fbf8ec", "#1d4938", "#f2c14e", "#e4785f",
             ("#33855f", "#93c78a", "#dfeec4", "#f2c14e", "#e4785f", "#1f6a4c", "#fdf6e3"), "#a9cf8f"),
    ColorSet("plum", "Plum and pink", "#432561", "#ffffff", "#fdf6fb", "#432561", "#ffd27d", "#f3a5c6",
             ("#9560bd", "#f3a5c6", "#ffd27d", "#6a47a5", "#cdb8ef", "#57b8c2", "#fff0f6")),
    ColorSet("midnight", "Midnight and gold", "#161a24", "#f5e3b5", "#f8f3e6", "#161a24", "#dba63f", "#93a3ba",
             ("#dba63f", "#f5e3b5", "#a87f35", "#43506a", "#ece7da", "#7787a3", "#2b3447")),
)}
SHARED = ("bright", "pastel", "ocean", "sunset", "forest")  # page books print their pages in these too


def get_set(key: str) -> ColorSet:
    try:
        return SETS[key]
    except KeyError:
        raise ValueError(f"Unknown color set '{key}'") from None


def custom(ground: str, title: str, accent: str) -> ColorSet:
    """A color set from the three colors chosen in Cover Studio."""
    dark = light(ground) < 0.35
    title = readable(ground, title, least=3.0)
    paper = "#fffaf0" if dark else "#ffffff"
    ink = readable(paper, ground if dark else title, "#22222c")
    second = mix(accent, "#ffffff", 0.45) if dark else mix(accent, "#000000", 0.25)
    art = (accent, second, mix(ground, "#ffffff", 0.30 if dark else 0.6), mix(accent, ground, 0.45),
           mix(accent, "#ffffff", 0.75), mix(ground, "#ffffff" if dark else "#000000", 0.14), paper)
    return ColorSet("custom", "Your colors", ground, title, paper, ink, accent, second, art)
