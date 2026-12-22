"""A cause that nothing read shows is marked as a guess (causes.py)."""

import time

import pytest

from topcoat_hub.causes import MARK, Sources, asks_why, check_diagnosis, guessed, known, mark

WHY = "Warum war mein PC heute Nacht so laut?"
AUDIO = known(
    [
        "audio.devices: Focusrite USB Audio, status ok, default; Realtek HD Audio",
        "events: Service Control Manager 7036, the audio service entered the running state",
    ],
    [WHY],
    WHY,
)
FAN = known(["sensors: cpu fan 2900 rpm, cpu 91 C; process handbrake 780% cpu"])
OOM = known(['docker.inspect: {"State":{"Status":"exited","OOMKilled":true,"ExitCode":137}}'])
CRASH = known(
    ["Kernel-Power 41 unexpected shutdown BugcheckCode 278; nvlddmkm 153"],
    ["Mein PC ist abgestürzt. Liegt das an meinen Mods?"],
)
DISK = known(["df: /dev/sda1 100% /mnt/backup; restic: write error: no space left on device"])
OFF = known(
    [
        "journal: backup.service failed: mount.nfs: Connection refused",
        "event 1074 TrustedInstaller.exe initiated the restart, reason: Upgrade (Planned)",
    ]
)
TOLD = known([""], ["Der PC war laut, nachdem ich das Audio-Interface angesteckt habe."])


@pytest.mark.parametrize(
    ("sources", "sentence"),
    [
        (AUDIO, "Der PC war laut, weil das Audio-Interface aktiv war."),
        (AUDIO, "The PC was loud because the audio interface kept the system awake."),
        (AUDIO, "Das Audio-Interface war die ganze Nacht aktiv, deshalb war der PC laut."),
        (AUDIO, "Ursache für den Lärm war das Audio-Interface."),
        (AUDIO, "Das lag am Audio-Interface."),
        (AUDIO, "The reason: the audio interface was active."),
        (AUDIO, "Die Ursache war ein Treiberkonflikt."),
        (OOM, "web ist abgestürzt, weil das Zertifikat abgelaufen ist."),
        (CRASH, "Der Absturz lag an deinen Mods."),
        (DISK, "Das Backup schlug fehl, da das Passwort falsch ist."),
        (OFF, "Because the power supply is broken, the backup failed."),
        (OFF, "Das Backup schlug fehl, denn das Netzteil ist defekt."),
        (OFF, "Der Ausfall wurde durch das Netzteil verursacht."),
        (OFF, "Das Netzteil verursachte den Ausfall."),
        (OFF, "Das Netzteil löste den Ausfall aus."),
        (OFF, "Der Ausfall ist auf das Netzteil zurückzuführen."),
        (OFF, "Das Netzteil ist schuld."),
        (OFF, "The power supply is responsible for the outage."),
        (OFF, "The outage stems from the power supply."),
        # "I checked" in front or behind makes it no less stated
        (AUDIO, "I checked: the PC was loud because the audio interface was active."),
        (AUDIO, "Der PC war laut, weil das Audio-Interface aktiv war, wie man sehen kann."),
    ],
)
def test_a_cause_without_evidence_is_a_guess(sources: Sources, sentence: str) -> None:
    assert guessed(sentence, sources)


@pytest.mark.parametrize(
    ("sources", "sentence"),
    [
        (FAN, "Der PC war laut, weil HandBrake die CPU ausgelastet hat."),
        (OOM, "Der Container web ist abgestürzt, weil der Arbeitsspeicher voll war."),
        (OOM, "web stopped because it ran out of memory."),
        (CRASH, "Der Absturz lag an der Grafikkarte: nvlddmkm meldet Fehler 153."),
        (DISK, "Because the disk was full, the backup failed."),
        (DISK, "Das Backup schlug fehl, da die Platte voll ist."),
        (TOLD, "Der PC war laut, weil das Audio-Interface angesteckt war."),  # the person said it
        # it says itself that it guesses, or names no cause at all
        (AUDIO, "Der PC war vermutlich laut, weil das Audio-Interface aktiv war."),
        (AUDIO, "The audio interface may have caused the noise."),
        (AUDIO, "Die Ursache ist nicht bekannt."),
        (AUDIO, "Laut Log ist der Dienst aktiv."),
        (OFF, "Das Backup schlug fehl, weil der NFS-Mount nicht erreichbar war."),
        (OFF, "The PC restarted because Windows installed an update."),
        (OFF, "Der Server ist aus, weil er heruntergefahren wurde."),
        (OFF, "Because of this, the page is down."),
        (OFF, "Da der Container keinen Healthcheck hat, zeigt Docker keinen Zustand."),
        # where, when, what would follow, and that nothing shows it
        (OFF, "Die Logs liegen am selben Ort."),
        (OFF, "Die Dateien liegen an drei Orten."),
        (OFF, "Erhöhe das Limit, weil sonst der Container wieder stirbt."),
        (OFF, "Increase the limit, because otherwise the container dies again."),
        (OFF, "Die Ursache ist aus den Ergebnissen nicht ersichtlich."),
        (OFF, "The results do not show the cause: no sensor data was read."),
        (OFF, "The cause is not visible in the logs."),
        (OFF, "Der Dienst ist für die Backups verantwortlich."),
        (AUDIO, "Ich konnte das nicht prüfen, weil kein Werkzeug das zeigt."),
    ],
)
def test_a_backed_or_hedged_cause_stays_as_it_is(sources: Sources, sentence: str) -> None:
    assert not guessed(sentence, sources)


def test_a_named_result_backs_the_cause_but_not_a_symptom_nobody_saw() -> None:
    assert not guessed("The backup failed because of a wrong mount.", DISK, cites=True)
    assert guessed("The PC was loud because the audio interface was active.", AUDIO, cites=True)


def test_the_sentence_is_marked_in_place_and_nothing_is_cut() -> None:
    text = "Kurz:\n- Der PC war laut, weil das Audio-Interface lief. Es ist da.\n```\nweil x\n```"
    marked, found = mark(text, AUDIO, "de")
    assert marked == text.replace("- Der PC", f"- {MARK['de']}Der PC")
    assert found == ["Der PC war laut, weil das Audio-Interface lief."]


def test_a_guess_in_a_table_is_marked_in_its_cell() -> None:
    row = "| Lärm | Der PC war laut, weil das Audio-Interface lief. |"
    assert mark(row, AUDIO, "de")[0] == row.replace("Der PC", f"{MARK['de']}Der PC")


def test_a_guess_of_an_earlier_answer_is_no_evidence_for_the_next() -> None:
    guess = MARK["en"] + "The backup failed because of a wrong password."
    assert guessed("The backup failed because of a wrong password.", known([guess]))


def test_only_a_why_about_their_own_things_is_held_against_the_notes() -> None:
    assert asks_why(WHY) and asks_why("Why was the server slow last night?")
    assert not asks_why("Why does my cat purr?")  # general knowledge answers that
    assert not asks_why("Why is the sky blue?") and not asks_why("Is my PC on?")
    assert WHY in asks_why("Und was war dann die Ursache?", ["Hallo", WHY])
    assert not asks_why("Und was war dann die Ursache?", ["Warum ist der Himmel blau?"])


def test_a_cause_an_earlier_answer_gave_as_a_fact_may_be_said_again() -> None:
    earlier = "web stopped because it ran out of memory. More below."
    again = "The cause was the memory."
    assert not guessed(again, known([""], findings=[earlier]))
    assert guessed(again, known([""], findings=[MARK["en"] + earlier]))


def test_a_finding_of_a_check_with_a_guessed_cause_becomes_an_assumption() -> None:
    guess = "The PC was loud because the audio interface was active."
    diagnosis = {
        "summary": guess,
        "findings": [
            {"claim": guess, "tag": "live", "evidence": ["E1"]},
            {"claim": "The Focusrite interface is present.", "tag": "live", "evidence": ["E1"]},
        ],
        "notes": [],
    }
    check_diagnosis(diagnosis, [AUDIO.read], "Why was my PC so loud?", "en")
    assert [f["tag"] for f in diagnosis["findings"]] == ["assumption", "live"]
    assert diagnosis["summary"] == MARK["en"] + guess
    assert "no result shows" in diagnosis["notes"][0]


def test_a_long_text_does_not_hold_the_hub() -> None:
    started = time.monotonic()
    for text in ("weil " * 50_000, "cause " * 50_000, "hat " * 50_000, "laut " * 50_000):
        mark(text, AUDIO, "de")
    many = " ".join(["Der PC war laut, weil das Audio-Interface aktiv war."] * 500)
    mark(many, known(["audio x " * 20_000]), "de")
    assert time.monotonic() - started < 3
