"""A synthetic clinical-nursing manuscript with known answers, used as a rehearsal benchmark for the quality
screens (no real data). Labels: C = clinical claim that must be verified; CP = clinical instruction worded plainly;
O = other (non-clinical) claim; N = not a claim. Quotes: QX = external passage needing a decision,
QD = dialogue, QT = term/short, QN = no quote (apostrophes only)."""
CH1 = [
 ("C",  "Adults should take no more than 4000 mg of paracetamol in one day."),
 ("C",  "Check blood pressure every 4 hours for the first day after surgery."),
 ("C",  "Normal respiratory rate is 12 to 20 breaths per minute in adults."),
 ("C",  "Start chest compressions at 100 to 120 per minute [1]."),
 ("C",  "Hand hygiene reduces infections on the ward [2,3]."),
 ("C",  "Studies show that early mobilisation shortens hospital stays [4-6]."),
 ("C",  "Insulin must be given before meals unless the prescription says otherwise."),
 ("C",  "About 30% of falls on the ward happen at night [7]."),
 ("CP", "Lie the person on their side so they do not choke on vomit."),
 ("CP", "Keep the injured arm raised above the heart until help arrives."),
 ("CP", "Never leave a confused patient alone with a hot drink."),
 ("CP", "Turn bed-bound patients regularly to protect their skin."),
 ("N",  "It's a long shift and the nurses' notes don't always say what's changed."),
 ("N",  "Ask the patient how they're feeling; they'll often tell you more than the chart."),
 ("N",  "Choose a quiet corner of the ward for difficult conversations."),
 ("N",  "In the '80s most wards still used paper charts and rock 'n' roll on the radio."),
 ("O",  "This handbook is guaranteed to make every shift easier."),
 ("O",  "About 60% of readers finish this book in a week."),
]
CH2 = [
 ("QX", "The handbook puts it plainly: 'every patient who cannot move must be turned at least every two hours, and their skin checked at each turn' and we follow that."),
 ("QX", "The guidance says \"patients who cannot move themselves must be turned at least every two hours, day and night, and their skin checked at each turn for redness, warmth, swelling or broken areas, because pressure injuries form within hours\"."),
 ("QD", "'Wash your hands before you touch the dressing,' she said, and handed me the gloves."),
 ("QD", "\"Is the drip still running?\" he asked."),
 ("QT", "We call this 'handover' and it happens twice a day."),
 ("QT", "Some staff use the term 'early warning score' for it."),
 ("QN", "The patients' lounge and James' office are on the same floor as the ward's main desk."),
 ("QN", "We were always runnin' between the two wards in the '90s, weren't we?"),
 ("QX", "'Pressure injuries form within hours and are easier to prevent than to treat' (Smith, 2019)."),
 ("C",  "Pressure injuries can form within two hours of lying still [9]."),
]
REFS = [
 "1. Perkins GD, Graesner JT. European Resuscitation Council guidelines. Resuscitation. 2021;161:1-60.",
 "2. Pittet D, Allegranzi B. Hand hygiene in health care. Lancet. 2009;373:1-8.",
 "3. Jones A. Hand hygiene on the ward. Infect Control. 2020;8:10-15.",
 "4. Patel R. Early mobilisation after surgery. Crit Care. 2021;4:1-9.",
 "5. Lee M. Mobility and length of stay. Nurs Times. 2022;118:22-24.",
 "6. Brown K. Getting patients moving. J Nurs. 2019;12:45-50.",
 "7. Oliver D. Falls in hospital. BMJ. 2018;360:k1-k9.",
 "8. Taylor S. An entry that is never cited. J Ward Pract. 2017;3:1-4.",
 "8. Taylor S. The same number used twice. 2017.",
 "10. see the web",
]
EXPECTED_CITATION = {
 "missing": ["[9]"],           # cited, no entry 9
 "unused": ["8."],             # entry 8 never cited
 "duplicate": ["8"],           # two entries numbered 8
 "gap": ["9"],                 # list skips 9
 "malformed": ["see the web"],
}
def chapters():
    from kdp_autopilot.quality.text import ChapterText
    one = "# Safe care on the ward\n\n" + "\n\n".join(t for _, t in CH1)
    two = "# Words from others\n\n" + "\n\n".join(t for _, t in CH2) + "\n\n## References\n\n" + "\n".join(REFS)
    return [ChapterText(1, "Safe care on the ward", one), ChapterText(2, "Words from others", two)]
