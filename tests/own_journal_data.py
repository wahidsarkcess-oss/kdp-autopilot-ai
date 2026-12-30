"""Answers of the kind Claude gives to the prompt of ``makers.designed.own``, for three niches far apart."""

from __future__ import annotations

import json

ANGLERS = ("weekend anglers", "bass fishing", "log")
PUPPY = ("first-time puppy owners", "raising a puppy", "guided")
MAKERS = ("people who sell handmade crafts", "a small craft business", "planner")

FISHING = {
    "title": "Lake and Line",
    "subtitle": "A bass fishing log book for weekend anglers, with room for every trip",
    "welcome": ["You remember the big one. The water temperature, the lure and the hour are gone by Monday.",
                "This log keeps them. Each trip gets one page: where you launched, what the sky did, what they took and what "
                "they ignored. Once a week, a few questions help you see the pattern.",
                "There are no dates, so a month without fishing leaves no empty pages behind."],
    "about_title": "Me and the water",
    "about": ["Who first took me fishing", "The water I know best", "The fish I still talk about",
              "What I want to figure out this season"],
    "questions": [
        "Where on the lake did I get the first bite this week?", "Which lure did I trust, and did it earn it?",
        "What was the water doing when the fish switched on?", "What did I change after an hour without a bite?",
        "Which spot do I want to try again at another hour?", "How did the wind move the fish, or move me?",
        "What did I see on the sonar that turned out to be nothing?", "Which cast am I most pleased with?",
        "What did the one that got away teach me?", "How deep were they, and how did I find out?",
        "What color was the water, and what color worked in it?", "Who was in the boat, and what did we laugh about?",
        "When did I slow down my retrieve, and what happened?", "Which knot let me down, or held when it mattered?",
        "What was hatching, jumping or swimming near the bank?", "Did I fish my plan or chase my luck?",
        "What did I leave at home that I needed?", "What did I carry all day and never use?",
        "Which piece of cover held fish, and why there?", "What did another angler tell me that was worth hearing?",
        "How did the first cold morning change where they sat?", "What did I notice at sunrise that I miss at noon?",
        "Where did I get snagged, and was it worth it?", "Which bank would I fish if I had one hour?",
        "What do I want to practice in the yard before next time?", "When did I stay too long in one place?",
        "What did the fish have in its mouth or belly?", "How did I handle and release my best fish?",
        "Which day this week would have been better than the one I picked?", "What sound or smell of the lake do I want to keep?",
        "What did I learn from a map before I launched?", "Which lure needs new hooks or a better home in the box?",
        "What pattern am I starting to see on this page and the last?", "What would I tell a friend fishing here for the first time?",
        "When was I glad that I got up so early?", "What is the next piece of water I want to learn?"],
    "review": ["The trip of the month", "What the fish wanted", "What cost me fish", "Where I go next"],
    "lines": ["one more cast", "the lake is a good teacher", "early is worth it", "fish the bank you walked past",
              "slow down and feel it", "a quiet day still counts", "check the knot", "watch the birds, they know",
              "wind is not the enemy", "leave some for tomorrow"],
    "log_page": {"title": "On the water", "one": "trip log", "many": "trip logs", "boxes": ["Water", "With"],
                 "choice": "Sky", "options": ["Clear", "Cloudy", "Rain", "Windy"],
                 "prompts": ["Where I fished and what I found there", "What they took, and how I worked it",
                             "Water, depth and wind", "What did not work", "What to try first next time"],
                 "rating": ["The bite was", "dead", "wild"]},
    "table": {"title": "Catch record", "columns": ["Date", "Length", "Weight", "Lure", "Spot"]},
    "hook": "A log book for weekend anglers who want to remember what worked.",
    "what": "Write down the water, the weather and the lure while they are fresh, one page for each trip. Weekly questions "
            "help you see where the bass were and why.",
    "back": "The lure, the depth, the wind and the hour. Write them down before the drive home takes them.",
    "keywords": ["bass fishing log book", "fishing journal for men", "fishing trip log", "gift for bass anglers",
                 "angler logbook with prompts", "lake fishing notebook", "fishing log for adults"],
    "categories": ["Sports & Outdoors > Hunting & Fishing > Fishing", "Self-Help > Journal Writing"]}

RAISING = {
    "title": "Muddy Paws, Good Dog",
    "subtitle": "A guided journal for first-time puppy owners",
    "welcome": ["A puppy grows up while you are looking for the other slipper.",
                "Each week there are new questions about the two of you: what your puppy learned, what you learned, and what got "
                "chewed. A short page a day keeps the small moments.",
                "Skip a day whenever you need to. Your puppy certainly will not mind."],
    "about_title": "The day you came home",
    "about": ["Your name, and the names we didn't pick", "The first thing you did in our house",
              "What I was most nervous about", "What I hope we are like in a year"],
    "questions": [
        "What did my puppy work out alone this week?", "Which word is starting to mean something to us both?",
        "What got chewed, and what was I doing at the time?", "Where does my puppy choose to sleep, and why there?",
        "When did we both lose our patience?", "Which new sound, person or place did we meet calmly?",
        "What makes that tail go fastest right now?", "What did I repeat too many times?",
        "Who has been kind to us on a walk?", "How do I know when my puppy has had enough?",
        "What does my puppy do when a visitor arrives?", "Which part of the day is hardest, and what would soften it?",
        "What do we do well together that we could not do last month?", "What did I laugh about later but not at the time?",
        "Which toy won this week?", "What did I promise myself about the sofa, and how is that going?",
        "When did my puppy look to me for help?", "What do I want to teach next, just for fun?",
        "How was our longest walk, and who got tired first?", "What do I do now without thinking that I had to learn?",
        "Which smell stops everything?", "What did my puppy teach me about mornings?",
        "Who else in the house is my puppy training?", "When was it very quiet, and should I have worried?",
        "What has my puppy grown out of already?", "Which habit of mine confuses my puppy?",
        "What do I want to ask at our next vet visit?", "Where did we go for the first time?",
        "What does a good evening look like for the two of us?", "Which photo of this week tells the truth?",
        "When did I trust my puppy with something new?", "What did we practice in the rain?",
        "Which other dog would my puppy invite for tea?", "What am I doing better than the week you came home?",
        "What do I want to remember about those ears?", "What will I miss when this stage is over?"],
    "review": ["What we learned", "What we ruined", "The best walk", "What we practice next"],
    "lines": ["every good dog was once this one", "sit, stay, breathe", "short walks count", "tired paws, happy house",
              "one treat at a time", "today's mess is next year's story", "you are doing fine, both of you",
              "practice, then play", "wag more, worry less", "small steps, big paws"],
    "log_page": {"title": "Our training note", "one": "training note", "many": "training notes",
                 "boxes": ["Age in weeks", "Place"], "choice": "Mood", "options": ["Sleepy", "Curious", "Wild"],
                 "prompts": ["What we practiced", "What clicked", "What was too much", "Who or what we met",
                             "What we try next time"],
                 "rating": ["Listening today", "not at all", "all ears"]},
    "table": {"title": "Puppy's firsts", "columns": ["Date", "What", "Where", "Notes"]},
    "hook": "A guided journal for people living with their first puppy.",
    "what": "New questions every week look at what your puppy learned and what you did. A short page a day keeps the small "
            "moments, and there is a table for all the firsts.",
    "back": "They are only this small for a few weeks. Here is a place to keep it, chewed slippers and all.",
    "keywords": ["puppy journal", "new puppy gift for owners", "puppy first year memory book", "puppy training journal",
                 "dog mom journal", "first time dog owner gift", "puppy milestone book"],
    "categories": ["Crafts, Hobbies & Home > Pets & Animal Care > Dogs", "Self-Help > Journal Writing"]}

CRAFTS = {
    "title": "Made, Priced, Sold",
    "subtitle": "An undated planner for people who sell handmade crafts",
    "welcome": ["Making is the part you love. Selling is the part that happens on the kitchen table at eleven at night.",
                "Plan the month, pick what to make this week, and use the workshop pages to note what each piece took out of you "
                "and what came back.",
                "Nothing is dated. A quiet month is not a gap, it is stock."],
    "about_title": "Why I make things",
    "about": ["The first thing I ever sold", "What I make better than most", "What I want to stop making",
              "What enough looks like for me"],
    "questions": [
        "Which piece sold faster than I expected?", "What did I make this week that I wanted to keep?",
        "What did a buyer say that I should write on the label?", "Which order made me sigh, and why did I take it?",
        "What took twice as long as I had planned for?", "Which material is nearly finished on my shelf?",
        "What did I price by feeling, and does it hold up?", "Who bought from me twice?",
        "Which photo of my work did it justice?", "What did I give away for free without noticing?",
        "Where do people stop and touch things on my table?", "Which piece do people pick up and put back?",
        "What could I make in batches?", "What did I learn from a piece that went wrong?",
        "Which fair or market is worth the early start?", "What do I keep explaining to customers?",
        "When was I making, and when was I only tidying?", "What would I make if nobody had to buy it?",
        "Which job could somebody else do for me?", "What is still in a box that should be on the table?",
        "How did I pack my work, and did it arrive whole?", "What color or size do people keep asking for?",
        "Which supplier made my week easier?", "What did I say yes to that was not my kind of work?",
        "What season should I be making for by now?", "Which idea has been in my notebook the longest?",
        "What did my hands get better at?", "What would make my work space five minutes faster?",
        "Which story about my work do people like to hear?", "What did I sell that I never want to make again?",
        "What did I not send, answer or finish?", "When did I last raise a price, and what happened?",
        "Which small piece pays for the big ones?", "What did I see in someone else's shop that made me think?",
        "What do I want on the table at the next market?", "What went out of the door this week that I am proud of?"],
    "review": ["What sold", "What stayed on the shelf", "What it cost me in hours", "What I make next month"],
    "lines": ["your hands know more than you think", "price the hours too", "one good piece a day", "finish, then fix",
              "slow work is still work", "say what it is made of", "leave the glue to dry", "somebody will love this one",
              "good tools, short list", "sweep the bench, start again"],
    "log_page": {"title": "Workshop note", "one": "workshop note", "many": "workshop notes", "boxes": ["Piece", "Hours"],
                 "choice": "For", "options": ["Order", "Stock", "Market", "Trying"],
                 "prompts": ["What I made, and from what", "What it cost me", "What I would charge",
                             "What went wrong", "What the next one needs"],
                 "rating": ["Would I make it again", "never", "gladly"]},
    "table": {"title": "Sold", "columns": ["Date", "Piece", "Price", "Where", "To whom"]},
    "hook": "An undated planner for people who make things by hand and sell them.",
    "what": "Plan the month and the week, then note what each piece took in time and materials. A simple table keeps what sold, "
            "where and for how much.",
    "back": "For the hours behind the price tag. Plan what to make, note what it took, and see what is worth making again.",
    "keywords": ["craft business planner", "handmade business planner", "small business planner for crafters",
                 "craft fair planner", "gift for crafters who sell", "undated maker planner", "craft seller log book"],
    "categories": ["Crafts, Hobbies & Home > Crafts & Hobbies", "Business & Money > Small Business & Entrepreneurship"]}

ALL = ((ANGLERS, FISHING), (PUPPY, RAISING), (MAKERS, CRAFTS))


def answer(data: dict, **changes) -> str:
    """As pasted: a fenced block with the JSON in it."""
    return "```json\n" + json.dumps({**data, **changes}, indent=1) + "\n```"
