"""Built-in watch lists for the trademark and character screens.

These are short starting lists of well-known brands and franchise characters
that often cause KDP rejections or infringement claims. They are NOT complete
and a name that is absent is not cleared. The owner adds their own terms on the
Originality Guard page; competitor titles and authors from Market Scanner are
screened too. Matching is whole-word and case-sensitive to avoid flagging
ordinary words.
"""

from __future__ import annotations

BUILTIN_TRADEMARKS: tuple[str, ...] = (
    "Amazon", "Kindle", "Audible", "iPhone", "iPad", "Google", "YouTube", "Netflix", "TikTok",
    "Instagram", "Facebook", "Microsoft", "Disney", "Pixar", "Marvel", "DC Comics", "LEGO", "Lego",
    "Barbie", "Hot Wheels", "Nintendo", "Pokémon", "Pokemon", "Minecraft", "Fortnite", "Roblox", "Star Wars",
    "Harry Potter", "Hogwarts", "Peppa Pig", "Paw Patrol", "PAW Patrol", "Sesame Street", "Coca-Cola", "Nike",
    "Adidas", "Monopoly", "Scrabble", "Rubik's Cube", "Jeopardy", "Wordle", "Weight Watchers",
    "Instant Pot", "Crock-Pot", "Velcro", "Post-it", "Band-Aid", "Jell-O", "Photoshop", "Canva", "ChatGPT",
)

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
