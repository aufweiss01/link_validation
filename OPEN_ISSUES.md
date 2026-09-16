# Offene Punkte - Modul D

## GitHub-Repo-Sichtbarkeit von link_validation
Ist das Repo privat, muss unter Settings > Actions > General > Access
der Zugriff fuer A/B einmalig manuell freigegeben werden. Noch nicht
durchgefuehrt.

## Manueller Livetest gegen echte URLs steht noch aus
tests\manueller_livetest\beispiel_links.dita enthaelt 2 gueltige und
1 bewusst defekten Link. Einmal manuell mit dem echten Werkzeug gegen
diese Datei pruefen (siehe modul_d_struktur.md), bevor die Action
produktiv eingebunden wird. Reale Netzwerk-Mechanik (Timeout, SSL,
Redirects) wird von den automatisierten Tests bewusst nicht abgedeckt.

## End-to-End-Test des repo-uebergreifenden Aufrufs steht noch aus
Der eigentliche Aufruf von A oder B per "uses: ^<org^>/link_validation/
.github/actions/validate@v1.0.0" konnte bisher nicht gegen zwei echte
GitHub-Repos getestet werden.

## Python 3.14 noch nicht real verifiziert
check_links.py wurde mit Python 3.12 entwickelt und getestet
(Sandbox-Einschraenkung), action.yml pinnt aber verbindlich Python 3.14.
Vor produktivem Einsatz mit 3.14 real gegenpruefen.
