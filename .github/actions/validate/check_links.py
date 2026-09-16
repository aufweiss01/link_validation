#!/usr/bin/env python3
"""
check_links.py - Prueft externe Links in DITA-Dateien (.dita, .ditamap)
auf Erreichbarkeit.

Verwendung:
  Modus 1 (rekursiv, analog zu validate_dita.py aus Modul C):
    python check_links.py --input <pfad> [<pfad2> ...] [--timeout 10] [--summary]
  Modus 2 (explizite Dateiliste, z.B. fuer eine Push-Pruefung nur
  geaenderter Dateien - beide Modi gleichrangig, keiner ist ein
  Spaeter-nachziehen des anderen):
    python check_links.py --files datei1.dita datei2.ditamap [--timeout 10] [--summary]

Rueckgabewert:
  Immer 0 - defekte Links sind Warnungen, kein Merge-Block
  (Konfigurationsprotokoll v13, Abschnitt 7, Modul D). Ein unerwarteter
  Skriptabsturz (z.B. unbehandelte Exception) gibt ebenfalls 0 zurueck,
  wird aber per "::error::"-Annotation im Log sichtbar markiert, damit
  ein unvollstaendiger Lauf nicht unbemerkt als "alles OK" durchgeht.

Externe Links werden erkannt ueber:
  - jedes href-Attribut, das mit http:// oder https:// beginnt
  - scope="external" in Kombination mit einem http(s)-href
  Das erfasst insbesondere <keydef keys="..." href="https://..."
  scope="external"/> in .ditamap-Dateien (z.B. external_links.ditamap),
  nicht nur <xref>/<link> in .dita-Topics - root.iter() prueft jedes
  Element unabhaengig vom Tag-Namen.
"""

import argparse
import socket
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path


def find_link_files(wurzelpfade):
    """
    Sucht rekursiv nach .dita- und .ditamap-Dateien unterhalb der
    uebergebenen Wurzelpfade. Analog zu find_dita_files() in
    validate_dita.py (Modul C). .git wird ausgeschlossen.
    """
    gefunden = []
    for wurzel in wurzelpfade:
        wurzel = Path(wurzel)
        if not wurzel.exists():
            raise FileNotFoundError(f"Pfad existiert nicht: {wurzel}")
        for muster in ("*.dita", "*.ditamap"):
            for datei in wurzel.rglob(muster):
                if ".git" in datei.parts:
                    continue
                gefunden.append(datei)

    gesehen = set()
    eindeutig = []
    for datei in gefunden:
        auf = datei.resolve()
        if auf not in gesehen:
            gesehen.add(auf)
            eindeutig.append(datei)
    return eindeutig


def parse_args():
    parser = argparse.ArgumentParser(
        description="Prueft externe Links in DITA-Dateien (.dita, .ditamap)."
    )
    modus = parser.add_mutually_exclusive_group(required=True)
    modus.add_argument(
        "--input",
        nargs="+",
        help="Wurzelpfad(e) fuer rekursive Suche (*.dita, *.ditamap)."
    )
    modus.add_argument(
        "--files",
        nargs="+",
        help="Explizite Liste einzelner Dateien (z.B. nur geaenderte "
             "Dateien bei einer Push-Pruefung)."
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=10,
        help="Timeout in Sekunden pro Link (Standard: 10)."
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="Zusammenfassung am Ende ausgeben."
    )
    return parser.parse_args()


def extract_external_links(filepath):
    links = []
    try:
        tree = ET.parse(filepath)
        root = tree.getroot()
    except ET.ParseError as e:
        print(f"WARNUNG  XML-Fehler in {filepath}: {e}")
        return links

    for elem in root.iter():
        href = elem.get("href", "")
        scope = elem.get("scope", "")
        if href.startswith("http://") or href.startswith("https://"):
            links.append(href)
        elif scope == "external" and href:
            if href.startswith("http://") or href.startswith("https://"):
                links.append(href)

    seen = set()
    unique_links = []
    for link in links:
        if link not in seen:
            seen.add(link)
            unique_links.append(link)
    return unique_links


def check_link(url, timeout):
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (DITA Link Checker)"},
            method="HEAD"
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return True, str(response.status)
    except urllib.error.HTTPError as e:
        if e.code == 403:
            return True, "403 (erreichbar, Zugriff verweigert - als OK gewertet)"
        return False, f"HTTP {e.code}"
    except urllib.error.URLError as e:
        return False, f"URL-Fehler: {e.reason}"
    except socket.timeout:
        return False, f"Timeout nach {timeout}s"
    except Exception as e:
        return False, f"Fehler: {e}"


def sammle_dateien(args):
    if args.input:
        return find_link_files(args.input)
    dateien = []
    for f in args.files:
        pfad = Path(f)
        if not pfad.exists():
            print(f"WARNUNG  Datei nicht gefunden: {f}")
            continue
        dateien.append(pfad)
    return dateien


def main():
    args = parse_args()
    dateien = sammle_dateien(args)

    gesamt_links = 0
    defekte_links = 0
    dateien_mit_fehlern = []

    for dateipfad in dateien:
        links = extract_external_links(dateipfad)
        if not links:
            continue
        datei_hat_fehler = False
        for url in links:
            gesamt_links += 1
            ok, info = check_link(url, args.timeout)
            if not ok:
                print(f"WARNUNG  {dateipfad}")
                print(f"   -> Defekter Link: {url}")
                print(f"   -> Ursache: {info}")
                defekte_links += 1
                datei_hat_fehler = True
        if datei_hat_fehler:
            dateien_mit_fehlern.append(str(dateipfad))

    if args.summary:
        print()
        print("-- Link-Pruefung Zusammenfassung ------------------")
        print(f"   Geprueft:  {gesamt_links}")
        print(f"   Defekt:    {defekte_links}")
        if dateien_mit_fehlern:
            print("   Betroffene Dateien:")
            for d in dateien_mit_fehlern:
                print(f"     - {d}")
        print("--------------------------------------------------")

    if defekte_links > 0:
        print()
        print("WARNUNG  Link-Pruefung: Defekte Links gefunden (siehe oben).")
        print("   Diese Warnungen blockieren den Merge nicht.")
    elif gesamt_links > 0:
        print(f"OK Link-Pruefung: Alle {gesamt_links} Links erreichbar.")
    else:
        print("OK Link-Pruefung: Keine externen Links gefunden.")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"::error::check_links.py abgebrochen - unerwarteter Fehler: {e}")
    sys.exit(0)
