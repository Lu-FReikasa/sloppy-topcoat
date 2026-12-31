# Sheets

The program Sheets keeps a person's chord sheets: a song's chords over its lyrics, shown for guitar or
piano, in any key, with or without a capo. Code: `hub/src/topcoat_hub/sheets/` (the music),
`hub/src/topcoat_hub/api/sheets.py` (the routes, listed in [HUB-API.md](HUB-API.md#sheets)),
`web/src/sheets/` (the GUI).

**The rule of the program:** the music is computed, never guessed by a model. Chords are parsed,
transposed and spelled by the key here; a capo is a view of the chords that sound; two sheets are
compared after both are brought into degrees of their key. A model only helps a research: it reads what
a page says about its version and writes the report. The numbers come from the package.

## Data model

Every row belongs to one person (`user_id`, D20); another person's sheet or setlist is a 404, whatever
its id.

| table | what it holds |
|---|---|
| `sheets` | one sheet: `title`, `artist`, `instrument` (`guitar` / `piano`), `key`, `capo` (0-12), `capo_view`, `view_transpose` (-11..11), `version_note`, `chordpro` (the stored text), `version` (the number of that text in its history), `deleted_at` (set: in the trash), `sources` (what a research found, each as ChordPro of its own), `report_id` (the research report in the Ablage) |
| `sheet_versions` | the history: every text a sheet had (`number`, `title`, `artist`, `key`, `capo`, `version_note`, `chordpro`), with `author`, `reason`, `at`, `restored_from`, the `conversation_id`, `message_id` and `proposal_id` it came from, and `screen_read` (the text carries the screen-read mark, [D131](decisions/D131.md); a change of it keeps the mark, a restore takes that of the version it brings back) |
| `sheet_scopes` | the person's standing scope for sheet changes ([D150](decisions/D150.md)): `covers` (1 or 2: the cases its card named), `created_at`, `expires_at`, `revoked_at`, `uses`, `last_used_at`; at most one that is not revoked |
| `setlists` | the order of songs for one evening: `name` |
| `setlist_items` | one song of a setlist, in `position` order: `sheet_id`, `newest` |

**The stored form.** A sheet is stored normalised: parsed and written again as ChordPro with the chords
**as they sound**, the capo as `{x_capo}`, and a key (estimated from the chords when the text names
none, `keys.py`). `key` and `capo` repeat what the text says so the list needs no parsing. A plain
"chords over lyrics" page (`format: plain`) is turned into ChordPro first (`plaintext.py`, the column of
each chord kept on its syllable). Cleaning rules run on every import (`rules.py`: chord lines outside
brackets become real chords, tab staves and the page header go). They are idempotent.

**Versions and songs.** A sheet is one *version*. Which sheets are versions of one *song* is decided in
the web only (`web/src/sheets/group.ts`: same title and artist, compared case- and punctuation-free);
the newest version of a song is the one in use (library, setlists, stage, print). The hub stores no song
key (maintainer decision on #617: keep it in the web until setlists grow). `setlist_items.newest` is stored
as the GUI sends it; the hub does not resolve it. The hub uses the same grouping in one place only
(`store.song_key`): when a sheet is deleted, setlist items that name it move to the newest other version
of its song. The items of a song's last version stay on it while it is in the trash (the setlist shows
"Sheet in the trash" and skips it) until a version of the song comes back or a new one is added, which they
then play. They go only when the song's last sheet is deleted for good.

**History and trash.** Not to be confused with the versions above, which are sheets of their own: the
history is the texts *one* sheet had. The GUI calls it "History" ("Verlauf") and its entries "No. 3".

- Every write of a sheet's text goes through `SheetStore`, which writes the `sheet_versions` row in the same
  transaction: a new or pasted sheet and a PATCH (`person`), a proposal of the assistant (`agent`, confirmed by
  a click or saved under the scope below, with the proposal, its reason, the chat and the message), a research (`research`), a restore (`restore`),
  a migration or a script like `scripts/dev/sheets_retidy.py` (`hub`). A change that leaves the text, title,
  artist, key, capo and note as they are writes nothing; `instrument`, `capo_view` and `view_transpose` are
  view choices and have no history.
- Versions are never edited. A restore is a new version with the old content.
- A change names the version it was made on (`base_version`) and is refused with `409 sheet_changed` when
  the sheet has moved on. A new `text` and a restore must name one; the smaller changes are made on the sheet as
  it is when they name none. Saves of one sheet wait for each other (row lock), so two at once cannot both win.
- Deleting puts a sheet into the trash, where nothing but the trash routes finds it. It comes back with
  its history, or is deleted for good by the person. Nothing empties the trash by itself.

**A change in words.** `sheets/changes.py` compares two texts of a sheet part by part and line by line and
answers with data, not sentences: the fields, parts, repeats, lines, chords and comments that changed, a
transposition of the whole song as one note (the lines are then compared after the move), and what stayed the
same. With another capo the chords are named as they sound. A chord that stands over another word is named
(`moved`), also when the words changed with it. The note of a new or deleted part carries all its lines
(`lines`, never cut); the card folds them under the note. The GUI puts it into words (`web/src/shell/changeWords.ts`),
so the list on an approval card is never the model's. `complete: false` means that something differs which no
note names (a line the reader skips, another order of the facts in the head); the GUI then says so and shows
the text diff. The approval card, the sheet's window (`#/sheets/{id}/proposal/{proposal}`) and the history
draw the same answer. A proposed change is shown with "not saved yet"; the stage and the print never show
marks.

**The scope for changes the person asks for** ([D150](decisions/D150.md)). With one click under Settings > Approvals the
person lets the chat save a change to an existing sheet at once, for 30 days, when their own message asks
for it and it is clear which sheet is meant: it names the sheet, or goes on with the only one the chat is about. The
change may be handed to the employee Sheets, and the message may be spoken; the card then shows what was heard. A scope
from before these cases covers only typed messages to the chat that name the sheet. The decision lists the checks
(`sheet_scope.py`, `sheet_follow_up.py`). A change that fails one is the
ordinary card, and the run's notes say which check it was. The card of a saved change offers the undo, which is a restore of the
version before with the saved one as `base_version`.

**Limits.** A sheet text is at most 100 000 characters (`MAX_TEXT`); a setlist holds at most 200 songs
(`MAX_ITEMS`), a person at most 500 setlists (`MAX_SETLISTS`).

## Capo and transposition

There are three different things, and only one of them changes the stored sheet:

| | what it does | stored? |
|---|---|---|
| `capo` (PATCH) | keeps the sound, changes the shapes: the stored chords stay, `{x_capo}` changes | yes |
| `transpose` (PATCH) | rewrites the sheet in another key, by semitones (-11..11) | yes, the chords change |
| `view_transpose` (PATCH) | the key the sheet *opens* in; the chords stay as stored, 0 is the original key | only the choice |
| `instrument`, `capo_view`, `transpose` (GET query) | this one view only | no |

The view (`render.py`): the guitar with `capo_view` shows the shapes played with the capo and names their
key; without it, and always on the piano, it shows the chords that sound. A view transposition moves what
sounds; the capo stays where it is. `original_key` in the view is the key without the transposition (the
way back). Chords are spelled with sharps or flats by the key, and German names (H, B) are read.

**Compare** (`compare.py`, `GET /api/sheets/{id}/compare`): the sheet against one of its sources
(`?source=n`) or another sheet (`?other=id`), after transposition and capo are taken out. It names
exactly where they differ: transposition, capo, form (parts and their order), chords and lyrics, line by
line; a chord placed one word earlier or later counts as the same place.

## Doubts about a sheet

`checks.py` computes them on every read, so a pasted or old sheet is checked too; the GUI shows them
above the sheet ("Please check"): only one source, no matching reference lyrics, every source ruled out,
words that differ from the reference, a placeholder artist, umlauts written out, lines that are no lyrics,
chords in the lyrics, verses cut into single lines, a chorus a verse may have run into, and more than four
verses.

**Verses** (`verses.py`). A research shortens a sheet of more than four verses to those most recordings
on lrclib.net sing, when at least three recordings speak clearly; the full text is version 1 in the
history. A chorus or pre-chorus printed again after a dropped verse goes with it.
Otherwise the person is asked which verses stay. The answer is written into the sheet
(`{x_verses}`), so the question is not asked again.

## What a research corrects by itself

`correct.py` changes the chosen sheet only where other sources say so, and names them: an umlaut the page
writes out ("glaenzend"), when a recording or another page has the word with its umlaut; a word, when at
least two independent sources (another artist, another site) sing the same other word after the same two
words and before the same letters, and three times as many as sing it as printed. A placeholder artist ("Misc Christmas") becomes the artist the
person searched for, else who the song's Wikipedia article names: a model reads the article, and its answer
counts only when the words it quotes stand there and hold every name. What nobody vouches for stays a doubt.

The page's text is version 1 in the history and the corrections are version 2. The sheet lists each one with
its sources (`corrections`), as long as the sheet still holds it, and so does the report. A word that differs
from the reference but is sung so by two other sources is no doubt (a typo of the reference).

## The research profile `sheets`

`POST /api/sheets/research` searches the web for a song's chord sheets and keeps the best one. It is a
research *profile*: a contract of what a research delivers to the program that asked for it. Most of it
is the hub's own exact work (`research.py`):

1. **find**: `web.search` through a node; Ultimate Guitar tab pages first (a tab page lists the other
   versions of the song), then other chord pages that print the sheet in `<pre>`.
2. **read**: each page with `web.fetch` as markup (`format: html`, node 0.2.17 and later; the text form
   loses the columns that place a chord), parsed in `sources.py`.
3. **identify**: artist and title against the request, the lyrics against a reference (of lrclib.net's
   recordings with that title, the one the sources follow most), the
   page's own words (live, acoustic, cover, remix, demo, piano version), tuning and kind of tab. A model
   may add a short judgement per source; without one the checks stand alone.
4. **choose**: the source that agrees most with the others (chords after transposition), weighed by
   votes, among those of the same song and version (when every source is ruled out, the best one is
   still taken and the report says it is unverified); then cleaned with what the other sources say
   (`tidy.py`: header lines and notes removed, unnamed parts named, verses written once filled in).
5. **compare and file**: the chosen sheet against every other source, filed as a report in the Ablage
   (Research), the sheet saved with its `sources` and `report_id`.

**Where data goes.** The research leaves the network only through the `web.*` tools of a node the person
may use (the provenance rule, #220/#257): the search query is the song, artist and wish the person typed;
a page is fetched only when a search of the same run returned it (the Wikipedia article of a song without an
artist too). The one URL the hub builds itself is
the lyrics lookup, made from the person's own request; it is sent with `person_url` so the node can tell
it from a search hit. The model's judgement runs on the hub's own gateway (no external LLM API).

**Limits of a run** (`service.py`, `research.py`): at most 2 running per person (429 `busy`), at most 6
sources read, 3 more Ultimate Guitar versions of the song besides the first, 3 other sites. A job lives in
the hub's memory: progress (`steps`, the last 40) is kept for an hour after it ends; the sheet and the
report it made are stored. No node with `web.search` gives 409 `no_web`; a node whose `web.fetch` cannot
return markup gives 409 `no_markup`.
