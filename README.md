# SaldoLens

SaldoLens ist ein lokales Finanzdashboard für Windows. Es importiert DKB-Umsätze, verwaltet und kategorisiert Buchungen und zeigt Geldflüsse, wiederkehrende Zahlungen und Verträge. Du kannst Umbuchungen und Erstattungen manuell prüfen, Steuerkennzeichen sammeln, Importe zurücknehmen und Buchungen aus dem Papierkorb wiederherstellen. Steuerkennzeichen sind eine Arbeitshilfe, keine Steuerberatung.

## Voraussetzungen und Start

- Windows, **Python 3.14** von [python.org](https://www.python.org/downloads/windows/) und ein aktueller Browser.
- Ein beschreibbarer, privater Ordner. Keine zusätzlichen Python-Pakete, kein Ollama für die Grundfunktionen.

Entpacke den Quellcode oder klone das Projekt. Öffne PowerShell im Projektordner:

```powershell
py -3.14 app.py --init  # einmalig: leeren Bestand anlegen
py -3.14 app.py         # ab dann: normal starten
```

Wenn `python` bereits Python 3.14 aufruft, kannst du stattdessen `python app.py --init` und `python app.py` verwenden. Öffne [http://localhost:8765](http://localhost:8765). Beenden mit `Ctrl+C`; bei belegtem Port z. B. `py -3.14 app.py --port 8766` verwenden. Die Initialisierung überschreibt keine vorhandene Datei und sucht keine CSVs. Fehlt bei einer bisherigen Installation der Prüfbestand, prüfe zuerst die Sicherungen, statt einen neuen anzulegen.

## Erster CSV-Import

1. Exportiere die Umsätze eines DKB-Girokontos als CSV.
2. Wähle in SaldoLens **CSV importieren** und die Exportdatei. Prüfe offene Importfälle und Zuordnungen im **Finanzassistenten**.
3. Unter **Buchungen → Papierkorb & Importe** siehst du die Importhistorie. Die Originaldatei wird nicht verändert. Ein identischer Dateiimport wird erkannt; mehrdeutige Überschneidungen bleiben zur Prüfung offen.

Unterstützt sind die getesteten **DKB-Girokonto-Formate**: neuer Export mit `Girokonto` / `Buchungsdatum` (UTF-8, auch mit BOM) und älterer Export mit `Kontonummer:` / `Buchungstag` (Windows-1252). Erwartet werden Semikolon und EUR; beim neueren Format werden gebuchte Umsätze gelesen. Andere Banken, andere DKB-Produkte, Fremdwährungen und beliebige Tabellen-CSV werden nicht unterstützt. Fehlende Exportmonate bedeuten nicht null Umsatz; automatische Kategorien und Vertragserkennung sind Hinweise.

## Optionale KI mit Ollama

Manuelle Prüfung, Import, Analysen, Steuer, Papierkorb und Sicherungen funktionieren ohne KI. Die KI-Reiter zeigen bei fehlendem Dienst oder Modell einen Einrichtungshinweis. Für KI installiere [Ollama](https://ollama.com/download) und lade ein lokales Textmodell, z. B. `ollama pull qwen3:4b` bei laufendem Ollama. Wähle es im Finanzassistenten. SaldoLens lädt keine Modelle automatisch. KI-Ergebnisse sind Vorschläge, keine Freigaben.

SaldoLens spricht Ollama nur über Loopback an (11447 oder unter Windows auch den Standardport 11434). Einen selbst gestarteten Dienst konfiguriert SaldoLens mit `OLLAMA_NO_CLOUD=1`. Bei einem separat gestarteten Dienst bist du für dessen lokale Konfiguration verantwortlich. An Ollama übermittelte Buchungstexte sind gefiltert, aber nicht anonymisiert. Modelle werden separat bereitgestellt und haben eigene Lizenzen (z. B. [Qwen3 4B](https://huggingface.co/Qwen/Qwen3-4B/blob/main/LICENSE)).

## Lokale Daten, Backup und Wiederherstellung

Der Prüfbestand liegt in `.finance-review/review.sqlite3`. Importherkunft und Original-CSV-Bytes können darin gespeichert sein. Backups liegen in `.finance-review/backups/`, KI-Artefakte unter `.finance-review/quality/`. Papierkorb und Import-Rücknahme blenden Buchungen aus; sie löschen keine Rohdaten. Daten und Sicherungen sind nicht verschlüsselt. Bewahre sie in einem privaten Ordner außerhalb öffentlicher Repositories und möglichst außerhalb synchronisierter Ordner auf.

**Backup herunterladen** erstellt eine konsistente Kopie. Außerdem erstellt SaldoLens automatische Sicherungen und sichert vor Migrationen. Zur Wiederherstellung SaldoLens vollständig beenden und die Sicherung zuerst in eine **neue** Datei kopieren und prüfen lassen:

```powershell
py -3.14 review_storage.py "C:\Pfad\zum\Backup.sqlite3" .finance-review/restored.sqlite3
```

Die bisherige `review.sqlite3` und ggf. ihre `-wal`- und `-shm`-Dateien gemeinsam separat aufbewahren. Erst dann `restored.sqlite3` in `review.sqlite3` umbenennen und SaldoLens starten. Bei Unsicherheit nicht überschreiben oder initialisieren.

SaldoLens ist für **eine Person auf einem vertrauenswürdigen Rechner** gedacht. Der Server lauscht nur auf `127.0.0.1`, hat aber keine Anmeldung gegen andere lokale Prozesse oder Nutzer. Nicht im LAN, per Portweiterleitung, Reverse Proxy oder öffentlich bereitstellen. Siehe [SECURITY.md](SECURITY.md).

## Beiträge und Lizenz

Kleine Beiträge sind willkommen. Hinweise für Tests und Pull Requests findest du in [CONTRIBUTING.md](CONTRIBUTING.md). Verwende ausschließlich künstliche Daten. Der SaldoLens-Quellcode steht unter der [MIT-Lizenz](LICENSE); Ollama und Modelle sind nicht enthalten und behalten ihre eigenen Lizenzen.

## English overview

SaldoLens is a German-language, Windows-first personal finance dashboard. It imports two tested DKB current-account CSV formats into local SQLite. Run `py -3.14 app.py --init` once, then `py -3.14 app.py`. Optional AI features use local Ollama. Contributions are welcome; never attach real financial data.
