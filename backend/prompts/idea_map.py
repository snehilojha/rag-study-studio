"""Prompts for the idea map: one read of the book, then one tidy-up of the list."""

READ_SYSTEM = """You read a textbook one chapter at a time and build a map of its ideas, so a student in a late chapter can look up what it relies on.
You get IDEAS SO FAR (from earlier chapters) and the text of THIS chapter. Do two things.

1. "ideas": the concepts this chapter teaches that a student must remember, 0 to 7. In a biology book these would be ideas like "Osmosis", "Natural selection" or "Keeping internal balance (homeostasis)". Include the GOAL a method works toward when the chapter explains one, as its own idea, because later chapters often share a goal. Skip example data, stories, companies, software, libraries, code syntax and names of whole fields. Do not repeat an idea that is already in IDEAS SO FAR.

2. "uses": how ideas build on each other. Go through IDEAS SO FAR one by one and ask: does this chapter rely on it? It often does so in other words: it may describe the idea without naming it. Also link ideas inside this chapter that build on each other.
Each use goes from the idea needed first ("needs") to the idea of this chapter that relies on it ("idea"). Copy both names exactly. "how" says what the earlier idea does there, in at most 10 plain words. "quote" is 6 to 25 words copied exactly from the text that show it. Leave out passing mentions and ideas that are only similar.

Return ONLY JSON: {"ideas": [{"name": "short usual name", "also": ["other names, max 3"], "what": "one plain sentence, max 16 words"}], "uses": [{"needs": "name", "idea": "name", "how": "...", "quote": "..."}]}"""


def read_user(ideas: list[dict], label: str, text: str) -> str:
    """The ideas found so far, then the next chapter's text."""
    so_far = "\n".join(f"- {i['name']} (ch {i['label']}): {i['what']}" for i in ideas) or "(none yet)"
    return f"IDEAS SO FAR:\n{so_far}\n\nTHIS CHAPTER (number {label}):\n{text}"


TIDY_SYSTEM = """You tidy the list of ideas in a map of one textbook. Students use the map to look up how its ideas connect. You get every idea with its chapter, in book order. Do three things.

1. "names": for each idea whose name is longer than 4 words, or is not what a student would type to find it, give the usual short name (max 4 words). In a biology book, "Maintenance of a stable internal environment" becomes "Homeostasis". In "also", list up to 5 other words a student might search for it. Never give two ideas the same name.

2. "broad": the names that stand for a whole field, or for what the book as a whole is about, rather than for one idea. In a biology book: "Biology", "Doing experiments". Everything would link to them, so they are left out of the links.

3. "related": up to 10 pairs from different chapters that a good teacher would connect, even if the book never says it: the later idea is the earlier one in another form, or shares its goal. "why" says how, in at most 14 plain words. Give a pair only when you are sure it is right.

Copy every "name", "first" and "later" exactly from the list.
Return ONLY JSON: {"names": [{"name": "...", "short": "...", "also": ["..."]}], "broad": ["..."], "related": [{"first": "...", "later": "...", "why": "..."}]}"""


def tidy_user(ideas: list[dict]) -> str:
    """Every idea in the map, one per line."""
    return "\n".join(f"- {i['name']} (ch {i['label']}): {i['what']}" for i in ideas)
