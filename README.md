# link_validation

Modul D aus dem modularisierten DITA-Dokumentenmanagement
(Konfigurationsprotokoll v18, Abschnitt 7). Prüft externe Links
(http/https) in DITA-Content (`.dita`, `.ditamap`) aus A(+B) bzw. aus B
allein auf Erreichbarkeit.

## Wofür dieses Repo zuständig ist – und wofür nicht

- **Zuständig:** Extraktion von `href`-Werten (inklusive `keydef` in
  `.ditamap`-Dateien, z. B. `external_links.ditamap`) mit
  `scope="external"` oder http(s)-Präfix, HTTP-HEAD-Anfrage je Link,
  Auswertung (200 = OK, 403 = als OK gewertet, alles andere = defekt),
  Warnung statt Merge-Block.
- **Nicht zuständig:** DTD-/Referenz-Integritätsprüfung (Modul C),
  Metadaten (Modul E), Terminologie (Modul F), Gestaltung/PDF- oder
  HTML-Publikation (Module G, H).

## Struktur

```
link_validation/
├── README.md                            ← diese Datei
├── OPEN_ISSUES.md                       ← echte offene Punkte, keine geloesten Design-Fragen
├── .gitignore
├── .github/actions/validate/
│   ├── action.yml                       ← Composite Action, eingebettet in modul_d.bat erzeugt
│   └── check_links.py                   ← Link-Extraktion + Erreichbarkeitspruefung
└── tests/
    ├── test_check_links.py              ← automatisierte Tests, gemockte HTTP-Antworten
    └── manueller_livetest/
        └── beispiel_links.dita          ← 2 gueltige + 1 bewusst defekter Link fuer einmaligen echten Testlauf
```

## Aufruf aus A oder B

```yaml
- uses: <org>/link_validation/.github/actions/validate@v1.0.0
  with:
    pfad: .                # Wurzelpfad fuer --input-Modus (vollstaendiger Scan), Default '.'
    dateien: ''             # Leerzeichen-getrennte Liste fuer --files-Modus (nur geaenderte Dateien), leer = --input aktiv
    timeout: '10'
```

Die Versionsnummer (`@v1.0.0`) wird von der aufrufenden Pipeline (A
**und** B) explizit eingetragen – nie automatisch auf den neuesten Stand
aktualisiert (Konfigurationsprotokoll Abschnitt 6).

## Zwei gleichrangige Eingabemodi (Zwei-Trigger-Vorgabe, Abschnitt 8)

`--input <pfad>` (rekursiv, `rglob` über `*.dita`/`*.ditamap`) für einen
vollständigen Scan – vorgesehen für den Merge-Trigger. `--files <datei1>
<datei2> ...` (explizite Liste) für eine gezielte Prüfung nur bestimmter
Dateien – vorgesehen für den Push-Trigger (per `git diff` ermittelte
geänderte Dateien), jeweils nur gegen `develop`. D selbst enthält keine
Branch-Logik – A/B übergeben immer schon den/die richtigen,
ausgecheckten Pfad/Dateien. **Auf D's Seite bereits vollständig
umgesetzt** (dieses README, `action.yml`, `check_links.py`); A's/B's
eigene `validate.yml`, die diese Modi tatsächlich ansteuert, ist noch
nicht gebaut – nicht Aufgabe von D.

## Wichtige praktische Hinweise

**Immer Exit-Code 0 – aber ein Skriptabsturz wird sichtbar markiert.**
Defekte Links sind Warnungen, kein Merge-Block. Ein unerwarteter
Absturz (z. B. ein ungültiger `--input`-Pfad) wird zusätzlich als
`::error::`-Annotation im GitHub-Actions-Log markiert, damit ein
unvollständiger Lauf nicht unbemerkt als „alles OK" durchgeht.

**403 gilt als erreichbar.** Viele Server blocken automatisierte
HEAD-Anfragen mit 403, der Link ist trotzdem gültig (Konvention aus dem
Vorgängerprojekt, v8).

**Kein `--root`-Modus wie bei C.** D liest externe Links direkt aus
`href`/`scope="external"` ohne `keyref`-Auflösung – anders als C's
Referenz-Integritätsprüfung braucht D keine vollständige
Schlüsselraum-Auflösung.

**Tests: gemockte HTTP-Antworten statt Live-Fixtures.**
`test_check_links.py` mockt `urllib.request.urlopen`
(`unittest.mock`, Standardbibliothek, keine externe Abhängigkeit) –
deterministisch, kein Netzwerkzugriff. Reale Netzwerk-Mechanik
(Timeout-Verhalten, SSL, Redirects) wird bewusst NICHT automatisiert
getestet, sondern einmalig manuell gegen
`tests/manueller_livetest/beispiel_links.dita` geprüft.

**`action.yml` ist eingebettet, nicht separat bereitgestellt.** Wird
von `modul_d.bat` direkt erzeugt (Ausnahme, Abschnitt 4) – GitHub
erzwingt ohnehin den Dateinamen `action.yml`, und rein deklaratives
YAML hat ein geringeres Transkriptionsrisiko als eingebettetes Python.

**Vor produktivem Einsatz noch zu erledigen** (Details in
`OPEN_ISSUES.md`): GitHub-Repo-Zugriffsfreigabe für A/B (falls das
Repo privat ist), manueller Livetest gegen echte URLs, End-to-End-Test
des repo-übergreifenden Aufrufs, Verifikation unter Python 3.14
(entwickelt/getestet mit 3.12).

## Manuelle Prüfung lokal ausführen

```
python -m unittest tests/test_check_links.py -v
```

```
python .github/actions/validate/check_links.py --files tests/manueller_livetest/beispiel_links.dita --timeout 10 --summary
```

Benötigt lokal installiert: Python 3.14 (entwickelt/getestet mit 3.12,
siehe `OPEN_ISSUES.md`).
