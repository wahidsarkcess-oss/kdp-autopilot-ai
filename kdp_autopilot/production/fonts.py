"""Fonts for the print files.

KDP needs every font in a PDF to be embedded. Only TrueType files are used, and
ReportLab embeds them (as subsets) in every PDF it writes, so the standard PDF
fonts that are never embedded (Times, Helvetica, Courier) are not used at all.

Bitstream Vera Sans ships inside the ReportLab package, so it is always
available on Windows, macOS and Linux. Its licence allows embedding. DejaVu
Serif and Liberation Serif (both free, embeddable) are offered when they are
installed on the computer. Lora and Fira Sans come with the app (SIL Open Font
License, in ``assets/fonts``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class FontFamily:
    key: str
    label: str
    regular: Path
    bold: Path
    italic: Path
    bold_italic: Path
    display: Path | None = None  # the lettering of titles and big headings; the bold style when there is none

    @property
    def files(self) -> tuple[Path, Path, Path, Path]:
        return self.regular, self.bold, self.italic, self.bold_italic

    def rl_name(self, style: str = "regular") -> str:
        """Name the font is registered under in ReportLab."""
        if style == "display":
            return f"KDP-{self.key}-Display" if self.display else self.rl_name("bold")
        return {"regular": f"KDP-{self.key}", "bold": f"KDP-{self.key}-Bold", "italic": f"KDP-{self.key}-Italic",
                "bold_italic": f"KDP-{self.key}-BoldItalic"}[style]

    def path(self, style: str) -> Path:
        """The font file of a style."""
        return {"bold": self.bold, "italic": self.italic, "bold_italic": self.bold_italic,
                "display": self.display or self.bold}.get(style, self.regular)

    @property
    def docx_name(self) -> str:
        return {"vera": "Bitstream Vera Sans", "dejavu_serif": "DejaVu Serif",
                "liberation_serif": "Liberation Serif", "lora": "Lora", "fira": "Fira Sans"}.get(self.key, self.label)


FONT_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"
LORA = FontFamily("lora", "Lora", FONT_DIR / "Lora-Regular.ttf", FONT_DIR / "Lora-Bold.ttf",
                  FONT_DIR / "Lora-Italic.ttf", FONT_DIR / "Lora-BoldItalic.ttf",
                  FONT_DIR / "DMSerifDisplay-Regular.ttf")
# Fira Sans also has the letters of Twi, Ewe and other African languages that Bitstream Vera lacks.
FIRA = FontFamily("fira", "Fira Sans", FONT_DIR / "FiraSans-Regular.ttf", FONT_DIR / "FiraSans-Bold.ttf",
                  FONT_DIR / "FiraSans-Italic.ttf", FONT_DIR / "FiraSans-BoldItalic.ttf")
# The same with a lettering for titles that matches the covers: calm, strong or playful.
FIRA_SERIF = replace(FIRA, key="fira_serif", display=FONT_DIR / "DMSerifDisplay-Regular.ttf")
FIRA_SLAB = replace(FIRA, key="fira_slab", display=FONT_DIR / "AlfaSlabOne-Regular.ttf")
FIRA_ROUND = replace(FIRA, key="fira_round", display=FONT_DIR / "LilitaOne-Regular.ttf")
# For the cover of a picture book: every bold line is set in the playful letters.
PLAYFUL = replace(FIRA, key="playful", label="Playful titles (Lilita One) with Fira Sans", bold=FONT_DIR / "LilitaOne-Regular.ttf")
STYLES = ("bold", "italic", "display")  # what a drawing can ask for besides the regular style


def _reportlab_font_dir() -> Path:
    import reportlab

    return Path(reportlab.__file__).resolve().parent / "fonts"


def _system_dirs() -> list[Path]:
    dirs = [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".fonts",
            Path.home() / ".local/share/fonts", Path("/Library/Fonts"), Path.home() / "Library/Fonts"]
    windir = os.environ.get("WINDIR")
    if windir:
        dirs.append(Path(windir) / "Fonts")
    return [d for d in dirs if d.is_dir()]


def _find(name: str) -> Path | None:
    for base in _system_dirs():
        for path in base.rglob(name):
            if path.is_file():
                return path
    return None


@lru_cache(maxsize=1)
def available_families() -> tuple[FontFamily, ...]:
    rl = _reportlab_font_dir()
    families = [FontFamily("vera", "Bitstream Vera Sans (always available)", rl / "Vera.ttf", rl / "VeraBd.ttf",
                           rl / "VeraIt.ttf", rl / "VeraBI.ttf")]
    for key, label, names in (
        ("dejavu_serif", "DejaVu Serif", ("DejaVuSerif.ttf", "DejaVuSerif-Bold.ttf", "DejaVuSerif-Italic.ttf",
                                          "DejaVuSerif-BoldItalic.ttf")),
        ("liberation_serif", "Liberation Serif", ("LiberationSerif-Regular.ttf", "LiberationSerif-Bold.ttf",
                                                  "LiberationSerif-Italic.ttf", "LiberationSerif-BoldItalic.ttf")),
    ):
        paths = [_find(n) for n in names]
        if all(paths):
            families.append(FontFamily(key, label, *paths))  # type: ignore[arg-type]
    families += [LORA, FIRA, PLAYFUL]
    return tuple(f for f in families if all(p.is_file() for p in f.files))


def get_family(key: str) -> FontFamily:
    for family in available_families():
        if family.key == key:
            return family
    raise ValueError(f"The font '{key}' is not installed on this computer")


def register_reportlab(family: FontFamily) -> None:
    """Register the four styles with ReportLab (safe to call more than once)."""
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    registered = set(pdfmetrics.getRegisteredFontNames())
    for style, path in zip(("regular", "bold", "italic", "bold_italic"), family.files, strict=True):
        name = family.rl_name(style)
        if name not in registered:
            pdfmetrics.registerFont(TTFont(name, str(path)))
    if family.display and family.rl_name("display") not in registered:
        pdfmetrics.registerFont(TTFont(family.rl_name("display"), str(family.display)))
    base = family.rl_name()
    addMapping(base, 0, 0, family.rl_name("regular"))
    addMapping(base, 1, 0, family.rl_name("bold"))
    addMapping(base, 0, 1, family.rl_name("italic"))
    addMapping(base, 1, 1, family.rl_name("bold_italic"))
