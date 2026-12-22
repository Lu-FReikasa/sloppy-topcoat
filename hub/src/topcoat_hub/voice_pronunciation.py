"""English computing words respelled for a German Piper voice (an option, off by default).

Piper turns text into sounds with espeak-ng. Its German dictionary knows some English words
("Update", "Server") and reads the others by German rules: "Backup" becomes "bakuup", "Cloud"
becomes "kluht". Each word below is written the way German rules read it right. Checked with
``espeak-ng -v de --ipa``; a word that espeak reads well already ("Container", "Docker") stays out,
a respelling only makes it worse.

Only the text that goes to the voice changes: the chat, the transcript and the events of the
socket keep the normal spelling.
"""

import re

WORDS = {
    "Backup": "Bäckapp",
    "Backups": "Bäckapps",
    "Branch": "Bräntsch",
    "Bug": "Bagg",
    "Bugs": "Baggs",
    "Cache": "Käsch",
    "Cloud": "Klaud",
    "Feature": "Fietscher",
    "Features": "Fietschers",
    "Gigabyte": "Gigabait",
    "Homelab": "Hohm-Läbb",
    "Image": "Immitsch",
    "Issue": "Ischuh",
    "Issues": "Ischuhs",
    "Jellyfin": "Dschällifin",
    "Keycloak": "Kihklock",
    "Log": "Logg",
    "Logfile": "Logg-Fail",
    "Logs": "Loggs",
    "Megabyte": "Megabait",
    "Memory": "Memmeri",
    "Merge": "Mördsch",
    "Node": "Nohd",
    "Nodes": "Nohds",
    "Reboot": "Riebuht",
    "Snapshot": "Snäppschott",
    "Snapshots": "Snäppschotts",
    "Streaming": "Strieming",
    "Terabyte": "Terabait",
    "Thread": "Thredd",
    "Timeout": "Teimaut",
    "Volume": "Wolljuhm",
}

# whole words in their written form only: "log" in lower case is the past of "lügen", and the
# parts of a file name or a command ("my_Backup", "Backup.sh") stay as they are
_WORD = re.compile(
    r"(?<![\w./@])(" + "|".join(sorted(WORDS, key=len, reverse=True)) + r")(?![\w/@]|\.\w)"
)
# the locale a Piper voice's name starts with ("de_DE-thorsten-medium")
_LOCALE = re.compile(r"^([a-z]{2,3})_[A-Z]{2}(?=-)")

# the extra engines' voices (node config tools.voice.extra_voices)
_OWN_READING = ("pokka-", "tinyvoca-")


def respell(text: str, voice: str | None = None) -> str:
    """``text`` for the voice named ``voice`` (``None`` = the node's own). A voice whose name says
    another language than German gets the text unchanged, and so does one of the extra engines, which
    read these words well themselves."""
    if (voice or "").startswith(_OWN_READING):
        return text
    locale = _LOCALE.match(voice or "")
    if locale is not None and locale[1] != "de":
        return text
    return _WORD.sub(lambda m: WORDS[m[1]], text)
