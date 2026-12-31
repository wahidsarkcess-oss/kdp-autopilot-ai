"""Help (v0.18): where to start, what each page does, and what the app never does for you.

Built from the menu itself, so every page is listed with its own description and a working link."""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.navigation import menu

START = (
    ("Write a book with Claude", "create-book",
     "Create a book takes you from a topic to finished files in six steps. The app gives you a prompt, you paste "
     "it into claude.ai (free), and paste Claude's answer back. Right after each paste the writing check flags "
     "sentences that need a source, with a ready-made fix prompt. Say what kind of book it is (a novel, a course book, a picture "
     "story...) and the plan, the checks and the pages follow it."),
    ("Edit it, and see if it is ready", "edit-and-score",
     "An editing round with Claude where you tick each change, and then the 'Is it ready?' card: one answer, what stops the book, and a "
     "button to the place where you put it right. Behind it are ten scores that say what they rest on and how sure they are. "
     "'Publication-ready' means that nothing on the list is open. It is no promise that a book sells."),
    ("Make a coloring book, puzzle book or journal", "coloring-book",
     "The app draws the pages itself and makes the print PDF and cover. No AI or account needed."),
    ("Make a tracing book for young children", "tracing-book",
     "Pick a ready-made workbook of lines, shapes, letters, numbers or first words. The app draws every page and picture and "
     "makes the print PDF and cover. No AI or account needed."),
    ("Make a Why, life lessons, fun facts or Would you rather book", "why-book",
     "The Why book page makes all four. Claude plans the pages; you make the pictures with ChatGPT, Gemini or "
     "another picture tool and upload them (a must for Why and fun facts books, your choice for the other two). The "
     "app sets every word itself, checks the pictures and asks you to check each page, then makes the print PDF and "
     "cover."),
    ("Check it", "quality-control",
     "Originality Guard and Quality Control check the text, the files and the KDP rules. Claims that need a "
     "source stay open until you verify them; nothing is verified for you."),
    ("List and approve it", "kdp-listing-builder",
     "Write the description, keywords, categories and price, then look at every printed page in the "
     "Publishing Manager and approve the exact files with your password. The same page then helps you put the book on KDP from your "
     "phone: a button for each file and a copy button for each detail. You upload and publish it yourself."),
    ("Find, download or delete a book", "my-books",
     "My books lists every book with Open, Download (one ZIP) and Delete."),
)

NEVER = (
    "publishes, uploads or submits anything to Amazon KDP: you do that yourself after approving the book;",
    "signs in to Amazon or KDP, or asks for those passwords;",
    "reads Amazon pages for you: research uses lists and links you paste or type in;",
    "spends money on AI: paid AI is off and the spending limit is $0 unless you change both;",
    "marks a health, medical or research claim as verified: you check each one against a source;",
    "invents sales, rankings or reviews: every number shown comes from what you entered or imported.",
)


def render_help(ctx: AppContext) -> None:
    st.title("Help")
    st.caption("How the app works, where to start, and what it never does for you.")

    st.subheader("Where to start")
    for n, (title, page, text) in enumerate(START, 1):
        with st.container(border=True, key=f"card_help_{n}"):
            st.markdown(f"**{n}. {title}**")
            st.caption(text)
            theme.link(page, "Open", icon=":material/arrow_forward:")

    st.subheader("Every page")
    for group, sections in menu().items():
        with st.expander(group or "Home and My books", icon=":material/folder_open:"):
            for section in sections:
                st.markdown(f"{section.icon} **{section.title}**: {section.summary}")
                theme.link(section.key, f"Open {section.title}")

    st.subheader("What the app never does")
    st.markdown("\n".join(f"- It never {line}" for line in NEVER))

    st.subheader("Appearance and menu")
    st.markdown("- **Light or dark:** use the switch at the top of the menu on the left, or in Settings. Your "
                "choice is saved for every device.\n"
                "- **Menu:** on a phone, the menu opens with the button at the top left. Home and My books open "
                "straight away; every other entry opens a short list of pages, and the arrow at the top of a page "
                "takes you back to that list. Settings can put every page in the menu instead.")

    st.subheader("Your data")
    where = ("Your books are saved in the app's database and, online, copied to your private GitHub data "
             "repository." if ctx.settings.cloud_mode else
             "Your books are saved in the app's database on this computer. Settings > Backups makes a backup file.")
    st.markdown(f"- {where}\n- Sign-in uses your owner password; approvals ask for it again.")
