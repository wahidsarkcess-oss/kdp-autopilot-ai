"""Built-in word lists for word search puzzles: common English words in everyday themes.

The lists were written for this app. They hold ordinary dictionary words only (no names of people, brands,
characters or places that belong to someone), so a puzzle book made from them is the owner's own.
"""

from __future__ import annotations

import re

THEMES: dict[str, tuple[str, str]] = {
    "animals": ("Animals", "LION TIGER ZEBRA GIRAFFE MONKEY ELEPHANT RABBIT DONKEY CAMEL BADGER BEAVER OTTER FOX WOLF "
                "BEAR MOOSE HORSE SHEEP GOAT PANDA KOALA LEMUR RACCOON SQUIRREL HEDGEHOG CHEETAH LEOPARD HIPPO "
                "RHINO BUFFALO GORILLA KANGAROO MOUSE TURTLE LIZARD"),
    "birds": ("Birds", "EAGLE ROBIN SPARROW PARROT OWL PIGEON FALCON HAWK HERON SWAN GOOSE DUCK PELICAN PUFFIN "
              "PENGUIN OSTRICH FLAMINGO CROW RAVEN MAGPIE FINCH WREN CARDINAL BLUEJAY STORK CRANE TOUCAN "
              "KINGFISHER WOODPECKER SWALLOW CANARY GULL QUAIL TURKEY"),
    "ocean": ("Ocean life", "WHALE DOLPHIN SHARK OCTOPUS SQUID CRAB LOBSTER SHRIMP OYSTER CLAM STARFISH SEAHORSE "
              "JELLYFISH CORAL SEAL WALRUS TUNA SALMON EEL STINGRAY ANCHOVY SARDINE MANATEE URCHIN SPONGE KELP "
              "PLANKTON SNAIL MUSSEL OTTER REEF TIDE WAVE SHELL"),
    "fruit": ("Fruit", "APPLE BANANA ORANGE MANGO PAPAYA GRAPE LEMON LIME CHERRY PEACH PEAR PLUM APRICOT MELON "
              "KIWI GUAVA PINEAPPLE COCONUT STRAWBERRY RASPBERRY BLUEBERRY FIG DATE POMEGRANATE TANGERINE "
              "AVOCADO LYCHEE QUINCE CURRANT NECTARINE GRAPEFRUIT PASSIONFRUIT"),
    "vegetables": ("Vegetables", "CARROT POTATO TOMATO ONION GARLIC PEPPER CABBAGE LETTUCE SPINACH BROCCOLI "
                   "CELERY CUCUMBER PUMPKIN SQUASH RADISH TURNIP BEET CORN PEAS BEANS OKRA YAM CASSAVA EGGPLANT "
                   "ZUCCHINI KALE LEEK PARSNIP ARTICHOKE ASPARAGUS GINGER SHALLOT"),
    "kitchen": ("In the kitchen", "SPOON FORK KNIFE PLATE BOWL CUP KETTLE OVEN STOVE PAN POT LADLE WHISK GRATER "
                "BLENDER TOASTER FRIDGE APRON NAPKIN TEAPOT MUG SIEVE TONGS SPATULA ROLLER PEELER JAR LID TRAY "
                "TIMER SCALE COLANDER CHOPPING"),
    "garden": ("In the garden", "FLOWER ROSE TULIP DAISY LILY ORCHID SUNFLOWER LAVENDER SEED SOIL WATER SPADE "
               "RAKE HOSE SHED FENCE HEDGE LAWN MOWER WEEDS BEE BUTTERFLY LADYBUG WORM NEST BENCH POND PATH "
               "COMPOST BLOOM PETAL STEM ROOT LEAF"),
    "weather": ("Weather", "SUNNY CLOUDY RAIN STORM THUNDER LIGHTNING SNOW HAIL SLEET FOG MIST BREEZE WIND GALE "
                "TORNADO HURRICANE DRIZZLE SHOWER FROST ICE RAINBOW DEW HUMID DRY HEAT COLD WARM COOL FORECAST "
                "CLIMATE SEASON SUNSHINE MONSOON DROUGHT"),
    "space": ("Space", "PLANET STAR MOON SUN COMET METEOR ASTEROID GALAXY ORBIT ROCKET SATELLITE ASTRONAUT "
              "TELESCOPE NEBULA COSMOS GRAVITY ECLIPSE CRATER MARS VENUS SATURN JUPITER MERCURY NEPTUNE URANUS "
              "EARTH SPACESHIP UNIVERSE LAUNCH ORBITER LUNAR SOLAR STARDUST"),
    "sports": ("Sports", "SOCCER TENNIS HOCKEY CRICKET RUGBY GOLF BOXING ROWING SKIING SURFING CYCLING RUNNING "
               "SWIMMING DIVING KARATE JUDO ARCHERY FENCING NETBALL BASEBALL VOLLEYBALL BADMINTON SKATING "
               "SAILING WRESTLING HANDBALL POLO BOWLING TRACK RELAY MARATHON SPRINT"),
    "music": ("Music", "PIANO GUITAR VIOLIN DRUM FLUTE TRUMPET HARP CELLO BANJO ORGAN CLARINET TUBA SAXOPHONE "
              "TRIANGLE CHORUS MELODY RHYTHM TEMPO HARMONY NOTE CHORD SONG LYRIC SINGER BAND CONCERT STAGE "
              "BEAT BASS TUNE OPERA CHOIR SOLO DUET"),
    "travel": ("Travel", "PASSPORT TICKET LUGGAGE SUITCASE AIRPORT TRAIN BUS FERRY CRUISE HOTEL MAP COMPASS "
               "JOURNEY HOLIDAY BEACH MOUNTAIN CAMERA POSTCARD SOUVENIR GUIDE TOURIST BACKPACK TENT CAMPING "
               "ROAD BRIDGE ISLAND HARBOR VISA ARRIVAL DEPARTURE ROUTE"),
    "jobs": ("Jobs", "NURSE DOCTOR TEACHER FARMER BAKER CHEF PILOT DRIVER PAINTER PLUMBER CARPENTER LAWYER "
             "DENTIST ENGINEER SCIENTIST WRITER ARTIST TAILOR BARBER FIREFIGHTER POLICE SOLDIER SAILOR JUDGE "
             "ACTOR SINGER DANCER BUILDER MECHANIC CASHIER LIBRARIAN PHARMACIST"),
    "health": ("Health and body", "HEART LUNGS BRAIN LIVER KIDNEY STOMACH MUSCLE BONE SKIN BLOOD NERVE SPINE "
               "SKULL ELBOW KNEE ANKLE WRIST SHOULDER FINGER THUMB PULSE BREATH SLEEP WATER EXERCISE VITAMIN "
               "PROTEIN FIBER WELLNESS HEALTHY STRETCH WALKING BALANCE"),
    "school": ("School days", "PENCIL ERASER RULER BOOK NOTEBOOK PAPER CRAYON MARKER DESK CHAIR BOARD CHALK "
               "LESSON CLASS TEACHER PUPIL HOMEWORK EXAM QUIZ RECESS LIBRARY SCIENCE HISTORY MATH ART MUSIC "
               "READING SPELLING SCISSORS GLUE BACKPACK UNIFORM LUNCH"),
    "colors": ("Colors", "RED BLUE GREEN YELLOW ORANGE PURPLE PINK BROWN BLACK WHITE GRAY SILVER GOLD VIOLET "
               "INDIGO MAROON NAVY TEAL TURQUOISE CORAL CREAM BEIGE IVORY LILAC MAGENTA CRIMSON SCARLET OLIVE "
               "LIME AMBER BRONZE COPPER PEACH MINT"),
    "home": ("Around the house", "SOFA CHAIR TABLE LAMP CARPET CURTAIN WINDOW DOOR STAIRS ROOF CHIMNEY GARAGE "
             "BEDROOM KITCHEN BATHROOM PILLOW BLANKET MIRROR CLOCK SHELF CUPBOARD DRAWER BASKET BROOM MOP "
             "BUCKET CANDLE VASE CUSHION RADIO HALLWAY ATTIC CELLAR"),
    "nature": ("Nature", "FOREST RIVER LAKE STREAM VALLEY HILL CLIFF CANYON DESERT JUNGLE MEADOW PRAIRIE SWAMP "
               "MARSH CAVE VOLCANO GLACIER WATERFALL OCEAN ISLAND BEACH DUNE PEBBLE BOULDER TREE MOSS FERN VINE "
               "BRANCH TRAIL SUNSET SUNRISE HORIZON"),
}
THEME_KEYS = tuple(THEMES)
CUSTOM = "custom"  # the owner's own words
OWN_LIST = "own:"  # one of the owner's own named lists, for example "own:Famous rivers"
NAME_RE = re.compile(r"^[^\W_][^:\n|]{1,39}$")
WORD_RE = re.compile(r"^[A-Z]{3,14}$")


def words_of(theme: str) -> tuple[str, ...]:
    return tuple(THEMES[theme][1].split())


def named(row: str) -> tuple[str, tuple[str, ...]] | None:
    """(name, words) of a named list kept as "Name: WORD WORD"; None for a single own word."""
    name, colon, words = row.partition(":")
    return (name, tuple(words.split())) if colon else None


def own_words(theme: str, custom: tuple[str, ...]) -> tuple[str, ...]:
    """The words a word search takes: the loose own words, or those of one named list."""
    if theme == CUSTOM:
        return tuple(w for w in custom if ":" not in w)
    return next((n[1] for row in custom if (n := named(row)) and n[0] == theme[len(OWN_LIST):]), ())


def read_named(text: str) -> tuple[list[str], list[str]]:
    """("Name: WORD WORD" rows, words left out) from lines such as "Famous rivers: Nile, Volta, Amazon".

    Claude's usual marks around a line (list signs, numbers, bold) are taken off. A line without a name goes with the
    list above it, so a long list may run over several lines.
    """
    rows: list[tuple[str, list[str]]] = []
    dropped: list[str] = []
    for raw in text.splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", raw.replace("**", "").replace("`", "")).strip()
        name, colon, rest = line.partition(":")
        if colon:
            name = " ".join(name.split()).strip("#* ")
            if not NAME_RE.match(name):
                dropped.append(name or line)
                continue
            rows.append((name, []))
        else:
            rest = line
        if not rest.strip() or not rows:
            continue
        # Between commas a word may hold a space ("Cape Coast"); without commas every gap parts two words.
        items = re.split(r"[,;]", rest) if re.search(r"[,;]", rest) else rest.split()
        kept, bad = clean_words([re.sub(r"[.]$", "", i.strip()) for i in items if i.strip()])
        rows[-1][1].extend(w for w in kept if w not in rows[-1][1])
        dropped.extend(bad)
    merged: dict[str, list[str]] = {}
    for name, words in rows:
        merged.setdefault(name, []).extend(w for w in words if w not in merged.get(name, []))
    return [f"{name}: {' '.join(words)}" for name, words in merged.items()], dropped


def theme_label(theme: str) -> str:
    if theme.startswith(OWN_LIST):
        return theme[len(OWN_LIST):]
    return "Your own words" if theme == CUSTOM else THEMES[theme][0]


def clean_words(text: str | list[str] | tuple[str, ...]) -> tuple[list[str], list[str]]:
    """(words kept, words left out) from the owner's own list: letters only, 3 to 14 letters, upper case."""
    raw = text if isinstance(text, (list, tuple)) else re.split(r"[\s,;]+", text or "")
    kept: list[str] = []
    dropped: list[str] = []
    for item in raw:
        word = re.sub(r"[\s'\-]", "", str(item)).upper()
        if not word:
            continue
        if WORD_RE.match(word):
            if word not in kept:
                kept.append(word)
        else:
            dropped.append(str(item).strip())
    return kept, dropped
