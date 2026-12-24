"""Built-in watch lists for the trademark and character screens.

These are short starting lists of well-known brands and franchise characters
that often cause KDP rejections or infringement claims. They are NOT complete
and a name that is absent is not cleared. The owner adds their own terms on the
Originality Guard page; competitor titles and authors from Market Scanner are
screened too. Matching is whole-word and case-sensitive to avoid flagging
ordinary words.
"""

from __future__ import annotations

import re

from kdp_autopilot.quality.text import normalize

BUILTIN_TRADEMARKS: tuple[str, ...] = (
    "Amazon", "Kindle", "Audible", "iPhone", "iPad", "Google", "YouTube", "Netflix", "TikTok",
    "Instagram", "Facebook", "Microsoft", "Disney", "Pixar", "Marvel", "DC Comics", "LEGO", "Lego",
    "Barbie", "Hot Wheels", "Nintendo", "Pokémon", "Pokemon", "Minecraft", "Fortnite", "Roblox", "Star Wars",
    "Harry Potter", "Hogwarts", "Peppa Pig", "Paw Patrol", "PAW Patrol", "Sesame Street", "Coca-Cola", "Nike",
    "Adidas", "Monopoly", "Scrabble", "Rubik's Cube", "Jeopardy", "Wordle", "Weight Watchers",
    "Instant Pot", "Crock-Pot", "Velcro", "Post-it", "Band-Aid", "Jell-O", "Photoshop", "Canva", "ChatGPT",
)

# Sayings and series names that sound like ordinary words but may be registered trademarks for books or games
# (some have been fought over in court). A title may still be allowed to use them, so this is a warning that sends
# the owner to the official database, never a block. A short starting list: a phrase that is absent is not cleared.
CHECK_FIRST_PHRASES: tuple[str, ...] = (
    "Murphy's Law", "Murphy's Laws", "Would You Rather", "This or That", "Two Truths and a Lie", "Truth or Dare",
    "Never Have I Ever", "Mad Libs", "I Spy", "Where's Waldo", "Who Would Win", "Choose Your Own Adventure",
    "Chicken Soup for the", "For Dummies", "Idiot's Guide", "Believe It or Not", "World Records", "Uncle John's",
    "Life's Little Instruction Book", "Don't Sweat the Small Stuff", "The 7 Habits", "Highly Effective Teens",
    "Rich Dad", "Big Life Journal", "Diary of a Wimpy", "Wreck This Journal", "Elf on the Shelf",
    "Trivial Pursuit", "Brain Quest", "National Geographic", "Super Bowl", "Olympics", "Olympic",
)
USPTO_SEARCH_URL = "https://tmsearch.uspto.gov"

BUILTIN_CHARACTERS: tuple[str, ...] = (
    "Mickey Mouse", "Minnie Mouse", "Donald Duck", "Spider-Man", "Spiderman", "Batman", "Superman",
    "Wonder Woman", "Iron Man", "Captain America", "Harry Potter", "Hermione Granger", "Pikachu", "Super Mario",
    "Sonic the Hedgehog", "Peppa Pig", "Bluey", "Elmo", "Cookie Monster", "SpongeBob", "Shrek", "Paddington",
    "Thomas the Tank Engine", "Gruffalo", "Very Hungry Caterpillar", "Cat in the Hat", "Grinch",
    "Dora the Explorer", "Scooby-Doo", "Hello Kitty", "Buzz Lightyear", "Darth Vader", "Yoda", "Frodo",
    "Gandalf", "Hobbit", "Minions", "Garfield", "Snoopy", "Charlie Brown", "Lightning McQueen",
)

# Words that, in a children's book, need the owner's attention (audience suitability).
ADULT_THEMES: tuple[str, ...] = (
    "alcohol", "beer", "wine", "vodka", "whiskey", "drunk", "cigarette", "cigarettes", "smoking", "vape",
    "drugs", "cocaine", "heroin", "marijuana", "gun", "guns", "rifle", "pistol", "kill", "killed", "killing",
    "murder", "blood", "bloody", "gore", "sex", "sexy", "naked", "nude", "suicide", "gamble", "gambling",
    "casino", "hell", "damn", "crap", "stupid", "idiot", "shut up",
)


def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    words = [re.escape(w).replace("'", "'?") for w in normalize(phrase).split()]
    return re.compile(r"(?<!\w)" + r"[\s-]+".join(words) + r"(?!\w)")


_CHECK_FIRST = tuple((phrase, _phrase_pattern(phrase)) for phrase in CHECK_FIRST_PHRASES)


def check_first(*texts: str | None) -> list[str]:
    """The phrases of ``CHECK_FIRST_PHRASES`` that a title or subtitle uses (upper or lower case)."""
    text = " \n ".join(normalize(t) for t in texts if t)
    return [phrase for phrase, pattern in _CHECK_FIRST if pattern.search(text)]


def check_first_note(*texts: str | None) -> str | None:
    """What to tell the owner when a title uses such a phrase, or None."""
    found = check_first(*texts)
    if not found:
        return None
    phrases = " and ".join(f"'{p}'" for p in found[:3])
    return (f"The title uses {phrases}, which may be a registered trademark. Before you publish, search it in the "
            f"official US trademark database ({USPTO_SEARCH_URL}, free) and see whether it is registered for books. If "
            "it is, change the title: Amazon can take a book down for it. The app can't check this for you")
